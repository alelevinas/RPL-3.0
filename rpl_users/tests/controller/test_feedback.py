from datetime import datetime, timedelta

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from rpl_users.src.repositories.models.feedback import Feedback
from rpl_users.src.repositories.models.user import User

URL = "/api/v3/feedback"
VALID = {"category": "problem", "message": "  No puedo entregar 😕  ", "page": "/courses/1/activities/2"}


def test_feedback_is_saved_with_its_context(
    users_api_client: TestClient,
    users_api_dbsession: Session,
    example_users: dict[str, User],
    regular_auth_headers: dict[str, str],
):
    response = users_api_client.post(URL, json=VALID, headers={**regular_auth_headers, "User-Agent": "Firefox " + "x" * 300})

    assert response.status_code == status.HTTP_201_CREATED
    saved = users_api_dbsession.get(Feedback, response.json()["id"])
    assert saved.user_id == example_users["regular"].id
    assert saved.category == "problem"
    assert saved.message == "No puedo entregar 😕"
    assert saved.page == "/courses/1/activities/2"
    assert saved.user_agent.startswith("Firefox") and len(saved.user_agent) == 255


def test_feedback_needs_a_logged_in_user(users_api_client: TestClient):
    response = users_api_client.post(URL, json=VALID)
    assert response.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)


@pytest.mark.parametrize("change", [{"message": "   "}, {"message": "x" * 5001}, {"category": "other"}, {"page": "/" * 256}])
def test_invalid_feedback_is_rejected(
    users_api_client: TestClient, users_api_dbsession: Session, regular_auth_headers: dict[str, str], change: dict
):
    response = users_api_client.post(URL, json={**VALID, **change}, headers=regular_auth_headers)
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    assert users_api_dbsession.query(Feedback).count() == 0


def test_a_user_can_send_ten_messages_an_hour(
    users_api_client: TestClient,
    users_api_dbsession: Session,
    regular_auth_headers: dict[str, str],
    admin_auth_headers: dict[str, str],
):
    for _ in range(10):
        assert users_api_client.post(URL, json=VALID, headers=regular_auth_headers).status_code == 201
    assert users_api_client.post(URL, json=VALID, headers=regular_auth_headers).status_code == 429
    assert users_api_client.post(URL, json=VALID, headers=admin_auth_headers).status_code == 201

    users_api_dbsession.query(Feedback).update({"date_created": datetime.now() - timedelta(minutes=61)})
    users_api_dbsession.commit()
    assert users_api_client.post(URL, json=VALID, headers=regular_auth_headers).status_code == 201
