"""A submission gets one result, and it stands, also when several things happen at the same moment."""

import threading
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from rpl_activities.src.dtos.submission_dtos import TestsExecutionLogDTO, UpdateSubmissionStatusRequestDTO
from rpl_activities.src.repositories.models import aux_models
from rpl_activities.src.repositories.models.activity_submission import ActivitySubmission
from rpl_activities.src.repositories.models.test_execution_log import TestsExecutionLog
from rpl_activities.src.repositories.submissions import SubmissionsRepository
from rpl_activities.src.services.submissions import SubmissionsService
from rpl_activities.tests.conftest import DB_URL

needs_mysql = pytest.mark.skipif(DB_URL.startswith("sqlite"), reason="SQLite has no row locks; see TESTING.md")

LOG = TestsExecutionLogDTO(
    tests_execution_result_status="ERROR",
    tests_execution_stage="BUILD",
    tests_execution_exit_message="Error en Building. Codigo Error 2",
    tests_execution_stderr="main.c:1:26: error",
    tests_execution_stdout="",
)


@pytest.fixture
def new_session(activities_api_dbsession):
    sessions = []

    def create():
        sessions.append(Session(bind=activities_api_dbsession.get_bind(), autoflush=False))
        return sessions[-1]

    yield create
    for session in sessions:
        session.close()


def _set_waiting(db, submission, minutes_ago):
    moment = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=minutes_ago)
    submission.status = aux_models.SubmissionStatus.PROCESSING
    submission.date_created = submission.last_updated = moment
    db.commit()


def _count_logs(db):
    db.rollback()
    return db.execute(sa.select(sa.func.count(TestsExecutionLog.id))).scalar_one()


def _status(db, submission_id):
    db.rollback()
    return db.execute(sa.select(ActivitySubmission.status).where(ActivitySubmission.id == submission_id)).scalar_one()


@needs_mysql
def test_of_two_results_at_the_same_time_only_one_is_saved(
    activities_api_dbsession, example_submission, new_session, monkeypatch
):
    submission_id = example_submission.id
    _set_waiting(activities_api_dbsession, example_submission, 0)
    both_ready = threading.Barrier(2)
    outcomes = []

    # Both read the submission before either one saves.
    lock = SubmissionsRepository.lock_by_id

    def lock_together(self, *args, **kwargs):
        both_ready.wait(10)
        return lock(self, *args, **kwargs)

    monkeypatch.setattr(SubmissionsRepository, "lock_by_id", lock_together)

    def save(session):
        SubmissionsRepository(session).get_by_id(submission_id)  # an older read, as MySQL would keep it
        try:
            SubmissionsService(session).save_tests_execution_log_for_submission(submission_id, LOG)
            outcomes.append(201)
        except HTTPException as e:
            session.rollback()
            outcomes.append(e.status_code)

    threads = [threading.Thread(target=save, args=(new_session(),)) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]

    assert sorted(outcomes) == [201, 409]
    assert _count_logs(activities_api_dbsession) == 1


@needs_mysql
def test_the_sweep_leaves_a_submission_whose_result_is_being_saved(
    activities_api_dbsession, example_submission, new_session, test_mq_sender
):
    submission_id = example_submission.id
    _set_waiting(activities_api_dbsession, example_submission, 90)
    saving = new_session()
    SubmissionsRepository(saving).lock_by_id(submission_id)

    result = SubmissionsService(new_session(), test_mq_sender).requeue_stuck_submissions()

    assert (result.requeued, result.given_up) == ([], [])
    saving.rollback()
    result = SubmissionsService(new_session(), test_mq_sender).requeue_stuck_submissions()
    assert result.given_up == [submission_id]


def test_the_sweep_leaves_a_submission_graded_after_it_was_listed(
    activities_api_dbsession, example_submission, test_mq_sender, monkeypatch
):
    submission_id = example_submission.id
    _set_waiting(activities_api_dbsession, example_submission, 90)
    list_stuck = SubmissionsRepository.get_stuck_submission_ids

    def graded_right_after(self, **kwargs):
        ids = list_stuck(self, **kwargs)
        self.db_session.execute(
            sa.update(ActivitySubmission).values(status="SUCCESS").execution_options(synchronize_session=False)
        )
        self.db_session.commit()
        return ids

    monkeypatch.setattr(SubmissionsRepository, "get_stuck_submission_ids", graded_right_after)
    result = SubmissionsService(activities_api_dbsession, test_mq_sender).requeue_stuck_submissions()

    assert (result.requeued, result.given_up, test_mq_sender.sent) == ([], [], [])
    assert _status(activities_api_dbsession, submission_id) == "SUCCESS"


@needs_mysql
def test_a_quick_worker_keeps_its_status(activities_api_dbsession, example_submission, new_session):
    """The worker can take the job before the API has finished sending it."""
    submission_id = example_submission.id
    _set_waiting(activities_api_dbsession, example_submission, 20)
    workers = []

    class QuickWorker:
        def waiting_count(self):
            return 0

        def send_submission(self, submission_id, _language):
            update = UpdateSubmissionStatusRequestDTO(status="PROCESSING")
            session = new_session()
            workers.append(threading.Thread(
                target=lambda: SubmissionsService(session).update_submission_status(submission_id, update)))
            workers[0].start()

    result = SubmissionsService(new_session(), QuickWorker()).requeue_stuck_submissions()
    workers[0].join(30)

    assert result.requeued == [submission_id]
    assert _status(activities_api_dbsession, submission_id) == "PROCESSING"


def test_a_submission_that_could_not_be_sent_is_not_marked_as_sent(
    activities_api_dbsession, example_submission, test_mq_sender, monkeypatch
):
    submission_id = example_submission.id
    _set_waiting(activities_api_dbsession, example_submission, 20)
    monkeypatch.setattr(test_mq_sender, "send_submission", lambda *_: 1 / 0)

    result = SubmissionsService(activities_api_dbsession, test_mq_sender).requeue_stuck_submissions()

    assert result.requeued == []
    assert _status(activities_api_dbsession, submission_id) == "PROCESSING"


def test_a_result_that_fails_halfway_leaves_nothing_saved(
    activities_api_dbsession, example_submission, monkeypatch
):
    submission_id = example_submission.id
    _set_waiting(activities_api_dbsession, example_submission, 0)
    service = SubmissionsService(activities_api_dbsession)
    monkeypatch.setattr(service.submissions_repo, "update_submission_status", lambda *_, **__: 1 / 0)

    with pytest.raises(ZeroDivisionError):
        service.save_tests_execution_log_for_submission(submission_id, LOG)

    assert _count_logs(activities_api_dbsession) == 0
    assert _status(activities_api_dbsession, submission_id) == "PROCESSING"
