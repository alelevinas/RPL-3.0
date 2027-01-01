import json
import signal
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from rpl_activities.src.config import shutdown
from rpl_activities.src.repositories.models import aux_models
from rpl_activities.src.repositories.models.activity import Activity
from rpl_activities.src.repositories.models.activity_submission import ActivitySubmission
from rpl_activities.src.repositories.models.unit_test_suite import UnitTestSuite


def _parse_sse(text: str) -> list[dict]:
    """Parse SSE response body into a list of {event, data} dicts."""
    events = []
    for block in text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        event_type = "message"
        data = None
        for line in block.split("\n"):
            if line.startswith("event: "):
                event_type = line[7:].strip()
            elif line.startswith("data: "):
                try:
                    data = json.loads(line[6:])
                except json.JSONDecodeError:
                    data = line[6:]
        if data is not None:
            events.append({"event": event_type, "data": data})
    return events


def _stream_url(course_id: int, submission_id: int) -> str:
    return f"/api/v3/courses/{course_id}/submissions/{submission_id}/stream"


# ─── Auth ─────────────────────────────────────────────────────────────────────


def test_stream_requires_auth(
    activities_api_client: TestClient,
    example_failed_submission: ActivitySubmission,
):
    response = activities_api_client.get(
        _stream_url(example_failed_submission.activity.course_id, example_failed_submission.id)
    )
    assert response.status_code == status.HTTP_403_FORBIDDEN


# ─── Headers ──────────────────────────────────────────────────────────────────


