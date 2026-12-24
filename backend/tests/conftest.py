"""Shared test setup: a database session that only ever touches a test database."""

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from dotenv import dotenv_values
from sqlalchemy import URL, make_url, pool, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.models import Base


def test_database_url() -> URL:
    if value := os.environ.get("TEST_DATABASE_URL"):
        return make_url(value)

    env_file = Path(__file__).resolve().parents[2] / ".env"
    env = dotenv_values(env_file, encoding="utf-8-sig", interpolate=False)
    if not env.get("POSTGRES_USER") or not env.get("POSTGRES_PASSWORD"):
        pytest.skip("No test database configured")

    return URL.create(
        "postgresql+asyncpg",
        username=env["POSTGRES_USER"],
        password=env["POSTGRES_PASSWORD"],
        host="127.0.0.1",
        port=5433,
        database="pr_reviewer_test",
    )


test_database_url.__test__ = False  # a helper: stop pytest from running it as a test


async def create_database_if_missing(url: URL) -> None:
    # You cannot connect to a database that does not exist yet, so ask the built-in one.
    engine = create_async_engine(
        url.set(database="postgres"), poolclass=pool.NullPool, isolation_level="AUTOCOMMIT"
    )
    try:
        async with engine.connect() as connection:
            exists = await connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
            )
            if not exists:
                name = engine.dialect.identifier_preparer.quote(url.database)
                await connection.execute(text(f"CREATE DATABASE {name}"))
    except OSError:
        pytest.skip("Test database is not reachable. Is Docker running?")
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """A session with our tables ready. Everything the test does is undone afterwards."""
    url = test_database_url()
    if not (url.database or "").endswith("_test"):
        pytest.fail("Refusing to run tests: the database name must end in _test")

    await create_database_if_missing(url)

    engine = create_async_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.run_sync(Base.metadata.create_all)
            # A commit inside the test only closes a savepoint. The outer transaction stays open.
            async with AsyncSession(
                connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                yield session
            await transaction.rollback()
    finally:
        await engine.dispose()


# --- the HTTP API --------------------------------------------------------------------------

DASHBOARD = "http://dashboard.test"


class FakeGitHubLogin:
    """Stands in for github.com and api.github.com during a login. Records what was asked."""

    def __init__(self):
        self.user = {"id": 5001, "login": "alice", "avatar_url": "https://avatars.test/alice"}
        self.installations = [
            {"id": 7001, "account": {"login": "alice", "type": "User", "id": 5001}},
        ]
        self.token_response = {"access_token": "ghu_faketoken", "token_type": "bearer"}
        self.token_status = 200
        self.requests = []

    def __call__(self, request):
        import httpx

        self.requests.append(request)
        path = request.url.path
        if request.url.host == "github.com" and path == "/login/oauth/access_token":
            return httpx.Response(self.token_status, json=self.token_response)
        if path == "/user":
            return httpx.Response(200, json=self.user)
        if path == "/user/installations":
            page = int(request.url.params.get("page", "1"))
            per_page = int(request.url.params.get("per_page", "30"))
            chunk = self.installations[(page - 1) * per_page : page * per_page]
            return httpx.Response(
                200, json={"total_count": len(self.installations), "installations": chunk}
            )
        return httpx.Response(404, json={"message": "unexpected"})


class KeepOpen:
    """Lets code that does `async with factory() as session` use the test session, unclosed."""

    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
async def api(db_session, monkeypatch):
    """A client for the real app, wired to the test database and a fake GitHub.

    Requests carry the dashboard's address as their Origin, like a browser would.
    """
    import httpx

    from app.api.deps import get_http_client
    from app.api.reviews import get_session_factory
    from app.core.config import get_settings
    from app.db.session import get_session
    from app.main import app

    for name, value in {
        "DATABASE_URL": "postgresql+asyncpg://unused:unused@localhost/unused",
        "GITHUB_WEBHOOK_SECRET": "fake-webhook-secret-for-tests-only",
        "GITHUB_APP_CLIENT_ID": "Iv23fake",
        "GITHUB_PRIVATE_KEY_PATH": "/does/not/matter",
        "GITHUB_APP_CLIENT_SECRET": "fake-client-secret",
        "PUBLIC_BASE_URL": "http://test",
        "FRONTEND_ORIGIN": DASHBOARD,
        "ADMIN_GITHUB_LOGINS": "operator",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()

    github = FakeGitHubLogin()
    github_http = httpx.AsyncClient(transport=httpx.MockTransport(github))

    async def fake_http():
        yield github_http

    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_http_client] = fake_http
    app.dependency_overrides[get_session_factory] = lambda: lambda: KeepOpen(db_session)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers={"Origin": DASHBOARD}
    ) as client:
        client.github = github
        yield client
    await github_http.aclose()
    app.dependency_overrides.clear()
    get_settings.cache_clear()


@pytest.fixture
def login(api, db_session):
    """`await login(user)` makes `api` act as that person."""
    from factories import login_token

    async def do_login(user):
        api.cookies.set("session", await login_token(db_session, user))

    return do_login
