"""Tests for /readyz, the switch for the API pages, and the version the code expects."""

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.core import readiness
from app.db.session import get_session
from app.main import app, create_app, docs_enabled


def real_head() -> str:
    return readiness.expected_version()


@pytest.fixture
async def client(db_session):
    app.dependency_overrides[get_session] = lambda: db_session
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


async def set_version(session, version):
    await session.execute(text("DROP TABLE IF EXISTS alembic_version"))
    if version is not None:
        await session.execute(
            text("CREATE TABLE alembic_version (version_num varchar(32) NOT NULL)")
        )
        await session.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": version})


async def test_the_code_knows_the_newest_migration():
    assert readiness.expected_version() == real_head()
    assert len(real_head()) == 12  # an Alembic revision id


async def test_a_database_at_the_right_version_is_ready(client, db_session):
    await set_version(db_session, real_head())

    response = await client.get("/readyz")

    assert (response.status_code, response.json()) == (200, {"status": "ready"})


async def test_an_older_database_is_not_ready_and_the_answer_says_to_migrate(client, db_session):
    await set_version(db_session, "000000000000")

    response = await client.get("/readyz")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not ready" and "run the migrations" in body["problem"]


async def test_a_database_without_tables_is_not_ready(client, db_session):
    await set_version(db_session, None)

    response = await client.get("/readyz")

    assert response.status_code == 503 and "no tables yet" in response.json()["problem"]


async def test_an_unreachable_database_is_not_ready_and_nothing_about_it_leaks(client):
    class DeadSession:
        async def scalar(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("password=hunter2 host=10.0.0.5"))

    app.dependency_overrides[get_session] = lambda: DeadSession()

    response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "not ready", "problem": "the database cannot be reached"}
    assert "hunter2" not in response.text and "10.0.0.5" not in response.text


async def test_a_lost_connection_is_not_ready_either(client):
    class DeadSession:
        async def scalar(self, *args, **kwargs):
            raise ConnectionRefusedError("password=hunter2")

    app.dependency_overrides[get_session] = lambda: DeadSession()

    response = await client.get("/readyz")

    assert response.status_code == 503 and "hunter2" not in response.text


async def test_liveness_does_not_look_at_the_database(client):
    class DeadSession:
        async def scalar(self, *args, **kwargs):
            raise AssertionError("healthz must not touch the database")

    app.dependency_overrides[get_session] = lambda: DeadSession()

    assert (await client.get("/healthz")).json() == {"status": "ok"}


# --- the switch for the interactive API pages ------------------------------------------------


@pytest.mark.parametrize(("enabled", "status"), [(True, 200), (False, 404)])
async def test_the_api_pages_can_be_switched_off(enabled, status):
    transport = httpx.ASGITransport(app=create_app(enabled), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        assert (await http.get("/docs")).status_code == status
        assert (await http.get("/openapi.json")).status_code == status
        assert (await http.get("/redoc")).status_code == 404  # never offered
        assert (await http.get("/healthz")).status_code == 200  # the rest still works


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, True),
        ("true", True),
        ("1", True),
        ("", True),
        ("false", False),
        ("FALSE", False),
        ("0", False),
        ("no", False),
        (" off ", False),
    ],
)
def test_the_environment_decides_whether_the_api_pages_are_on(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("ENABLE_DOCS", raising=False)
    else:
        monkeypatch.setenv("ENABLE_DOCS", value)

    assert docs_enabled() is expected


def test_a_project_without_migrations_cannot_say_what_version_it_expects(monkeypatch):
    class NoMigrations:
        def get_current_head(self):
            return None

    monkeypatch.setattr(readiness.ScriptDirectory, "from_config", lambda config: NoMigrations())
    readiness.expected_version.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="no migrations"):
            readiness.expected_version()
    finally:
        readiness.expected_version.cache_clear()  # the next test reads the real one again
