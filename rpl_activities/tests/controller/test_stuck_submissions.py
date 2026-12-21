"""Submissions whose job was lost (a preempted node took the queue or the runner with it) are
re-sent by POST /submissions/requeueStuck, and a re-delivered job can't grade one twice."""

from datetime import datetime, timedelta, timezone

from fastapi import status
from fastapi.testclient import TestClient

from rpl_activities.src.repositories.models import aux_models
from rpl_activities.src.repositories.models.activity_submission import ActivitySubmission
from rpl_activities.src.repositories.models.test_execution_log import TestsExecutionLog
from rpl_activities.src.services.submissions import GAVE_UP_MESSAGE

EXEC_LOG = {
    "tests_execution_result_status": "ERROR",
    "tests_execution_stage": "BUILD",
    "tests_execution_exit_message": "Error en Building. Codigo Error 2",
    "tests_execution_stderr": "main.c:1:26: error",
    "tests_execution_stdout": "",
}
RUNNER_HEADERS = {"Authorization": "Bearer runner-key"}  # runner auth is overridden in tests


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _add_submission(db, base: ActivitySubmission, id: int, status_: str, created_ago: timedelta, updated_ago: timedelta):
    submission = ActivitySubmission(
        id=id,
        is_final_solution=False,
        activity_id=base.activity_id,
        user_id=base.user_id,
        solution_rplfile_id=base.solution_rplfile_id,
        status=status_,
        date_created=_now() - created_ago,
        last_updated=_now() - updated_ago,
    )
    db.add(submission)
    db.commit()
    return submission


def test_requeue_resends_recent_stuck_submissions_and_gives_up_on_old_ones(
    activities_api_client: TestClient, activities_api_dbsession, example_submission, test_mq_sender
):
    db = activities_api_dbsession
    minutes = lambda n: timedelta(minutes=n)
    _add_submission(db, example_submission, 10, "PROCESSING", minutes(20), minutes(15))  # runner died
    _add_submission(db, example_submission, 11, "ENQUEUED", minutes(30), minutes(30))  # queue lost
    _add_submission(db, example_submission, 12, "PENDING", minutes(12), minutes(12))  # send failed
    _add_submission(db, example_submission, 13, "PROCESSING", minutes(3), minutes(2))  # being graded now
    _add_submission(db, example_submission, 14, "ENQUEUED", minutes(90), minutes(15))  # retried past the cap
    _add_submission(db, example_submission, 15, "PROCESSING", timedelta(days=3), timedelta(days=3))  # legacy
    _add_submission(db, example_submission, 16, "SUCCESS", minutes(30), minutes(30))  # graded

    response = activities_api_client.post("/api/v3/submissions/requeueStuck", headers=RUNNER_HEADERS)

    assert response.status_code == status.HTTP_200_OK, response.text
    assert response.json() == {"requeued": [10, 11, 12], "given_up": [14], "skipped_reason": None}
    assert test_mq_sender.sent == [10, 11, 12]
    db.expire_all()
    for id in (10, 11, 12):
        assert db.get(ActivitySubmission, id).status == "ENQUEUED"
    assert db.get(ActivitySubmission, 13).status == "PROCESSING"
    assert db.get(ActivitySubmission, 15).status == "PROCESSING"
    gave_up = db.get(ActivitySubmission, 14)
    assert gave_up.status == aux_models.SubmissionStatus.TIME_OUT
    assert gave_up.tests_execution_log.exit_message == GAVE_UP_MESSAGE


def test_a_requeued_submission_waits_another_round_before_being_sent_again(
    activities_api_client: TestClient, activities_api_dbsession, example_submission, test_mq_sender
):
    _add_submission(activities_api_dbsession, example_submission, 10, "ENQUEUED", timedelta(minutes=20), timedelta(minutes=20))

    activities_api_client.post("/api/v3/submissions/requeueStuck", headers=RUNNER_HEADERS)
    second = activities_api_client.post("/api/v3/submissions/requeueStuck", headers=RUNNER_HEADERS)

    assert second.json()["requeued"] == []
    assert test_mq_sender.sent == [10]


def test_requeue_does_nothing_while_submissions_are_waiting_in_the_queue(
    activities_api_client: TestClient, activities_api_dbsession, example_submission, test_mq_sender
):
    _add_submission(activities_api_dbsession, example_submission, 10, "ENQUEUED", timedelta(minutes=20), timedelta(minutes=20))
    test_mq_sender.waiting = 4

    response = activities_api_client.post("/api/v3/submissions/requeueStuck", headers=RUNNER_HEADERS)

    assert response.json() == {"requeued": [], "given_up": [], "skipped_reason": "4 submissions waiting in the queue"}
    assert test_mq_sender.sent == []


def test_requeue_does_nothing_when_the_queue_cannot_be_read(
    activities_api_client: TestClient, activities_api_dbsession, example_submission, test_mq_sender
):
    _add_submission(activities_api_dbsession, example_submission, 10, "ENQUEUED", timedelta(minutes=20), timedelta(minutes=20))

    def unreachable():
        raise ConnectionError("queue down")

    test_mq_sender.waiting_count = unreachable
    response = activities_api_client.post("/api/v3/submissions/requeueStuck", headers=RUNNER_HEADERS)

    assert response.json()["skipped_reason"] == "queue unavailable"
    assert test_mq_sender.sent == []


def test_the_runner_sees_the_status_so_it_can_skip_graded_submissions(
    activities_api_client: TestClient, example_submission
):
    response = activities_api_client.get(f"/api/v3/submissions/{example_submission.id}", headers=RUNNER_HEADERS)
    assert response.json()["status"] == "PENDING"


def test_a_graded_submission_is_not_taken_back_to_processing(
    activities_api_client: TestClient, activities_api_dbsession, example_failed_submission
):
    response = activities_api_client.put(
        f"/api/v3/submissions/{example_failed_submission.id}/status",
        json={"status": "PROCESSING"},
        headers=RUNNER_HEADERS,
    )
    assert response.status_code == status.HTTP_409_CONFLICT
    activities_api_dbsession.refresh(example_failed_submission)
    assert example_failed_submission.status == "FAILURE"


def test_a_second_result_for_the_same_submission_is_refused(
    activities_api_client: TestClient, activities_api_dbsession, example_unit_test_suite, example_submission
):
    first = activities_api_client.post(
        f"/api/v3/submissions/{example_submission.id}/execLog", json=EXEC_LOG, headers=RUNNER_HEADERS
    )
    second = activities_api_client.post(
        f"/api/v3/submissions/{example_submission.id}/execLog", json=EXEC_LOG, headers=RUNNER_HEADERS
    )

    assert first.status_code == status.HTTP_201_CREATED, first.text
    assert second.status_code == status.HTTP_409_CONFLICT
    logs = activities_api_dbsession.query(TestsExecutionLog).filter_by(activity_submission_id=example_submission.id).all()
    assert len(logs) == 1


def test_reprocess_all_uses_the_same_window(
    activities_api_client: TestClient, activities_api_dbsession, example_submission, test_mq_sender, admin_auth_headers
):
    _add_submission(activities_api_dbsession, example_submission, 10, "PROCESSING", timedelta(minutes=20), timedelta(minutes=20))
    _add_submission(activities_api_dbsession, example_submission, 15, "PROCESSING", timedelta(days=900), timedelta(days=900))

    response = activities_api_client.post("/api/v3/submissions/reprocessAll", headers=admin_auth_headers)

    assert response.status_code == status.HTTP_201_CREATED, response.text
    assert [s["id"] for s in response.json()] == [10]
    assert test_mq_sender.sent == [10]