def test_stream_returns_event_stream_content_type(
    activities_api_client: TestClient,
    example_unit_test_suite: UnitTestSuite,
    example_failed_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    response = activities_api_client.get(
        _stream_url(example_failed_submission.activity.course_id, example_failed_submission.id),
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_200_OK
    assert "text/event-stream" in response.headers["content-type"]


# ─── Terminal submission ───────────────────────────────────────────────────────


def test_stream_for_terminal_submission_closes_without_sleeping(
    activities_api_client: TestClient,
    example_unit_test_suite: UnitTestSuite,
    example_failed_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    """A submission already in a terminal state should stream and close in a
    single iteration — no sleeping."""
    with patch("rpl_activities.src.services.submissions._stream_sleep", new_callable=AsyncMock) as mock_sleep:
        response = activities_api_client.get(
            _stream_url(example_failed_submission.activity.course_id, example_failed_submission.id),
            headers=admin_auth_headers,
        )

    assert response.status_code == status.HTTP_200_OK
    mock_sleep.assert_not_called()

    events = _parse_sse(response.text)
    event_types = [e["event"] for e in events]
    assert event_types == ["status", "result"]

    status_event = next(e for e in events if e["event"] == "status")
    assert status_event["data"]["status"] == aux_models.SubmissionStatus.FAILURE

    result_event = next(e for e in events if e["event"] == "result")
    assert result_event["data"]["id"] == example_failed_submission.id
    assert result_event["data"]["submission_status"] == aux_models.SubmissionStatus.FAILURE


# ─── Non-existent submission ──────────────────────────────────────────────────


def test_stream_for_nonexistent_submission_returns_404(
    activities_api_client: TestClient,
    example_activity: Activity,
    admin_auth_headers: dict[str, str],
):
    response = activities_api_client.get(
        _stream_url(example_activity.course_id, 99999),
        headers=admin_auth_headers,
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND


# ─── Who can watch a submission ───────────────────────────────────────────────


def test_student_can_stream_own_submission(
    activities_api_client: TestClient,
    course_with_teacher_as_admin_user_and_student_user,
    example_unit_test_suite: UnitTestSuite,
    example_failed_submission: ActivitySubmission,
    regular_auth_headers: dict[str, str],
):
    response = activities_api_client.get(
        _stream_url(example_failed_submission.activity.course_id, example_failed_submission.id),
        headers=regular_auth_headers,
    )

    assert response.status_code == status.HTTP_200_OK
    assert [e["event"] for e in _parse_sse(response.text)] == ["status", "result"]


def test_student_cannot_stream_another_students_submission(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    course_with_teacher_as_admin_user_and_student_user,
    example_unit_test_suite: UnitTestSuite,
    example_failed_submission: ActivitySubmission,
    regular_auth_headers: dict[str, str],
):
    others = ActivitySubmission(
        id=500,
        is_final_solution=False,
        activity_id=example_failed_submission.activity_id,
        user_id=example_failed_submission.user_id + 100,
        solution_rplfile_id=example_failed_submission.solution_rplfile_id,
        status=aux_models.SubmissionStatus.FAILURE,
        date_created=datetime.now(timezone.utc),
        last_updated=datetime.now(timezone.utc),
    )
    activities_api_dbsession.add(others)
    activities_api_dbsession.commit()

    response = activities_api_client.get(
        _stream_url(example_failed_submission.activity.course_id, others.id),
        headers=regular_auth_headers,
    )
    assert response.status_code == status.HTTP_403_FORBIDDEN

    result = activities_api_client.get(
        f"/api/v3/courses/{example_failed_submission.activity.course_id}/submissions/{others.id}/result",
        headers=regular_auth_headers,
    )
    assert result.status_code == status.HTTP_403_FORBIDDEN


def test_cannot_stream_submission_through_another_course(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_unit_test_suite: UnitTestSuite,
    example_failed_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    """A teacher of course 1 must not reach a submission of another course through course 1's URL."""
    example_failed_submission.activity.course_id = 2
    activities_api_dbsession.commit()

    response = activities_api_client.get(_stream_url(1, example_failed_submission.id), headers=admin_auth_headers)
    assert response.status_code == status.HTTP_404_NOT_FOUND

    result = activities_api_client.get(
        f"/api/v3/courses/1/submissions/{example_failed_submission.id}/result", headers=admin_auth_headers
    )
    assert result.status_code == status.HTTP_404_NOT_FOUND


# ─── Status transitions ───────────────────────────────────────────────────────


def test_stream_emits_status_events_as_submission_progresses(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_unit_test_suite: UnitTestSuite,
    example_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    """Each status transition (PENDING → PROCESSING → SUCCESS) should produce a
    separate 'status' SSE event, followed by a final 'result' event."""
    call_count = 0

    def advance_status(_seconds):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            example_submission.status = aux_models.SubmissionStatus.PROCESSING
            activities_api_dbsession.commit()
        elif call_count == 2:
            example_submission.status = aux_models.SubmissionStatus.SUCCESS
            activities_api_dbsession.commit()

    with patch("rpl_activities.src.services.submissions._stream_sleep", new_callable=AsyncMock, side_effect=advance_status):
        response = activities_api_client.get(
            _stream_url(example_submission.activity.course_id, example_submission.id),
            headers=admin_auth_headers,
        )

    assert response.status_code == status.HTTP_200_OK

    events = _parse_sse(response.text)
    status_events = [e for e in events if e["event"] == "status"]
    emitted_statuses = [e["data"]["status"] for e in status_events]

    assert aux_models.SubmissionStatus.PENDING in emitted_statuses
    assert aux_models.SubmissionStatus.PROCESSING in emitted_statuses
    assert aux_models.SubmissionStatus.SUCCESS in emitted_statuses

    result_events = [e for e in events if e["event"] == "result"]
    assert len(result_events) == 1
    assert result_events[0]["data"]["submission_status"] == aux_models.SubmissionStatus.SUCCESS


def test_stream_does_not_repeat_unchanged_status(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_unit_test_suite: UnitTestSuite,
    example_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    """If the status hasn't changed between two polls, no duplicate status event
    should be emitted."""
    call_count = 0

    def advance_status(_seconds):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            # Status stays PENDING on first poll; only transitions on second sleep
            example_submission.status = aux_models.SubmissionStatus.SUCCESS
            activities_api_dbsession.commit()

    with patch("rpl_activities.src.services.submissions._stream_sleep", new_callable=AsyncMock, side_effect=advance_status):
        response = activities_api_client.get(
            _stream_url(example_submission.activity.course_id, example_submission.id),
            headers=admin_auth_headers,
        )

    events = _parse_sse(response.text)
    status_events = [e for e in events if e["event"] == "status"]
    emitted_statuses = [e["data"]["status"] for e in status_events]

    # PENDING should only appear once despite two polls with that status
    assert emitted_statuses.count(aux_models.SubmissionStatus.PENDING) == 1
    assert aux_models.SubmissionStatus.SUCCESS in emitted_statuses


def test_stream_sees_status_committed_by_another_connection(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_unit_test_suite: UnitTestSuite,
    example_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    """The runner reports results through another request, so another DB connection.
    On MySQL (REPEATABLE READ) a stream that keeps one transaction open never sees that
    commit and ends in 'timeout'. Run with RPL_ACTIVITIES_TEST_DB_URL pointing at MySQL
    to exercise this; on SQLite all sessions share one connection."""
    submission_id = example_submission.id
    runner_session = Session(bind=activities_api_dbsession.get_bind())
    polls = 0

    def runner_reports_success(_seconds):
        nonlocal polls
        polls += 1
        if polls == 1:
            runner_session.execute(
                ActivitySubmission.__table__.update()
                .where(ActivitySubmission.id == submission_id)
                .values(status=aux_models.SubmissionStatus.SUCCESS)
            )
            runner_session.commit()

    try:
        with patch(
            "rpl_activities.src.services.submissions._stream_sleep",
            new_callable=AsyncMock,
            side_effect=runner_reports_success,
        ):
            response = activities_api_client.get(
                _stream_url(example_submission.activity.course_id, submission_id),
                headers=admin_auth_headers,
            )
    finally:
        runner_session.close()

    events = _parse_sse(response.text)
    assert [e["event"] for e in events] == ["status", "status", "result"], events
    assert events[-1]["data"]["submission_status"] == aux_models.SubmissionStatus.SUCCESS


def test_stream_holds_no_transaction_while_it_waits(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_unit_test_suite: UnitTestSuite,
    example_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    """An open transaction keeps a pooled connection. With one per stream, 15 waiting students left
    none for anybody else, and a browser that disconnected never gave its connection back."""
    open_while_waiting = []

    def check(_seconds):
        open_while_waiting.append(activities_api_dbsession.in_transaction())
        if len(open_while_waiting) == 2:
            example_submission.status = aux_models.SubmissionStatus.SUCCESS
            activities_api_dbsession.commit()

    url = _stream_url(example_submission.activity.course_id, example_submission.id)
    with patch("rpl_activities.src.services.submissions._stream_sleep", new_callable=AsyncMock, side_effect=check):
        response = activities_api_client.get(url, headers=admin_auth_headers)

    assert _parse_sse(response.text)[-1]["event"] == "result"
    assert open_while_waiting == [False, False]


# ─── The server stops ─────────────────────────────────────────────────────────


def test_stream_ends_when_the_server_is_stopping(
    activities_api_client: TestClient,
    example_unit_test_suite: UnitTestSuite,
    example_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    """It ends without a result, a timeout or an error, and the web app connects again."""
    with patch("rpl_activities.src.services.submissions.is_stopping", return_value=True), patch(
        "rpl_activities.src.services.submissions._stream_sleep", new_callable=AsyncMock
    ) as mock_sleep:
        response = activities_api_client.get(
            _stream_url(example_submission.activity.course_id, example_submission.id),
            headers=admin_auth_headers,
        )

    assert [e["event"] for e in _parse_sse(response.text)] == ["status"]
    mock_sleep.assert_not_called()


def test_a_stop_signal_is_noticed_and_still_reaches_the_server():
    received = []
    before = {signum: signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGINT)}
    try:
        signal.signal(signal.SIGTERM, lambda signum, frame: received.append(signum))
        shutdown.notice_stop_signals()
        assert not shutdown.is_stopping()

        signal.raise_signal(signal.SIGTERM)

        assert shutdown.is_stopping()
        assert received == [signal.SIGTERM]
    finally:
        for signum, handler in before.items():
            signal.signal(signum, handler)
        shutdown._stopping.clear()
