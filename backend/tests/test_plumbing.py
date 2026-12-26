"""Tests for the small connectors that the other tests replace with fakes."""

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_http_client
from app.core.config import get_settings
from app.db.session import get_engine, get_session
from app.services.github_client import GitHubClient
from app.workers import handlers


async def test_the_http_client_for_requests_has_a_timeout_and_is_closed_afterwards():
    generator = get_http_client()

    client = await anext(generator)

    assert isinstance(client, httpx.AsyncClient)
    assert client.timeout.read == 15 and not client.is_closed
    await generator.aclose()
    assert client.is_closed


async def test_a_request_gets_its_own_database_session_that_keeps_its_data_after_commit(
    monkeypatch,
):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fake-webhook-secret-for-tests-only")
    get_settings.cache_clear()
    get_engine.cache_clear()
    generator = get_session()

    session = await anext(generator)

    assert isinstance(session, AsyncSession)
    assert session.sync_session.expire_on_commit is False
    await generator.aclose()
    await get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


async def test_the_github_session_is_empty_without_a_github_app(monkeypatch):
    monkeypatch.setattr(handlers, "github_login", lambda: None)

    async with handlers.github_session() as github:
        assert github is None


async def test_the_github_session_gives_a_client_that_uses_the_apps_login(monkeypatch):
    login = object()
    monkeypatch.setattr(handlers, "github_login", lambda: login)

    async with handlers.github_session() as github:
        assert isinstance(github, GitHubClient)
        assert github._auth is login
        http = github._http

    assert http.is_closed  # the connection is closed when the job is over
