import json
from fastapi.testclient import TestClient
from fastapi import status
from sqlalchemy.orm import Session
import logging

from rpl_activities.src.repositories.models import aux_models
from rpl_activities.src.repositories.models.activity import Activity
from rpl_activities.src.repositories.models.activity_submission import ActivitySubmission
from rpl_activities.src.repositories.models.rpl_file import RPLFile


def test_get_raw_rplfile_success(activities_api_client: TestClient, example_basic_rplfiles: list[RPLFile]):
    response = activities_api_client.get(
        f"/api/v3/RPLFile/{example_basic_rplfiles[0].id}", headers={"Authorization": "Bearer test"}
    )
    assert response.status_code == status.HTTP_200_OK
    assert response.content == example_basic_rplfiles[0].data
    assert response.headers["Content-Type"] == example_basic_rplfiles[0].file_type


def test_get_nonexistent_raw_rplfile(activities_api_client: TestClient):
    response = activities_api_client.get("/api/v3/RPLFile/99999", headers={"Authorization": "Bearer test"})
    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_get_extracted_rplfile_for_teacher_returns_all_inner_files(
    activities_api_client: TestClient,
    example_activity_with_io_tests: Activity,
    example_basic_rplfiles: list[RPLFile],
    admin_auth_headers,
):
    response = activities_api_client.get(
        f"/api/v3/courses/{example_activity_with_io_tests.course_id}/extractedRPLFile/{example_basic_rplfiles[0].id}",
        headers=admin_auth_headers,
    )
    assert response.status_code == status.HTTP_200_OK
    content = json.loads(response.content)
    assert "assignment_main.py" in content
    assert "main.c" in content


def test_get_extracted_rplfile_for_teacher_logged_as_student_returns_forbidden(
    activities_api_client: TestClient,
    example_activity_with_io_tests: Activity,
    example_basic_rplfiles: list[RPLFile],
    regular_auth_headers,
):
    response = activities_api_client.get(
        f"/api/v3/courses/{example_activity_with_io_tests.course_id}/extractedRPLFile/{example_basic_rplfiles[0].id}",
        headers=regular_auth_headers,
    )
    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_get_extracted_rplfile_for_student_only_returns_not_hidden_inner_files(
    activities_api_client: TestClient,
    example_activity_with_io_tests: Activity,
    example_basic_rplfiles: list[RPLFile],
    regular_auth_headers,
):
    response = activities_api_client.get(
        f"/api/v3/courses/{example_activity_with_io_tests.course_id}/extractedRPLFileForStudent/{example_basic_rplfiles[0].id}",
        headers=regular_auth_headers,
    )
    assert response.status_code == status.HTTP_200_OK
    content = json.loads(response.content)
    assert "assignment_main.py" in content
    assert "main.c" not in content  # This is hidden


REGULAR = 2
SOMEONE_ELSE = 99


def add_submission(db: Session, activity: Activity, rplfile: RPLFile, user_id: int, is_final=False):
    submission = ActivitySubmission(
        activity_id=activity.id,
        user_id=user_id,
        solution_rplfile_id=rplfile.id,
        is_final_solution=is_final,
        status=aux_models.SubmissionStatus.SUCCESS,
    )
    db.add(submission)
    db.commit()
    return submission


def test_get_multiple_extracted_rplfiles_for_student_returns_only_not_hidden_inner_files_from_all_of_them(
    activities_api_client: TestClient,
    example_activity_with_io_tests: Activity,
    example_basic_rplfiles: list[RPLFile],
    regular_auth_headers,
    activities_api_dbsession: Session,
):
    add_submission(activities_api_dbsession, example_activity_with_io_tests, example_basic_rplfiles[1], REGULAR)
    response = activities_api_client.get(
        f"/api/v3/courses/{example_activity_with_io_tests.course_id}/extractedRPLFilesForStudent/{example_basic_rplfiles[0].id},{example_basic_rplfiles[1].id}",
        headers=regular_auth_headers,
    )
    assert response.status_code == status.HTTP_200_OK
    content = json.loads(response.content)
    assert "assignment_main.py" in content[0]
    assert "main.c" not in content[0]  # This is hidden
    assert "assignment_main.py" in content[1]
    assert "main.c" not in content[1]  # This is hidden


