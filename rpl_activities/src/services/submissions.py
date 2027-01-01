import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import AsyncGenerator, Union
from starlette.concurrency import run_in_threadpool
from fastapi import HTTPException, status
from rpl_activities.src.config.shutdown import is_stopping
from rpl_activities.src.deps.auth import CurrentCourseUser, CurrentMainUser, StudentCourseUser
from rpl_activities.src.deps.mq_sender import MQSender
from rpl_activities.src.dtos.submission_dtos import (
    SubmissionCreationRequestDTO,
    AllFinalSubmissionsResponseDTO,
    SubmissionResultResponseDTO,
    SubmissionResponseDTO,
    UpdateSubmissionStatusRequestDTO,
    TestsExecutionLogDTO,
    SubmissionWithMetadataOnlyResponseDTO,
    RequeueStuckSubmissionsResponseDTO,
)
from rpl_activities.src.repositories.submissions import SubmissionsRepository
from rpl_activities.src.repositories.activity_tests import TestsRepository
from rpl_activities.src.repositories.models.activity_submission import ActivitySubmission
from rpl_activities.src.repositories.models import aux_models
from rpl_activities.src.services.activities import ActivitiesService
from rpl_activities.src.services.ai_hints import AIHintsService
from rpl_activities.src.shared.mistake_matcher import MistakeMatcher


STREAM_POLL_INTERVAL_SECONDS = 0.5
STREAM_MAX_SECONDS = 90
STREAM_HEARTBEAT_SECONDS = 15

TERMINAL_SUBMISSION_STATUSES = {
    aux_models.SubmissionStatus.SUCCESS,
    aux_models.SubmissionStatus.FAILURE,
    aux_models.SubmissionStatus.BUILD_ERROR,
    aux_models.SubmissionStatus.RUNTIME_ERROR,
    aux_models.SubmissionStatus.TIME_OUT,
}

# Stuck-submission sweep (requeue_stuck_submissions). A submission is stuck when its status
# hasn't moved for STUCK_AFTER: grading takes seconds, so that only happens when its job was lost
# (the queue or the runner's node went away, or sending it failed). Each re-send moves its status
# again, so it is retried about every STUCK_AFTER until GIVE_UP_AFTER from its creation; then it
# gets a final result telling the student to submit again. Nothing older than LOOK_BACK is touched.
STUCK_AFTER = timedelta(minutes=10)
GIVE_UP_AFTER = timedelta(hours=1)
LOOK_BACK = timedelta(hours=24)
GAVE_UP_MESSAGE = (
    "No pudimos corregir esta entrega porque el corrector no respondió. "
    "No es un problema de tu código: volvé a enviarla."
)


async def _stream_sleep(seconds: float):
    # Module-level so tests can replace it without patching asyncio globally.
    await asyncio.sleep(seconds)


