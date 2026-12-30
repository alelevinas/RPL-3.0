"""Databases without the `uq_course_user` constraint can have several rows for a user in a course, left by
simultaneous enrolments. The API must not add more, and must treat the existing ones as one enrolment."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import sqlalchemy as sa
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from rpl_users.src.deps.database import get_db_session
from rpl_users.src.main import app
from rpl_users.src.repositories.models.course_user import CourseUser


@pytest.fixture(name="without_unique_constraint")
def without_unique_constraint_fixture(users_api_dbsession: Session):
    table = CourseUser.__table__
    constraint = next(c for c in table.constraints if c.name == "uq_course_user")
    engine = users_api_dbsession.get_bind()
    users_api_dbsession.commit()  # In MySQL, dropping a table waits for the open transactions that used it
    table.drop(engine)
    table.constraints.remove(constraint)
    try:
        table.create(engine)
    finally:
        table.constraints.add(constraint)


@pytest.fixture(name="course_id")
def course_id_fixture(without_unique_constraint, course_with_superadmin_as_admin_user) -> int:
    return course_with_superadmin_as_admin_user["course"].id


@pytest.fixture(name="enrol_repeatedly")
def enrol_repeatedly_fixture(users_api_dbsession: Session, course_id, example_users, base_roles):
    """Saves one row for the regular user per value of `accepted`."""

    def enrol_repeatedly(*accepted_values: bool) -> list[int]:
        rows = [
            CourseUser(
                course_id=course_id,
                user_id=example_users["regular"].id,
                role_id=base_roles["student"].id,
                accepted=accepted,
            )
            for accepted in accepted_values
        ]
        for row in rows:
            users_api_dbsession.add(row)
            users_api_dbsession.commit()
        return [row.id for row in rows]

    return enrol_repeatedly


def _rows(db: Session, course_id: int, user_id: int) -> list[CourseUser]:
    db.commit()
    query = sa.select(CourseUser).where(CourseUser.course_id == course_id, CourseUser.user_id == user_id)
    return db.execute(query).scalars().all()


def test_courses_list_shows_the_course_once(
    users_api_client: TestClient, regular_auth_headers, example_users, course_id, enrol_repeatedly
):
    enrol_repeatedly(False, False)

    response = users_api_client.get("/api/v3/courses", headers=regular_auth_headers)
    assert response.status_code == status.HTTP_200_OK
    assert [(c["id"], c["enrolled"], c["accepted"]) for c in response.json()] == [(course_id, True, False)]

    user_id = example_users["regular"].id
    response = users_api_client.get(f"/api/v3/users/{user_id}/courses", headers=regular_auth_headers)
    assert response.status_code == status.HTTP_200_OK
    assert [c["id"] for c in response.json()] == [course_id]


@pytest.mark.parametrize("accepted_values", [(True, False), (False, True)])
def test_accepted_row_is_the_one_that_counts(
    users_api_client: TestClient,
    regular_auth_headers,
    admin_auth_headers,
    example_users,
    course_id,
    enrol_repeatedly,
    accepted_values,
):
    ids = enrol_repeatedly(*accepted_values)
    accepted_id = ids[accepted_values.index(True)]

    response = users_api_client.get(f"/api/v3/courses/{course_id}", headers=regular_auth_headers)
    assert response.status_code == status.HTTP_200_OK

    response = users_api_client.get(f"/api/v3/courses/{course_id}/users", headers=admin_auth_headers)
    assert response.status_code == status.HTTP_200_OK
    students = [u for u in response.json() if u["id"] == example_users["regular"].id]
    assert [(u["course_user_id"], u["accepted"]) for u in students] == [(accepted_id, True)]


def test_teacher_can_accept_the_student(
    users_api_client: TestClient,
    users_api_dbsession,
    regular_auth_headers,
    admin_auth_headers,
    email_handler,
    example_users,
    course_id,
    enrol_repeatedly,
):
    enrol_repeatedly(False, False, False)
    user_id = example_users["regular"].id

    response = users_api_client.patch(
        f"/api/v3/courses/{course_id}/users/{user_id}", json={"accepted": True}, headers=admin_auth_headers
    )
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["accepted"] is True
    assert len(email_handler.emails_sent()) == 1
    assert [row.accepted for row in _rows(users_api_dbsession, course_id, user_id)] == [True] * 3

    response = users_api_client.get(f"/api/v3/courses/{course_id}", headers=regular_auth_headers)
    assert response.status_code == status.HTTP_200_OK


def test_enrolling_again_does_not_add_another_row(
    users_api_client: TestClient,
    users_api_dbsession,
    regular_auth_headers,
    example_users,
    course_id,
    enrol_repeatedly,
):
    enrol_repeatedly(False, False)

    response = users_api_client.post(f"/api/v3/courses/{course_id}/enroll", headers=regular_auth_headers)
    assert response.status_code == status.HTTP_200_OK
    assert len(_rows(users_api_dbsession, course_id, example_users["regular"].id)) == 2


@pytest.mark.parametrize("who", ["student", "teacher"])
def test_leaving_or_being_removed_deletes_all_the_rows(
    users_api_client: TestClient,
    users_api_dbsession,
    regular_auth_headers,
    admin_auth_headers,
    example_users,
    course_id,
    enrol_repeatedly,
    who,
):
    enrol_repeatedly(True, False)
    user_id = example_users["regular"].id

    if who == "student":
        response = users_api_client.post(
            f"/api/v3/courses/{course_id}/unenroll", headers=regular_auth_headers
        )
    else:
        response = users_api_client.delete(
            f"/api/v3/courses/{course_id}/users/{user_id}", headers=admin_auth_headers
        )
    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert _rows(users_api_dbsession, course_id, user_id) == []


def test_simultaneous_enrolments_save_only_one(
    users_api_client: TestClient, users_api_dbsession, regular_auth_headers, example_users, course_id
):
    engine = users_api_dbsession.get_bind()
    if engine.dialect.name == "sqlite":
        pytest.skip("SQLite has no row locks; see TESTING.md to run this on MySQL")

    def session_per_request():
        with Session(engine, autoflush=False) as session:
            yield session

    app.dependency_overrides[get_db_session] = session_per_request
    user_id = example_users["regular"].id
    simultaneous = 4

    def enrol(barrier: Barrier) -> int:
        barrier.wait()
        url = f"/api/v3/courses/{course_id}/enroll"
        return users_api_client.post(url, headers=regular_auth_headers).status_code

    with ThreadPoolExecutor(simultaneous) as pool:
        for _ in range(10):
            barrier = Barrier(simultaneous)
            statuses = list(pool.map(enrol, [barrier] * simultaneous))
            assert statuses == [status.HTTP_200_OK] * simultaneous
            assert len(_rows(users_api_dbsession, course_id, user_id)) == 1
            users_api_client.post(f"/api/v3/courses/{course_id}/unenroll", headers=regular_auth_headers)