def get_file_as_student(client: TestClient, course_id: int, rplfile: RPLFile, headers):
    urls = [
        f"/api/v3/courses/{course_id}/extractedRPLFileForStudent/{rplfile.id}",
        f"/api/v3/courses/{course_id}/extractedRPLFilesForStudent/{rplfile.id}",
    ]
    statuses = {client.get(url, headers=headers).status_code for url in urls}
    assert len(statuses) == 1
    return statuses.pop()


def test_a_student_cannot_read_unit_tests_or_a_submission_that_is_not_definitive(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_unit_test_suite,
    example_activity: Activity,
    example_basic_rplfiles: list[RPLFile],
    regular_auth_headers,
):
    # Even with their own definitive solution.
    add_submission(activities_api_dbsession, example_activity, example_basic_rplfiles[0], REGULAR, is_final=True)
    add_submission(activities_api_dbsession, example_activity, example_basic_rplfiles[1], SOMEONE_ELSE)
    for rplfile in (example_basic_rplfiles[1], example_basic_rplfiles[2]):
        assert get_file_as_student(activities_api_client, 1, rplfile, regular_auth_headers) == 404


def test_a_student_reads_others_definitive_solutions_only_after_marking_their_own(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_activity: Activity,
    example_basic_rplfiles: list[RPLFile],
    regular_auth_headers,
):
    others = example_basic_rplfiles[1]
    add_submission(activities_api_dbsession, example_activity, others, SOMEONE_ELSE, is_final=True)
    own = add_submission(activities_api_dbsession, example_activity, example_basic_rplfiles[0], REGULAR)
    list_url = f"/api/v3/courses/1/activities/{example_activity.id}/allFinalSubmissions"

    assert get_file_as_student(activities_api_client, 1, others, regular_auth_headers) == 404
    assert activities_api_client.get(list_url, headers=regular_auth_headers).status_code == 403

    own.is_final_solution = True
    activities_api_dbsession.commit()

    assert get_file_as_student(activities_api_client, 1, others, regular_auth_headers) == 200
    listed = activities_api_client.get(list_url, headers=regular_auth_headers).json()
    # Their own comes first, even if someone else marked theirs before.
    assert listed["submission_rplfile_ids"] == [example_basic_rplfiles[0].id, others.id]
    assert listed["own_submission_rplfile_ids"] == [example_basic_rplfiles[0].id]


def test_a_hidden_activity_leaves_a_student_only_their_own_files(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_activity: Activity,
    example_basic_rplfiles: list[RPLFile],
    regular_auth_headers,
):
    own, others = example_basic_rplfiles[0], example_basic_rplfiles[1]
    add_submission(activities_api_dbsession, example_activity, own, REGULAR, is_final=True)
    add_submission(activities_api_dbsession, example_activity, others, SOMEONE_ELSE, is_final=True)
    example_activity.active = False
    activities_api_dbsession.commit()

    assert get_file_as_student(activities_api_client, 1, own, regular_auth_headers) == 200
    assert get_file_as_student(activities_api_client, 1, others, regular_auth_headers) == 404


def test_files_of_another_course_are_not_found_for_students_or_teachers(
    activities_api_client: TestClient,
    activities_api_dbsession: Session,
    example_activity: Activity,
    example_starting_rplfile: RPLFile,
    regular_auth_headers,
    admin_auth_headers,
):
    example_activity.course_id = 2
    activities_api_dbsession.commit()
    assert get_file_as_student(activities_api_client, 1, example_starting_rplfile, regular_auth_headers) == 404
    assert get_file_as_student(activities_api_client, 1, example_starting_rplfile, admin_auth_headers) == 404
    url = f"/api/v3/courses/1/extractedRPLFile/{example_starting_rplfile.id}"
    assert activities_api_client.get(url, headers=admin_auth_headers).status_code == 404