class SubmissionsService:
    def __init__(self, db_session, mq_sender: MQSender | None = None):
        self.submissions_repo = SubmissionsRepository(db_session)
        self.tests_repo = TestsRepository(db_session)
        self.activities_service = ActivitiesService(db_session)
        self.ai_hints_service = AIHintsService()
        self.mistake_matcher = MistakeMatcher()
        self.mq_sender = mq_sender

    def __build_submission_response(self, submission: ActivitySubmission) -> SubmissionResponseDTO:
        unit_tests_data = self.submissions_repo.get_unit_tests_data_from_submission(submission)
        io_tests_input_data = self.submissions_repo.get_io_tests_input_data_from_submission(submission)
        return SubmissionResponseDTO(
            id=submission.id,
            submission_rplfile_name=submission.solution_rplfile.file_name,
            submission_rplfile_type=submission.solution_rplfile.file_type,
            submission_rplfile_id=submission.solution_rplfile_id,
            activity_starting_rplfile_name=submission.activity.starting_rplfile.file_name,
            activity_starting_rplfile_type=submission.activity.starting_rplfile.file_type,
            activity_starting_rplfile_id=submission.activity.starting_rplfile_id,
            activity_language=submission.activity.language,
            is_io_tested=submission.activity.is_io_tested,
            compilation_flags=submission.activity.compilation_flags,
            activity_unit_tests_content=unit_tests_data,
            activity_io_tests_input=io_tests_input_data,
            status=submission.status,
        )

    def __build_submission_with_metadata_only_response(
        self, submission: ActivitySubmission
    ) -> SubmissionWithMetadataOnlyResponseDTO:
        return SubmissionWithMetadataOnlyResponseDTO(
            id=submission.id,
            submission_rplfile_name=submission.solution_rplfile.file_name,
            submission_rplfile_type=submission.solution_rplfile.file_type,
            submission_rplfile_id=submission.solution_rplfile_id,
            activity_starting_rplfile_name=submission.activity.starting_rplfile.file_name,
            activity_starting_rplfile_type=submission.activity.starting_rplfile.file_type,
            activity_starting_rplfile_id=submission.activity.starting_rplfile_id,
            activity_language=submission.activity.language,
            is_io_tested=submission.activity.is_io_tested,
            ai_hint=submission.ai_hint,
        )

    def __build_submission_result_response(
        self, submission: ActivitySubmission
    ) -> SubmissionResultResponseDTO:
        unit_tests_data = self.submissions_repo.get_unit_tests_data_from_submission(submission)
        io_tests_input_data = self.submissions_repo.get_io_tests_input_data_from_submission(submission)
        submission_tests_exit_msg = self.submissions_repo.get_tests_exit_msg_from_submission(submission)
        io_tests_run_results = self.submissions_repo.get_io_tests_run_results_from_submission(submission)
        unit_tests_run_results = self.submissions_repo.get_unit_tests_run_results_from_submission(submission)
        tests_log_stdout, tests_log_stderr = (
            self.submissions_repo.get_tests_execution_log_stdout_and_stderr_from_submission(submission)
        )
        return SubmissionResultResponseDTO(
            id=submission.id,
            activity_id=submission.activity_id,
            submission_rplfile_name=submission.solution_rplfile.file_name,
            submission_rplfile_type=submission.solution_rplfile.file_type,
            submission_rplfile_id=submission.solution_rplfile_id,
            activity_starting_rplfile_name=submission.activity.starting_rplfile.file_name,
            activity_starting_rplfile_type=submission.activity.starting_rplfile.file_type,
            activity_starting_rplfile_id=submission.activity.starting_rplfile_id,
            activity_language=submission.activity.language,
            is_io_tested=submission.activity.is_io_tested,
            activity_unit_tests_content=unit_tests_data,
            activity_io_tests_input=io_tests_input_data,
            submission_status=submission.status,
            is_final_solution=submission.is_final_solution,
            submission_date=(submission.date_created - timedelta(hours=3)),
            ai_hint=submission.ai_hint,
            exit_message=submission_tests_exit_msg,
            stderr=tests_log_stderr,
            stdout=tests_log_stdout,
            io_tests_run_results=io_tests_run_results,
            unit_tests_run_results=unit_tests_run_results,
        )

    def __verify_and_get_submission(self, submission_id: int) -> ActivitySubmission:
        submission = self.submissions_repo.get_by_id(submission_id)
        if not submission:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Submission with id {submission_id} not found."
            )
        return submission

    def __verify_and_get_submission_visible_to(
        self, course_id: int, submission_id: int, current_course_user: CurrentCourseUser
    ) -> ActivitySubmission:
        """The submission must belong to an activity of this course, and the user must be
        its author or someone who manages the course's activities."""
        submission = self.__verify_and_get_submission(submission_id)
        if submission.activity.course_id != course_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Submission with id {submission_id} not found."
            )
        is_author = submission.user_id == current_course_user.user_id
        if not is_author and not current_course_user.has_authority("activity_manage"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to see this submission",
            )
        return submission

    def __verify_and_lock_ungraded_submission(self, submission_id: int) -> ActivitySubmission:
        """Locked, so that of two results that arrive together only the first one counts."""
        submission = self.submissions_repo.lock_by_id(submission_id)
        if not submission:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Submission with id {submission_id} not found."
            )
        if submission.status in TERMINAL_SUBMISSION_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Submission {submission_id} was already graded: {submission.status}",
            )
        return submission

    @staticmethod
    def __final_status_from_tests_exec_log(
        new_execution_log_data: TestsExecutionLogDTO, passed_all_tests: bool
    ) -> aux_models.SubmissionStatus:
        if (
            new_execution_log_data.tests_execution_result_status
            == aux_models.TestsExecutionResultStatus.TIME_OUT
        ):
            return aux_models.SubmissionStatus.TIME_OUT
        if passed_all_tests:
            return aux_models.SubmissionStatus.SUCCESS
        return aux_models.SubmissionStatus.FAILURE

    def __post_submission_to_queue(self, submission: ActivitySubmission) -> bool:
        if not self.mq_sender:
            logging.warning("MQSender is not configured, skipping submission queue posting.")
            return False
        submission_id, language = submission.id, submission.activity.language
        try:
            # The status first, saved only if it's sent. The other way round, a worker that was quick
            # to take the job had its PROCESSING, or even its result, replaced with ENQUEUED.
            submission.status = aux_models.SubmissionStatus.ENQUEUED
            submission.last_updated = datetime.now(timezone.utc)
            self.submissions_repo.db_session.flush()
            self.mq_sender.send_submission(submission_id, language)
            self.submissions_repo.db_session.commit()
            return True
        except Exception as e:
            self.submissions_repo.db_session.rollback()
            logging.error(f"Failed to send submission {submission_id} to MQ: {e}")
            return False

    # ==============================================================================

    def create_submission(
        self,
        course_id: int,
        activity_id: int,
        new_submission_data: SubmissionCreationRequestDTO,
        current_course_user: CurrentCourseUser,
    ) -> SubmissionWithMetadataOnlyResponseDTO:
        self.activities_service.verify_permission_to_submit(current_course_user)
        activity = self.activities_service.verify_and_get_activity_visible_to(
            current_course_user, course_id, activity_id
        )
        submission = self.submissions_repo.create_submission_for_activity(
            new_submission_data, activity, current_course_user
        )
        self.__post_submission_to_queue(submission)
        return self.__build_submission_with_metadata_only_response(submission)

    def mark_submission_as_final_solution(
        self, course_id: int, activity_id: int, submission_id: int, current_course_user: CurrentCourseUser
    ) -> SubmissionWithMetadataOnlyResponseDTO:
        self.activities_service.verify_permission_to_submit(current_course_user)
        submission = self.__verify_and_get_submission_visible_to(
            course_id, submission_id, current_course_user
        )
        if submission.activity_id != activity_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Submission with id {submission_id} not found."
            )
        if submission.user_id != current_course_user.user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only its author can mark a submission as definitive",
            )
        if submission.status != aux_models.SubmissionStatus.SUCCESS:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Only a successful submission can be definitive"
            )
        self.submissions_repo.lock_all_of_author(submission)
        current_final = self.submissions_repo.get_final_submission_by_current_user_from_activity(
            activity_id, current_course_user
        )
        if current_final and current_final.id != submission.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This activity already has a definitive solution",
            )
        updated_submission = self.submissions_repo.mark_submission_as_final_solution(submission)
        return self.__build_submission_with_metadata_only_response(updated_submission)

    def get_final_submission_for_current_student(
        self, course_id: int, activity_id: int, current_course_user: CurrentCourseUser
    ) -> SubmissionWithMetadataOnlyResponseDTO:
        self.activities_service.verify_permission_to_submit(current_course_user)
        final_submission = self.submissions_repo.get_final_submission_by_current_user_from_activity(
            activity_id, current_course_user
        )
        if not final_submission:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Final submission not found for the current user.",
            )
        return self.__build_submission_with_metadata_only_response(final_submission)

    def get_all_final_submissions_from_activity(
        self, course_id: int, activity_id: int, current_course_user: CurrentCourseUser
    ) -> AllFinalSubmissionsResponseDTO:
        self.activities_service.verify_permission_to_submit(current_course_user)
        self.activities_service.verify_and_get_activity_visible_to(
            current_course_user, course_id, activity_id
        )
        if not self.activities_service.has_permission_to_manage(
            current_course_user
        ) and not self.submissions_repo.get_final_submission_by_current_user_from_activity(
            activity_id, current_course_user
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Mark your own definitive solution to see the others",
            )
        final_submissions = self.submissions_repo.get_all_final_submissions_for_activity(activity_id)
        own_ids = [s.solution_rplfile_id for s in final_submissions if s.user_id == current_course_user.user_id]
        others_ids = [s.solution_rplfile_id for s in final_submissions if s.user_id != current_course_user.user_id]
        return AllFinalSubmissionsResponseDTO(
            submission_rplfile_ids=own_ids + others_ids, own_submission_rplfile_ids=own_ids
        )

    def get_submission_execution_result(
        self, course_id: int, submission_id: int, current_course_user: CurrentCourseUser
    ) -> SubmissionResultResponseDTO:
        self.activities_service.verify_permission_to_submit(current_course_user)
        submission = self.__verify_and_get_submission_visible_to(course_id, submission_id, current_course_user)
        if submission.status in [
            aux_models.SubmissionStatus.PENDING,
            aux_models.SubmissionStatus.ENQUEUED,
            aux_models.SubmissionStatus.PROCESSING,
        ]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"submission_status: {submission.status}"
            )
        return self.__build_submission_result_response(submission)

    def get_all_current_user_submissions_results_from_activity(
        self, course_id: int, activity_id: int, current_course_user: CurrentCourseUser
    ) -> list[SubmissionResultResponseDTO]:
        self.activities_service.verify_permission_to_submit(current_course_user)
        submissions = self.submissions_repo.get_all_submissions_from_activity_id_and_user_id(
            activity_id, current_course_user.user_id
        )
        return [self.__build_submission_result_response(submission) for submission in submissions]

    def get_all_submissions_results_from_activity_for_student(
        self, course_id: int, activity_id: int, student_user_id: int, current_course_user: CurrentCourseUser
    ) -> list[SubmissionResultResponseDTO]:
        self.activities_service.verify_permission_to_manage(current_course_user)
        self.activities_service.verify_and_get_activity(course_id, activity_id)
        submissions = self.submissions_repo.get_all_submissions_from_activity_id_and_user_id(
            activity_id, student_user_id
        )
        return [self.__build_submission_result_response(submission) for submission in submissions]

    # ==============================================================================

    def get_submission_for_runner(self, submission_id: int) -> SubmissionResponseDTO:
        submission = self.__verify_and_get_submission(submission_id)
        return self.__build_submission_response(submission)

    def update_submission_status(
        self, submission_id: int, new_status_data: UpdateSubmissionStatusRequestDTO
    ) -> SubmissionWithMetadataOnlyResponseDTO:
        if new_status_data.status in TERMINAL_SUBMISSION_STATUSES:
            submission = self.__verify_and_get_submission(submission_id)
        else:
            # A re-delivered or re-sent job must not take a graded submission back to PROCESSING.
            submission = self.__verify_and_lock_ungraded_submission(submission_id)
        updated_submission = self.submissions_repo.update_submission_status(
            submission, new_status_data.status
        )
        return self.__build_submission_with_metadata_only_response(updated_submission)

    def save_tests_execution_log_for_submission(
        self, submission_id: int, new_execution_log_data: TestsExecutionLogDTO
    ):
        # Graded twice (a re-delivered job): keep the first result. A second execution log would break
        # the one-log-per-submission relationship the result page reads. Nothing is saved until the
        # last line, so a result is never left half saved either.
        submission = self.__verify_and_lock_ungraded_submission(submission_id)
        test_execution_log, submission = self.tests_repo.save_tests_execution_log_for_submission(
            new_execution_log_data, submission
        )
        if (
            new_execution_log_data.tests_execution_result_status
            == aux_models.TestsExecutionResultStatus.ERROR
        ):
            final_status = aux_models.SubmissionStatus.from_tests_execution_errored_stage(
                new_execution_log_data.tests_execution_stage
            )
        else:
            passed_all_tests = False
            if submission.activity.is_io_tested:
                passed_all_tests = self.tests_repo.save_io_test_runs_from_exec_log_and_check_if_all_passed(
                    submission.activity.io_tests, test_execution_log.id, new_execution_log_data
                )
            elif submission.activity.unit_test_suite:
                passed_all_tests = self.tests_repo.save_unit_test_runs_from_exec_log_and_check_if_all_passed(
                    test_execution_log.id, new_execution_log_data
                )
            final_status = self.__final_status_from_tests_exec_log(new_execution_log_data, passed_all_tests)

        # The hint is built before the final status is saved, and both are saved together: the
        # live stream sends the result as soon as the status is final, so a hint saved afterwards
        # never reached the student until they reloaded the page.
        # Best effort: an error here used to fail the whole request, so the runner retried and ran
        # the submission again, storing duplicate execution logs.
        hint = None
        if final_status != aux_models.SubmissionStatus.SUCCESS:
            try:
                hint = self.__build_hint_for_failed_submission(submission, new_execution_log_data)
            except Exception:
                logging.exception(f"Could not generate hints for submission {submission.id}")
        self.submissions_repo.update_submission_status(submission, final_status, ai_hint=hint)

    def __build_hint_for_failed_submission(self, submission, new_execution_log_data) -> str | None:
        error_content = (
            new_execution_log_data.tests_execution_stderr or new_execution_log_data.tests_execution_exit_message
        )
        if not error_content:
            return None

        # 1. Common mistakes, from shared/mistake_patterns.json.
        common_mistakes = self.mistake_matcher.match(
            language=submission.activity.language,
            output=error_content,
            exit_code=getattr(new_execution_log_data, "tests_execution_exit_code", None),  # the runner sends none yet
        )
        hints = [m["hint"] for m in common_mistakes]

        # 2. AI hint, when a provider is configured. Only the first 1000 characters of the error,
        # to keep the prompt small.
        truncated_error = error_content[:1000] + ("..." if len(error_content) > 1000 else "")
        ai_hint = self.ai_hints_service.generate_hint(
            language=submission.activity.language,
            error_output=truncated_error,
            activity_description=submission.activity.description or "",
        )
        if ai_hint:
            hints.append(ai_hint)

        return " ".join(hints) if hints else None

    def stream_submission_status(
        self, course_id: int, submission_id: int, current_course_user: CurrentCourseUser
    ) -> AsyncGenerator[str, None]:
        # Checked before the stream starts, so a refusal is a normal 403/404 response.
        self.activities_service.verify_permission_to_submit(current_course_user)
        self.__verify_and_get_submission_visible_to(course_id, submission_id, current_course_user)
        db_session = self.submissions_repo.db_session
        # The checks above opened a transaction; the first read must start a new one.
        db_session.rollback()

        def read_submission():
            # End the transaction as soon as the read is done:
            # - It gives the pooled connection back while the stream waits. Holding it, 15 students
            #   waiting for a result used up the pool and the API stopped answering everyone.
            # - Nothing is left to clean up if the browser disconnects, which cancels the stream.
            # - The next read sees the runner's update. In the same transaction, MySQL's REPEATABLE
            #   READ would keep showing the first one.
            try:
                current_status = self.submissions_repo.get_status(submission_id)
                if current_status not in TERMINAL_SUBMISSION_STATUSES:
                    return current_status, None
                submission = self.submissions_repo.get_by_id(submission_id)
                return current_status, self.__build_submission_result_response(submission).model_dump_json()
            finally:
                db_session.rollback()

        async def generate() -> AsyncGenerator[str, None]:
            last_status = None
            started = time.monotonic()
            last_sent = started
            while time.monotonic() - started < STREAM_MAX_SECONDS:
                current_status, result_json = await run_in_threadpool(read_submission)
                if current_status is None:
                    yield f"event: error\ndata: {json.dumps({'detail': 'Submission not found'})}\n\n"
                    return
                if current_status != last_status:
                    last_status = current_status
                    last_sent = time.monotonic()
                    yield f"event: status\ndata: {json.dumps({'status': current_status})}\n\n"
                if result_json is not None:
                    yield f"event: result\ndata: {result_json}\n\n"
                    return
                if time.monotonic() - last_sent >= STREAM_HEARTBEAT_SECONDS:
                    # SSE comment line: keeps proxies (nginx cuts idle reads at 60s) from closing it.
                    last_sent = time.monotonic()
                    yield ": keep-alive\n\n"
                if is_stopping():
                    return  # The web app connects again, to another server or to this one once it's back.
                await _stream_sleep(STREAM_POLL_INTERVAL_SECONDS)
            yield f"event: timeout\ndata: {json.dumps({'detail': 'Timed out waiting for result'})}\n\n"

        return generate()

    def reprocess_all_pending_submissions(
        self, current_user: CurrentMainUser
    ) -> list[SubmissionWithMetadataOnlyResponseDTO]:
        if current_user.is_admin is False:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only admins can reprocess all pending submissions.",
            )
        # Same rules as the scheduled sweep. It used to re-send every PENDING or PROCESSING row,
        # which in production includes about 16,700 left over since 2020.
        result = self.requeue_stuck_submissions()
        return [
            self.__build_submission_with_metadata_only_response(self.submissions_repo.get_by_id(submission_id))
            for submission_id in result.requeued
        ]

    def requeue_stuck_submissions(self) -> RequeueStuckSubmissionsResponseDTO:
        """Re-send submissions whose job was lost, and give up on those stuck past GIVE_UP_AFTER.
        Called every few minutes by the requeue-stuck-submissions CronJob."""
        if not self.mq_sender:
            return RequeueStuckSubmissionsResponseDTO(skipped_reason="no message queue configured")
        try:
            waiting = self.mq_sender.waiting_count()
        except Exception as e:
            logging.warning(f"Stuck-submission sweep skipped, could not read the queue: {e}")
            return RequeueStuckSubmissionsResponseDTO(skipped_reason="queue unavailable")
        if waiting > 0:
            # During a backlog a submission can wait longer than STUCK_AFTER without being lost;
            # re-sending it would grade it twice and make the backlog longer.
            return RequeueStuckSubmissionsResponseDTO(
                skipped_reason=f"{waiting} submissions waiting in the queue"
            )

        # Dates are stored as naive UTC.
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        stuck_ids = self.submissions_repo.get_stuck_submission_ids(
            untouched_since=now - STUCK_AFTER, created_since=now - LOOK_BACK
        )
        result = RequeueStuckSubmissionsResponseDTO()
        for submission_id in stuck_ids:
            submission = self.submissions_repo.lock_by_id(submission_id, skip_locked=True)
            if (
                submission is None
                or submission.status in TERMINAL_SUBMISSION_STATUSES
                or submission.last_updated >= now - STUCK_AFTER
            ):
                # Its result arrived meanwhile, or is being saved right now.
                self.submissions_repo.db_session.rollback()
                continue
            if submission.date_created < now - GIVE_UP_AFTER:
                self.__give_up_on_submission(submission)
                result.given_up.append(submission_id)
            elif self.__post_submission_to_queue(submission):
                result.requeued.append(submission_id)
        if result.requeued or result.given_up:
            logging.warning(
                f"Stuck-submission sweep: requeued {result.requeued}, gave up on {result.given_up}"
            )
        return result

    def __give_up_on_submission(self, submission: ActivitySubmission):
        # A final result with an execution log, so the result page and the live stream show the
        # message instead of waiting forever. TIME_OUT is the closest status the web app knows.
        self.tests_repo.save_tests_execution_log_for_submission(
            TestsExecutionLogDTO(
                tests_execution_result_status=aux_models.TestsExecutionResultStatus.ERROR,
                tests_execution_stage="RUN",
                tests_execution_exit_message=GAVE_UP_MESSAGE,
                tests_execution_stderr="",
                tests_execution_stdout="",
            ),
            submission,
        )
        self.submissions_repo.update_submission_status(submission, aux_models.SubmissionStatus.TIME_OUT)
