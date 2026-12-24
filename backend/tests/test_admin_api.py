"""Tests for the operator endpoints, and who may use them."""

import pytest
from factories import (
    make_event,
    make_installation,
    make_user,
)
from sqlalchemy import func, select, update

from app.db.models import Job, WebhookEvent


@pytest.fixture
async def people(db_session):
    return {
        "operator": await make_user(db_session, "operator", is_admin=True),
        "owner": await make_user(db_session, "owner"),
    }


ENDPOINTS = [
    ("get", "/api/v1/admin/events"),
    ("get", "/api/v1/admin/events/1"),
    ("post", "/api/v1/admin/events/1/replay"),
    ("get", "/api/v1/admin/dead-letter"),
    ("post", "/api/v1/admin/dead-letter/1/retry"),
    ("patch", "/api/v1/admin/installations/1/settings"),
]


@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
async def test_the_admin_endpoints_need_a_login(api, method, path):
    assert (await getattr(api, method)(path)).status_code == 401


@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
async def test_an_installation_owner_is_not_an_operator(api, login, people, method, path):
    await login(people["owner"])

    assert (await getattr(api, method)(path)).status_code == 403


async def test_the_event_list_never_contains_payloads(api, db_session, login, people):
    secret = {"action": "opened", "repository": {"full_name": "carol/secret-project"}}
    event = await make_event(db_session, payload=secret)
    await login(people["operator"])

    body = (await api.get("/api/v1/admin/events")).json()

    assert [e["id"] for e in body["items"]] == [event.id]
    assert "payload" not in body["items"][0]
    assert "secret-project" not in str(body)


async def test_one_event_shows_its_payload_to_the_operator(api, db_session, login, people):
    payload = {"action": "opened", "number": 7}
    event = await make_event(db_session, payload=payload)
    await login(people["operator"])

    body = (await api.get(f"/api/v1/admin/events/{event.id}")).json()

    assert body["payload"] == payload and body["delivery_id"] == event.delivery_id
    assert (await api.get("/api/v1/admin/events/999999")).status_code == 404


async def test_events_are_paged_and_can_be_filtered(api, db_session, login, people):
    events = [await make_event(db_session) for _ in range(3)]
    await db_session.execute(
        update(WebhookEvent).where(WebhookEvent.id == events[0].id).values(status="failed")
    )
    await login(people["operator"])

    page_1 = (await api.get("/api/v1/admin/events", params={"limit": 2})).json()
    page_2 = (
        await api.get("/api/v1/admin/events", params={"limit": 2, "cursor": page_1["next_cursor"]})
    ).json()
    failed = (await api.get("/api/v1/admin/events", params={"status": "failed"})).json()

    assert [e["id"] for e in page_1["items"] + page_2["items"]] == [e.id for e in reversed(events)]
    assert page_2["next_cursor"] is None
    assert [e["id"] for e in failed["items"]] == [events[0].id]


async def test_replaying_a_pull_request_event_queues_a_review_job(api, db_session, login, people):
    event = await make_event(db_session)
    await login(people["operator"])

    response = await api.post(f"/api/v1/admin/events/{event.id}/replay")

    assert response.status_code == 202
    job = await db_session.scalar(select(Job))
    assert (job.id, job.type, job.payload) == (
        response.json()["job_id"],
        "review",
        {"event_id": event.id},
    )


@pytest.mark.parametrize(
    ("event_type", "action"),
    [("push", None), ("pull_request", "closed"), ("installation", "created")],
)
async def test_an_event_that_never_starts_a_review_cannot_be_replayed(
    api, db_session, login, people, event_type, action
):
    event = await make_event(db_session, event_type=event_type, action=action)
    await login(people["operator"])

    assert (await api.post(f"/api/v1/admin/events/{event.id}/replay")).status_code == 409
    assert await db_session.scalar(select(func.count()).select_from(Job)) == 0
    assert (await api.post("/api/v1/admin/events/999999/replay")).status_code == 404


async def add_job(db_session, status, **values) -> Job:
    job = Job(type="review", payload={"event_id": 1}, status=status, **values)
    db_session.add(job)
    await db_session.flush()
    return job


async def test_the_dead_letter_list_shows_only_dead_jobs(api, db_session, login, people):
    await add_job(db_session, "done")
    await add_job(db_session, "queued")
    dead = await add_job(db_session, "dead", attempts=5, last_error="GitHubError: boom")
    await login(people["operator"])

    body = (await api.get("/api/v1/admin/dead-letter")).json()

    assert [j["id"] for j in body] == [dead.id]
    assert (body[0]["attempts"], body[0]["last_error"]) == (5, "GitHubError: boom")


async def test_a_dead_job_can_be_given_a_fresh_start(api, db_session, login, people):
    dead = await add_job(db_session, "dead", attempts=5, last_error="boom")
    await login(people["operator"])

    response = await api.post(f"/api/v1/admin/dead-letter/{dead.id}/retry")

    assert response.status_code == 202
    await db_session.refresh(dead)
    assert (dead.status, dead.attempts, dead.locked_by) == ("queued", 0, None)
    assert dead.last_error == "boom"  # the history stays until the next run replaces it


@pytest.mark.parametrize("status", ["queued", "running", "done", "failed"])
async def test_only_a_dead_job_can_be_retried(api, db_session, login, people, status):
    job = await add_job(db_session, status, attempts=2)
    await login(people["operator"])

    response = await api.post(f"/api/v1/admin/dead-letter/{job.id}/retry")

    assert response.status_code == 404
    await db_session.refresh(job)
    assert (job.status, job.attempts) == (status, 2)


async def test_the_operator_can_set_the_cap_of_any_installation(api, db_session, login, people):
    installation = await make_installation(db_session, "acme", [], account_type="Organization")
    await login(people["operator"])

    response = await api.patch(
        f"/api/v1/admin/installations/{installation.id}/settings",
        json={"monthly_cost_cap_usd": "20"},
    )

    assert response.status_code == 200 and response.json()["role"] == "operator"
    await db_session.refresh(installation)
    assert str(installation.monthly_cost_cap_usd) == "20.00"
    missing = await api.patch(
        "/api/v1/admin/installations/999999/settings", json={"monthly_cost_cap_usd": "1"}
    )
    assert missing.status_code == 404


async def test_admin_changes_also_need_the_dashboard_origin(api, db_session, login, people):
    event = await make_event(db_session)
    await login(people["operator"])

    response = await api.post(
        f"/api/v1/admin/events/{event.id}/replay", headers={"Origin": "https://evil.example"}
    )

    assert response.status_code == 403
