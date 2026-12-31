from datetime import datetime

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from rpl_activities.src.deps.auth import get_all_students_course_users_for_current_user
from rpl_activities.src.main import app
from rpl_activities.src.repositories.models.activity_submission import ActivitySubmission


class Student:
    id = 5
    user_id = 2
    name = "Student"
    surname = "Two"
    username = "student2"
    student_id = "2"


@pytest.fixture(name="late_submission")
def late_submission_fixture(activities_api_dbsession: Session, example_submission: ActivitySubmission):
    """Sent on August 10 at 22:30 in Argentina, which is already August 11 in UTC."""
    example_submission.date_created = datetime(2026, 8, 11, 1, 30)
    activities_api_dbsession.commit()
    app.dependency_overrides[get_all_students_course_users_for_current_user] = lambda: [Student()]
    yield example_submission


def test_submissions_belong_to_their_day_in_argentina(
    activities_api_client: TestClient, late_submission: ActivitySubmission, admin_auth_headers
):
    url = "/api/v3/stats/courses/1/submissions"
    by_date = activities_api_client.get(url, params={"group_by": "date"}, headers=admin_auth_headers)
    assert by_date.status_code == status.HTTP_200_OK
    assert [day["date"] for day in by_date.json()["metadata"]] == ["2026-08-10"]

    for day, amount in (("2026-08-10", 1), ("2026-08-11", 0)):
        response = activities_api_client.get(
            url, params={"group_by": "user", "date": day}, headers=admin_auth_headers
        )
        assert response.json()["submissions_stats"][0]["total_submissions"] == amount


def test_submission_date_is_in_argentina_time(
    activities_api_client: TestClient, late_submission: ActivitySubmission, regular_auth_headers
):
    response = activities_api_client.get(
        f"/api/v3/courses/1/activities/{late_submission.activity_id}/submissions", headers=regular_auth_headers
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    assert response.json()[0]["submission_date"] == "2026-08-10T22:30:00"
