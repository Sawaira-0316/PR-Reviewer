"""Tests for POST /webhooks/github, from the HTTP request down to the database."""

import hashlib
import hmac

import httpx
import pytest
from sqlalchemy import func, select

from app.api import webhooks
from app.core.config import get_settings
from app.db.models import Job, WebhookEvent
from app.db.session import get_session
from app.main import app
from app.services import webhook_ingest

SECRET = "fake-webhook-secret-for-tests-only"
OPENED = b'{"action": "opened"}'
CLOSED = b'{"action": "closed"}'


def sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@pytest.fixture
async def client(db_session, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://unused:unused@localhost/unused")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)
    get_settings.cache_clear()
    app.dependency_overrides[get_session] = lambda: db_session
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()
    get_settings.cache_clear()


async def send(
    client, body=OPENED, *, signature=None, delivery_id="delivery-1", event="pull_request"
):
    headers = {
        "X-Hub-Signature-256": sign(body) if signature is None else signature,
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery_id,
    }
    headers = {name: value for name, value in headers.items() if value}
    return await client.post("/webhooks/github", content=body, headers=headers)


async def saved(session) -> tuple[int, int]:
    """How many (events, jobs) are in the database."""
    events = await session.scalar(select(func.count()).select_from(WebhookEvent))
    jobs = await session.scalar(select(func.count()).select_from(Job))
    return events, jobs


@pytest.mark.parametrize(
    "signature",
    ["", sign(OPENED, "the-hackers-own-secret"), sign(CLOSED)],
    ids=["no signature", "wrong secret", "signature of another message"],
)
async def test_fake_message_is_rejected(client, db_session, signature):
    response = await send(client, signature=signature)
    assert response.status_code == 401
    assert await saved(db_session) == (0, 0)


@pytest.mark.parametrize("missing", ["delivery_id", "event"])
async def test_missing_github_header_is_rejected(client, db_session, missing):
    response = await send(client, **{missing: ""})
    assert response.status_code == 400
    assert await saved(db_session) == (0, 0)


@pytest.mark.parametrize("body", [b"{broken", b"[1, 2]", b""], ids=["broken", "a list", "empty"])
async def test_bad_body_is_rejected(client, db_session, body):
    response = await send(client, body)
    assert response.status_code == 400
    assert await saved(db_session) == (0, 0)


async def test_too_large_body_is_rejected(client, db_session, monkeypatch):
    monkeypatch.setattr(webhooks, "MAX_BODY_BYTES", 10)
    response = await send(client)
    assert response.status_code == 413
    assert await saved(db_session) == (0, 0)


@pytest.mark.parametrize("action", ["opened", "reopened", "synchronize"])
async def test_pull_request_that_needs_review_is_queued(client, db_session, action):
    response = await send(client, f'{{"action": "{action}"}}'.encode())
    assert response.status_code == 200
    assert response.json() == {"status": "queued"}
    assert await saved(db_session) == (1, 1)


@pytest.mark.parametrize(
    ("event", "body"),
    [("pull_request", CLOSED), ("issues", OPENED)],
    ids=["closed pull request", "not a pull request"],
)
async def test_other_events_are_saved_without_a_job(client, db_session, event, body):
    response = await send(client, body, event=event)
    assert response.json() == {"status": "ignored"}
    assert await saved(db_session) == (1, 0)


async def test_same_delivery_twice_is_saved_once(client, db_session):
    assert (await send(client)).json() == {"status": "queued"}
    assert (await send(client)).json() == {"status": "duplicate"}
    assert await saved(db_session) == (1, 1)


async def test_replay_with_a_new_delivery_id_is_a_duplicate(client, db_session):
    """GitHub signs the body, not the delivery id, so a copied message can carry a new id."""
    assert (await send(client, delivery_id="real-delivery")).json() == {"status": "queued"}

    replay = await send(client, delivery_id="attackers-new-id")

    assert replay.json() == {"status": "duplicate"}
    assert await saved(db_session) == (1, 1)


async def test_same_delivery_id_with_another_body_is_a_duplicate(client, db_session):
    assert (await send(client, OPENED, delivery_id="same-id")).json() == {"status": "queued"}

    again = await send(client, b'{"action": "synchronize"}', delivery_id="same-id")

    assert again.json() == {"status": "duplicate"}
    assert await saved(db_session) == (1, 1)


async def test_body_hash_is_the_sha256_of_the_raw_body(client, db_session):
    await send(client)

    stored = await db_session.scalar(select(WebhookEvent.body_hash))
    assert stored == hashlib.sha256(OPENED).hexdigest()


async def test_nul_character_does_not_break_saving(client, db_session):
    response = await send(client, b'{"action": "opened", "title": "a\\u0000b"}')
    assert response.json() == {"status": "queued"}
    assert await db_session.scalar(select(WebhookEvent.payload["title"].astext)) == "ab"


async def test_crash_before_the_job_saves_nothing(client, db_session, monkeypatch):
    async def crash(*args):
        raise RuntimeError("crash")

    monkeypatch.setattr(webhook_ingest, "enqueue", crash)
    response = await send(client)
    assert response.status_code == 500
    assert await saved(db_session) == (0, 0)
