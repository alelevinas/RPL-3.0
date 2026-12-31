from datetime import datetime
from fastapi.testclient import TestClient
from fastapi import status
from sqlalchemy.orm import Session
import pytest
import logging

from rpl_activities.src.repositories.models import aux_models
from rpl_activities.src.repositories.models.activity import Activity
from rpl_activities.src.repositories.models.activity_submission import ActivitySubmission
from rpl_activities.src.repositories.models.activity_category import ActivityCategory

from rpl_activities.src.repositories.models.io_test import IOTest
from rpl_activities.src.repositories.models.rpl_file import RPLFile
from rpl_activities.src.repositories.models.unit_test_suite import UnitTestSuite
from rpl_activities.src.services.rpl_files import ExtractedFilesDict
from rpl_activities.tests.conftest import ExamplesOfStartingFilesRawData, ExamplesOfSubmissionRawData


def test_get_submission(
    activities_api_client: TestClient,
    example_unit_test_suite: UnitTestSuite,
    example_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    response = activities_api_client.get(
        f"/api/v3/submissions/{example_submission.id}", headers=admin_auth_headers
    )
    assert response.status_code == status.HTTP_200_OK
    response_data = response.json()
    assert response_data["id"] == example_submission.id
    assert response_data["submission_rplfile_name"] == example_submission.solution_rplfile.file_name
    assert response_data["submission_rplfile_type"] == example_submission.solution_rplfile.file_type
    assert response_data["submission_rplfile_id"] == example_submission.solution_rplfile_id
    assert (
        response_data["activity_starting_rplfile_name"]
        == example_submission.activity.starting_rplfile.file_name
    )
    assert (
        response_data["activity_starting_rplfile_type"]
        == example_submission.activity.starting_rplfile.file_type
    )
    assert response_data["activity_starting_rplfile_id"] == example_submission.activity.starting_rplfile_id
    assert (
        response_data["activity_language"] == example_submission.activity.language
    )  # With version! (intended)
    assert response_data["is_io_tested"] == example_submission.activity.is_io_tested
    assert response_data["compilation_flags"] == example_submission.activity.compilation_flags
    assert (
        response_data["activity_unit_tests_content"]
        == example_submission.activity.unit_test_suite.test_rplfile.data.decode()
    )
    assert len(response_data["activity_io_tests_input"]) == len(example_submission.activity.io_tests)


def test_get_non_existent_submission_not_found(
    activities_api_client: TestClient,
    example_unit_test_suite: UnitTestSuite,
    example_submission: ActivitySubmission,
    admin_auth_headers: dict[str, str],
):
    response = activities_api_client.get("/api/v3/submissions/99999", headers=admin_auth_headers)
    assert response.status_code == status.HTTP_404_NOT_FOUND


# ==============================================================================


def test_create_submission(
    activities_api_client: TestClient,
    example_unit_test_suite: UnitTestSuite,
    example_activity: Activity,
    example_submission_raw_data: ExamplesOfSubmissionRawData,
    admin_auth_headers: dict[str, str],
):
    response = activities_api_client.post(
        f"/api/v3/courses/{example_activity.course_id}/activities/{example_activity.id}/submissions",
        files=example_submission_raw_data,
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_201_CREATED
    response_data = response.json()
    # the name contains date, course_id, activity_id and user_id; finishing with a SUBM suffix
    assert (
        f"__{example_activity.course_id}__{example_activity.id}__" in response_data["submission_rplfile_name"]
    )
    assert response_data["submission_rplfile_type"] == aux_models.RPLFileType.GZIP
    assert response_data["activity_starting_rplfile_name"] == example_activity.starting_rplfile.file_name
    assert response_data["activity_starting_rplfile_type"] == example_activity.starting_rplfile.file_type
    assert response_data["activity_starting_rplfile_id"] == example_activity.starting_rplfile_id
    assert response_data["activity_language"] == example_activity.language  # With version! (intended)
    assert response_data["is_io_tested"] == example_activity.is_io_tested

    # the submission's stored rplfile should contain both the ones from the student's solution (tiempo.c, tiempo.h) and the activities' starting files. Thus, it should also have overwritten any submission files that were marked as either "read" or "hidden" within the starting files that the teacher created.
    submission_rplfile = activities_api_client.get(
        f"/api/v3/courses/{example_activity.course_id}/extractedRPLFile/{response_data['submission_rplfile_id']}",
        headers=admin_auth_headers,
    )
    activity_rplfile = activities_api_client.get(
        f"/api/v3/courses/{example_activity.course_id}/extractedRPLFile/{example_activity.starting_rplfile_id}",
        headers=admin_auth_headers,
    )
    assert submission_rplfile.status_code == status.HTTP_200_OK
    subm_rplfile_data = submission_rplfile.json()
    act_rplfile_data = activity_rplfile.json()
    expected_filenames = {"main.c": "...", "tiempo.c": "...", "tiempo.h": "...", "files_metadata": "..."}
    assert subm_rplfile_data.keys() == expected_filenames.keys()
    assert "INTEGRATION_TEST_FAILED" not in subm_rplfile_data["tiempo.h"]
    assert subm_rplfile_data["tiempo.h"] == act_rplfile_data["tiempo.h"]
    assert subm_rplfile_data["main.c"] == act_rplfile_data["main.c"]


def test_create_submission_when_starting_files_have_no_metadata(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_unit_test_suite: UnitTestSuite,
    example_activity: Activity,
    admin_auth_headers: dict[str, str],
):
    """Starting files without a files_metadata entry (e.g. created by scripts) used to make every
    submission fail, reported as a 503 "queue unavailable"."""
    import io
    import tarfile
    from rpl_activities.src.repositories.models.rpl_file import RPLFile
    from rpl_activities.src.repositories.models import aux_models

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        content = b"int main(void) { return 0; }\n"
        info = tarfile.TarInfo(name="main.c")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    bare = RPLFile(id=40, file_name="bare.tar.gz", file_type=aux_models.RPLFileType.GZIP, data=buffer.getvalue())
    activities_api_dbsession.add(bare)
    example_activity.starting_rplfile_id = bare.id
    activities_api_dbsession.commit()

    response = activities_api_client.post(
        f"/api/v3/courses/{example_activity.course_id}/activities/{example_activity.id}/submissions",
        files=[("submission_files", ("main.c", b"int main(void) { return 1; }\n", "text/plain"))],
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_201_CREATED, response.text

    stored = activities_api_client.get(
        f"/api/v3/courses/{example_activity.course_id}/extractedRPLFile/{response.json()['submission_rplfile_id']}",
        headers=admin_auth_headers,
    )
    assert stored.status_code == status.HTTP_200_OK
    assert "return 1;" in stored.text


def test_what_a_student_sends_for_each_kind_of_starting_file(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_unit_test_suite: UnitTestSuite,
    example_activity: Activity,
    admin_auth_headers: dict[str, str],
):
    """The student's version counts in the files they can edit, even if they can't delete them. A
    file that the teacher deleted, but is still in the metadata, is an ordinary one."""
    import json
    from rpl_activities.src.deps import tar_utils
    from rpl_activities.src.repositories.models.rpl_file import RPLFile

    modes = ["read_write", "write_cant_delete", "read", "hidden"]
    metadata = json.dumps({f"{mode}.c": {"display": mode} for mode in modes} | {"deleted.c": {"display": "read"}})
    starting = {f"{mode}.c": b"teacher" for mode in modes} | {"files_metadata": metadata.encode()}
    activities_api_dbsession.add(
        RPLFile(
            id=41,
            file_name="modes.tar.gz",
            file_type=aux_models.RPLFileType.GZIP,
            data=tar_utils.compress_files_dict_to_tar_gz(starting),
        )
    )
    example_activity.starting_rplfile_id = 41
    activities_api_dbsession.commit()

    names = [*(f"{mode}.c" for mode in modes), "deleted.c", "new.c", "files_metadata"]
    response = activities_api_client.post(
        f"/api/v3/courses/{example_activity.course_id}/activities/{example_activity.id}/submissions",
        files=[("submission_files", (name, b"student", "text/plain")) for name in names],
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_201_CREATED, response.text

    stored = activities_api_client.get(
        f"/api/v3/courses/{example_activity.course_id}/extractedRPLFile/{response.json()['submission_rplfile_id']}",
        headers=admin_auth_headers,
    ).json()
    assert stored == {
        "read_write.c": "student",
        "write_cant_delete.c": "student",
        "read.c": "teacher",
        "hidden.c": "teacher",
        "deleted.c": "student",
        "new.c": "student",
        "files_metadata": metadata,
    }


def test_saving_a_failed_result_succeeds_and_stores_a_hint(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_unit_test_suite: UnitTestSuite,
    example_submission,
    admin_auth_headers: dict[str, str],
):
    """A failed result used to make the endpoint 500 in the hint step (the runner sends no exit
    code), after the result was already saved, so the runner retried and ran it again."""
    response = activities_api_client.post(
        f"/api/v3/submissions/{example_submission.id}/execLog",
        json={
            "tests_execution_result_status": "ERROR",
            "tests_execution_stage": "RUN",
            "tests_execution_exit_message": "Error en Running. Codigo Error 139",
            "tests_execution_stderr": "Segmentation fault (core dumped)",
            "tests_execution_stdout": "",
        },
        headers=admin_auth_headers,  # any bearer token: runner auth is overridden in tests
    )
    assert response.status_code == status.HTTP_201_CREATED, response.text
    activities_api_dbsession.refresh(example_submission)
    assert example_submission.status == "RUNTIME_ERROR"
    assert "memoria que no te pertenece" in example_submission.ai_hint


def test_an_error_without_a_known_pattern_gets_no_hint_without_an_ai_provider(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_unit_test_suite: UnitTestSuite,
    example_submission,
    admin_auth_headers: dict[str, str],
    monkeypatch,
):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_URL", raising=False)
    response = activities_api_client.post(
        f"/api/v3/submissions/{example_submission.id}/execLog",
        json={
            "tests_execution_result_status": "ERROR",
            "tests_execution_stage": "BUILD",
            "tests_execution_exit_message": "Error en Building. Codigo Error 2",
            "tests_execution_stderr": "main.c:1:26: error: expected ';' before '}' token",
            "tests_execution_stdout": "",
        },
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_201_CREATED, response.text
    activities_api_dbsession.refresh(example_submission)
    assert example_submission.status == "BUILD_ERROR"
    assert example_submission.ai_hint is None


def test_error_responses_carry_their_own_timestamp():
    import time
    from shared.dtos import ErrorResponseDTO

    first = ErrorResponseDTO(detail="a").timestamp
    time.sleep(0.01)
    assert ErrorResponseDTO(detail="b").timestamp > first


def test_the_hint_is_saved_together_with_the_final_status(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_unit_test_suite: UnitTestSuite,
    example_submission,
    admin_auth_headers: dict[str, str],
):
    """The live stream sends the result as soon as the status is final. The hint used to be
    saved after it, so a student watching live never saw it until reloading the page."""
    from unittest.mock import patch
    from rpl_activities.src.repositories.submissions import SubmissionsRepository
    from rpl_activities.src.services.ai_hints import AIHintsService

    status_updates = []
    original_update = SubmissionsRepository.update_submission_status

    def recording_update(self, submission, new_status, ai_hint=None):
        status_updates.append((new_status, ai_hint))
        return original_update(self, submission, new_status, ai_hint=ai_hint)

    with patch.object(SubmissionsRepository, "update_submission_status", recording_update), patch.object(
        AIHintsService, "generate_hint", return_value="Look at the line the compiler points to."
    ):
        response = activities_api_client.post(
            f"/api/v3/submissions/{example_submission.id}/execLog",
            json={
                "tests_execution_result_status": "ERROR",
                "tests_execution_stage": "BUILD",
                "tests_execution_exit_message": "Error en Building. Codigo Error 2",
                "tests_execution_stderr": "main.c:1:26: error: expected ';' before '}' token",
                "tests_execution_stdout": "",
            },
            headers=admin_auth_headers,
        )
    assert response.status_code == status.HTTP_201_CREATED, response.text
    assert status_updates == [("BUILD_ERROR", "Look at the line the compiler points to.")]


def test_a_successful_submission_gets_no_hint(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_unit_test_suite: UnitTestSuite,
    example_submission,
    admin_auth_headers: dict[str, str],
):
    from unittest.mock import patch
    from rpl_activities.src.services.ai_hints import AIHintsService

    with patch.object(AIHintsService, "generate_hint") as generate_hint:
        response = activities_api_client.post(
            f"/api/v3/submissions/{example_submission.id}/execLog",
            json={
                "tests_execution_result_status": "OK",
                "tests_execution_stage": "COMPLETE",
                "tests_execution_exit_message": "Completed all stages",
                "tests_execution_stderr": "",
                "tests_execution_stdout": "",
                "unit_test_suite_result_summary": {
                    "amount_passed": 1,
                    "amount_failed": 0,
                    "amount_errored": 0,
                    "single_test_reports": [{"name": "test_1", "status": "PASSED", "messages": None}],
                },
            },
            headers=admin_auth_headers,
        )
    assert response.status_code == status.HTTP_201_CREATED, response.text
    activities_api_dbsession.refresh(example_submission)
    assert example_submission.status == "SUCCESS"
    generate_hint.assert_not_called()
    assert example_submission.ai_hint is None


def mark_as_final(client: TestClient, submission: ActivitySubmission, headers, activity_id: int | None = None):
    activity_id = activity_id or submission.activity_id
    return client.put(
        f"/api/v3/courses/1/activities/{activity_id}/submissions/{submission.id}/final", headers=headers
    ).status_code


def test_mark_a_successful_submission_as_definitive_only_once(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_submission: ActivitySubmission,
    example_failed_submission: ActivitySubmission,
    regular_auth_headers,
):
    assert mark_as_final(activities_api_client, example_failed_submission, regular_auth_headers) == 409
    example_submission.status = aux_models.SubmissionStatus.SUCCESS
    example_failed_submission.status = aux_models.SubmissionStatus.SUCCESS
    activities_api_dbsession.commit()

    assert mark_as_final(activities_api_client, example_submission, regular_auth_headers) == 200
    assert mark_as_final(activities_api_client, example_submission, regular_auth_headers) == 200
    assert mark_as_final(activities_api_client, example_failed_submission, regular_auth_headers) == 409


def test_cannot_mark_someone_elses_submission_or_one_of_another_activity(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_submission: ActivitySubmission,
    regular_auth_headers,
    admin_auth_headers,
):
    example_submission.status = aux_models.SubmissionStatus.SUCCESS
    activities_api_dbsession.commit()
    assert mark_as_final(activities_api_client, example_submission, admin_auth_headers) == 403
    assert mark_as_final(activities_api_client, example_submission, regular_auth_headers, activity_id=99) == 404

    example_submission.user_id = 99
    activities_api_dbsession.commit()
    assert mark_as_final(activities_api_client, example_submission, regular_auth_headers) == 403


def test_a_result_with_very_long_texts_is_saved_shortened(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_unit_test_suite: UnitTestSuite,
    example_submission,
    admin_auth_headers: dict[str, str],
):
    """A failing Go test printed 11 MB. MySQL refused it, so the submission stayed in PROCESSING."""
    long_text = "inicio " + "ñ😀" * 500_000 + " final"
    response = activities_api_client.post(
        f"/api/v3/submissions/{example_submission.id}/execLog",
        json={
            "tests_execution_result_status": "OK",
            "tests_execution_stage": "COMPLETE",
            "tests_execution_exit_message": long_text,
            "tests_execution_stderr": long_text,
            "tests_execution_stdout": long_text,
            "unit_test_suite_result_summary": {
                "amount_passed": 1,
                "amount_failed": 1,
                "amount_errored": 0,
                "single_test_reports": [
                    {"name": long_text, "status": "FAILED", "messages": long_text},
                    {"name": "TestCorto", "status": "PASSED", "messages": "todo bien"},
                ],
            },
        },
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_201_CREATED, response.text
    activities_api_dbsession.refresh(example_submission)
    assert example_submission.status == "FAILURE"

    log = example_submission.tests_execution_log
    long_run, short_run = log.unit_test_runs
    for text in (log.stderr, log.stdout, long_run.error_messages):
        assert len(text.encode()) <= 65_535  # a MySQL TEXT column
        assert text.startswith("inicio") and text.endswith("final")
        assert "[... texto recortado ...]" in text
    for name in (log.exit_message, long_run.test_name):
        assert len(name) <= 255
        assert name.startswith("inicio") and name.endswith("final")
    assert (short_run.test_name, short_run.error_messages) == ("TestCorto", "todo bien")


def test_long_student_output_is_shortened_and_does_not_pass(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_activity_with_io_tests: Activity,
    example_io_tests: list[IOTest],
    example_submission,
    admin_auth_headers: dict[str, str],
):
    example_submission.activity_id = example_activity_with_io_tests.id
    activities_api_dbsession.commit()
    response = activities_api_client.post(
        f"/api/v3/submissions/{example_submission.id}/execLog",
        json={
            "tests_execution_result_status": "OK",
            "tests_execution_stage": "COMPLETE",
            "tests_execution_exit_message": "Completed all stages",
            "tests_execution_stderr": "",
            "tests_execution_stdout": "",
            "all_student_only_outputs_from_iotests_runs": ["x" * 100_000 for _ in example_io_tests],
        },
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_201_CREATED, response.text
    activities_api_dbsession.refresh(example_submission)
    assert example_submission.status == "FAILURE"
    runs = example_submission.tests_execution_log.io_test_runs
    assert len(runs) == len(example_io_tests)
    for run in runs:
        assert len(run.run_output) <= 10_000


@pytest.mark.parametrize("length", [0, 9_999, 10_000])
def test_texts_that_fit_are_not_changed(length):
    from rpl_activities.src.repositories.activity_tests import shorten

    assert shorten("a" * length) == "a" * length
    assert shorten(None) is None


def test_a_correct_output_longer_than_the_limit_passes(
    activities_api_client: TestClient,
    activities_api_dbsession,
    example_activity_with_io_tests: Activity,
    example_io_tests: list[IOTest],
    example_submission,
    admin_auth_headers: dict[str, str],
):
    for io_test in example_io_tests:
        io_test.test_out = "x" * 20_000
    example_submission.activity_id = example_activity_with_io_tests.id
    activities_api_dbsession.commit()
    response = activities_api_client.post(
        f"/api/v3/submissions/{example_submission.id}/execLog",
        json={
            "tests_execution_result_status": "OK",
            "tests_execution_stage": "COMPLETE",
            "tests_execution_exit_message": "Completed all stages",
            "tests_execution_stderr": "",
            "tests_execution_stdout": "",
            "all_student_only_outputs_from_iotests_runs": ["x" * 20_000 for _ in example_io_tests],
        },
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_201_CREATED, response.text
    activities_api_dbsession.refresh(example_submission)
    assert example_submission.status == "SUCCESS"
    # The web app compares them again to show each test.
    for run in example_submission.tests_execution_log.io_test_runs:
        assert run.run_output == run.expected_output


def test_a_students_submissions_are_asked_for_in_the_activitys_course(
    activities_api_client: TestClient, activities_api_dbsession, example_submission, admin_auth_headers
):
    activity = example_submission.activity
    url = f"/api/v3/courses/{activity.course_id}/activities/{activity.id}/students/{example_submission.user_id}/submissions"
    assert activities_api_client.get(url, headers=admin_auth_headers).status_code == status.HTTP_200_OK
    activity.course_id += 1
    activities_api_dbsession.commit()
    response = activities_api_client.get(url, headers=admin_auth_headers)
    assert response.status_code == status.HTTP_403_FORBIDDEN, response.text
