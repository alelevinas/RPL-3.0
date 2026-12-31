"""Values that don't fit in their column get a message that says so, not a 500. SQLite has no limits, so
the tests that send real values only run on MySQL: see TESTING.md."""

import random

import pymysql
import pytest
import sqlalchemy as sa
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy.exc import DataError

from rpl_activities.src.repositories.categories import CategoriesRepository
from rpl_activities.src.repositories.models.rpl_file import RPLFile
from shared.db_errors import too_long_message

TOO_LARGE = "El contenido es demasiado grande: el máximo es 64 KB (los archivos, ya comprimidos)."
# Random, so compressing doesn't make it fit.
BIG_FILE = random.Random(1).randbytes(70_000)


def data_error(code: int, message: str) -> DataError:
    return DataError("INSERT", {}, pymysql.err.DataError(code, message))


@pytest.mark.parametrize(
    "column,message",
    [
        ("data", TOO_LARGE),
        ("name", "El nombre supera el largo máximo."),
        ("description", "La descripción supera el largo máximo."),
        ("img_uri", "Uno de los datos supera el largo máximo."),
    ],
)
def test_message_for_each_column(column, message):
    assert too_long_message(data_error(1406, f"Data too long for column '{column}' at row 1")) == message


def test_other_data_errors_have_no_message():
    assert too_long_message(data_error(1264, "Out of range value for column 'points' at row 1")) is None


def test_the_api_answers_with_the_message(
    activities_api_client: TestClient, admin_auth_headers, example_category, monkeypatch
):
    def fail(*_):
        raise data_error(1406, "Data too long for column 'name' at row 1")

    monkeypatch.setattr(CategoriesRepository, "create_category", fail)
    response = activities_api_client.post(
        f"/api/v3/courses/{example_category.course_id}/activityCategories",
        headers=admin_auth_headers,
        json={"name": "x" * 300},
    )

    assert response.status_code == status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    assert response.json()["detail"] == "El nombre supera el largo máximo."


@pytest.fixture(name="on_mysql")
def on_mysql_fixture(activities_api_dbsession):
    if activities_api_dbsession.get_bind().dialect.name == "sqlite":
        pytest.skip("SQLite has no length limits; see TESTING.md to run this on MySQL")
    yield
    activities_api_dbsession.rollback()  # The tests share one session; in the API each request has its own


def test_submission_too_large(
    on_mysql, activities_api_client: TestClient, regular_auth_headers, example_activity, test_mq_sender
):
    response = activities_api_client.post(
        f"/api/v3/courses/{example_activity.course_id}/activities/{example_activity.id}/submissions",
        headers=regular_auth_headers,
        files=[("submission_files", ("extra.c", BIG_FILE))],
    )

    assert response.status_code == status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    assert response.json()["detail"] == TOO_LARGE
    assert test_mq_sender.sent == []


@pytest.mark.parametrize(
    "method,path,body,message",
    [
        ("patch", "", {"files": [("starting_files", ("main.c", BIG_FILE))]}, TOO_LARGE),
        ("patch", "", {"data": {"name": "x" * 600}}, "El nombre supera el largo máximo."),
        ("patch", "", {"data": {"description": "ñ" * 40_000}}, "La descripción supera el largo máximo."),
        ("post", "/unittests", {"json": {"unit_tests_code": "x" * 70_000}}, TOO_LARGE),
        (
            "post",
            "/iotests",
            {"json": {"name": "t", "test_in": "x" * 70_000, "test_out": ""}},
            "La entrada de la prueba supera el largo máximo.",
        ),
    ],
)
def test_activity_values_too_long(
    on_mysql, activities_api_client: TestClient, admin_auth_headers, example_activity, method, path, body, message
):
    url = f"/api/v3/courses/{example_activity.course_id}/activities/{example_activity.id}{path}"
    response = activities_api_client.request(method, url, headers=admin_auth_headers, **body)

    assert response.status_code == status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    assert response.json()["detail"] == message


@pytest.mark.parametrize("too_long", ["description", "files"])
def test_a_refused_edit_saves_nothing(
    on_mysql, activities_api_client: TestClient, activities_api_dbsession, admin_auth_headers, example_activity, too_long
):
    url = f"/api/v3/courses/{example_activity.course_id}/activities/{example_activity.id}"
    rplfile = example_activity.starting_rplfile
    before = (example_activity.name, example_activity.description, rplfile.data)

    response = activities_api_client.patch(
        url,
        headers=admin_auth_headers,
        data={"name": "new name", "description": "x" * 70_000 if too_long == "description" else "new"},
        files=[("starting_files", ("main.c", BIG_FILE if too_long == "files" else b"int main() {}"))],
    )

    assert response.status_code == status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    activities_api_dbsession.rollback()
    activities_api_dbsession.refresh(example_activity)
    activities_api_dbsession.refresh(rplfile)
    assert (example_activity.name, example_activity.description, rplfile.data) == before


def test_a_refused_new_activity_leaves_no_file(
    on_mysql, activities_api_client: TestClient, activities_api_dbsession, admin_auth_headers, example_category
):
    count = sa.select(sa.func.count()).select_from(RPLFile)
    before = activities_api_dbsession.execute(count).scalar()

    response = activities_api_client.post(
        f"/api/v3/courses/{example_category.course_id}/activities",
        headers=admin_auth_headers,
        data={"category_id": example_category.id, "name": "n", "description": "x" * 70_000, "language": "c",
              "points": 1, "active": True},
        files=[("starting_files", ("main.c", b"int main() {}"))],
    )

    assert response.status_code == status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    activities_api_dbsession.rollback()
    assert activities_api_dbsession.execute(count).scalar() == before
