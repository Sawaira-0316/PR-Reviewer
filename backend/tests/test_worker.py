"""Tests for the worker and its job handlers."""

import asyncio
import time
from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from conftest import create_database_if_missing, test_database_url
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.testing import capture_logs

from app.core.config import get_settings
from app.db.models import Base, Job
from app.db.session import get_engine
from app.services.github_client import GitHubRateLimited
from app.workers import handlers
from app.workers import main as worker


async def test_worker_runs_until_told_to_stop(monkeypatch):
    async def empty_queue(worker_id):
        return None

    async def nothing_to_rescue():
        return None

    # This test is about starting and stopping, so it does not need a database.
    monkeypatch.setattr(worker, "take_next_job", empty_queue)
    monkeypatch.setattr(worker, "rescue_stuck_jobs", nothing_to_rescue)

    stop = asyncio.Event()
    with capture_logs() as logs:
        task = asyncio.create_task(worker.run(stop))
        await asyncio.sleep(0.01)
        assert not task.done()

        stop.set()
        await asyncio.wait_for(task, timeout=1)

    assert [entry["event"] for entry in logs] == ["worker_started", "worker_stopped"]


# --- the handlers ---------------------------------------------------------------------


def test_the_menu_has_the_review_handler():
    assert handlers.get_handler("review") is handlers.review


def test_an_unknown_job_type_is_refused():
    with pytest.raises(handlers.UnknownJobType, match="pizza"):
        handlers.get_handler("pizza")


async def test_the_stand_in_review_can_pretend_to_work():
    started = time.monotonic()
    await handlers.review(Job(id=1, type="review", payload={"seconds": 0.3}, attempts=1))

    assert time.monotonic() - started >= 0.25


async def test_the_stand_in_review_does_not_wait_for_a_real_job():
    started = time.monotonic()
    await handlers.review(Job(id=1, type="review", payload={"event_id": 5}, attempts=1))

    assert time.monotonic() - started < 0.2


async def test_the_stand_in_review_can_fail():
    with pytest.raises(RuntimeError, match="demo failure"):
        await handlers.review(Job(id=1, type="review", payload={"fail": True}, attempts=1))


# --- the worker, running against a real test database -----------------------------------


@pytest.fixture
def fast(monkeypatch):
    """Shorten the worker's waits so the tests run quickly."""
    monkeypatch.setattr(worker, "POLL_EVERY", 0.05)
    monkeypatch.setattr(worker, "RESCUE_EVERY", 0.2)
    monkeypatch.setattr(worker, "ERROR_PAUSE", 0.1)
    monkeypatch.setattr(worker, "HEARTBEAT_EVERY", timedelta(seconds=0.2))


@pytest.fixture
async def queue_db(monkeypatch, fast):
    """The app's own engine, pointed at the test database, with tables that really commit.

    The worker opens its own connections and commits, so the usual db_session cannot be used.
    """
    url = test_database_url()
    if not (url.database or "").endswith("_test"):
        pytest.fail("Refusing to run tests: the database name must end in _test")
    await create_database_if_missing(url)

    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fake-webhook-secret-for-tests-only")
    get_settings.cache_clear()
    get_engine.cache_clear()
    engine = get_engine()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await engine.dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


async def add_job(engine, **values) -> int:
    values.setdefault("type", "review")
    values.setdefault("payload", {})
    async with AsyncSession(engine, expire_on_commit=False) as session:
        job = Job(**values)
        session.add(job)
        await session.commit()
        return job.id


async def get_job(engine, job_id: int) -> Job:
    async with AsyncSession(engine) as session:
        return await session.get(Job, job_id)


def has_status(engine, job_id: int, status: str):
    async def check() -> bool:
        return (await get_job(engine, job_id)).status == status

    return check


def count_with_status(engine, status: str, wanted: int):
    async def check() -> bool:
        async with AsyncSession(engine) as session:
            found = await session.scalar(select(func.count()).where(Job.status == status))
        return found == wanted

    return check


async def wait_until(check, seconds: float = 8.0) -> bool:
    """Ask every 50 ms whether something has happened, instead of sleeping a fixed time."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if await check():
            return True
        await asyncio.sleep(0.05)
    return False


@asynccontextmanager
async def running_worker(worker_id: str = "worker-1"):
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop, worker_id))
    try:
        yield
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=5)


async def test_a_job_is_run_and_marked_done(queue_db):
    job_id = await add_job(queue_db, payload={"event_id": 5})

    async with running_worker():
        assert await wait_until(has_status(queue_db, job_id, "done"))

    job = await get_job(queue_db, job_id)
    assert job.locked_by is None
    assert job.attempts == 1


async def test_a_failing_job_goes_back_to_the_queue_with_its_error(queue_db):
    job_id = await add_job(queue_db, payload={"fail": True})

    async def failed_once() -> bool:
        job = await get_job(queue_db, job_id)
        return job.status == "queued" and job.last_error is not None

    async with running_worker():
        assert await wait_until(failed_once)

    job = await get_job(queue_db, job_id)
    assert job.attempts == 1
    assert job.last_error == "RuntimeError: demo failure"
    assert job.run_at > datetime.now(UTC) + timedelta(seconds=20)


async def test_a_job_of_an_unknown_type_fails_with_a_clear_error(queue_db):
    job_id = await add_job(queue_db, type="pizza")

    async def failed_once() -> bool:
        return (await get_job(queue_db, job_id)).last_error is not None

    async with running_worker():
        assert await wait_until(failed_once)

    assert (await get_job(queue_db, job_id)).last_error == "UnknownJobType: pizza"


async def test_a_failed_job_does_not_hold_up_other_jobs(queue_db):
    failing = await add_job(queue_db, payload={"fail": True})

    async def failed_once() -> bool:
        return (await get_job(queue_db, failing)).last_error is not None

    async with running_worker():
        assert await wait_until(failed_once)
        for number in range(10):
            await add_job(queue_db, payload={"event_id": number})
        assert await wait_until(count_with_status(queue_db, "done", 10))

    still_waiting = await get_job(queue_db, failing)
    assert still_waiting.status == "queued"
    assert still_waiting.attempts == 1


async def test_a_long_job_keeps_sending_heartbeats(queue_db):
    job_id = await add_job(queue_db, payload={"seconds": 1.5})

    async with running_worker():
        assert await wait_until(has_status(queue_db, job_id, "running"))
        first = (await get_job(queue_db, job_id)).locked_at

        async def heartbeat_arrived() -> bool:
            return (await get_job(queue_db, job_id)).locked_at > first

        assert await wait_until(heartbeat_arrived)
        assert await wait_until(has_status(queue_db, job_id, "done"))


async def test_a_job_left_by_a_dead_worker_is_rescued_and_finished(queue_db):
    job_id = await add_job(
        queue_db,
        status="running",
        locked_by="dead-worker",
        locked_at=datetime.now(UTC) - timedelta(minutes=5),
        attempts=1,
    )

    async with running_worker():
        assert await wait_until(has_status(queue_db, job_id, "done"))

    assert (await get_job(queue_db, job_id)).attempts == 2


async def test_the_worker_survives_a_database_error(queue_db, monkeypatch):
    real_take_next_job = worker.take_next_job
    calls = 0

    async def fails_once(worker_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("the database went away")
        return await real_take_next_job(worker_id)

    monkeypatch.setattr(worker, "take_next_job", fails_once)
    job_id = await add_job(queue_db)

    with capture_logs() as logs:
        async with running_worker():
            assert await wait_until(has_status(queue_db, job_id, "done"))

    assert [entry["event"] for entry in logs].count("worker_error") == 1


async def test_a_worker_told_to_stop_while_idle_stops_at_once(queue_db, monkeypatch):
    monkeypatch.setattr(worker, "POLL_EVERY", 30)  # it would sleep 30 seconds if not woken
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    await asyncio.sleep(0.3)

    started = time.monotonic()
    stop.set()
    await asyncio.wait_for(task, timeout=5)

    assert time.monotonic() - started < 1


async def test_a_worker_told_to_stop_finishes_its_job_first(queue_db):
    job_id = await add_job(queue_db, payload={"seconds": 1})
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    assert await wait_until(has_status(queue_db, job_id, "running"))

    stop.set()
    await asyncio.wait_for(task, timeout=5)

    assert (await get_job(queue_db, job_id)).status == "done"


async def test_two_workers_run_every_job_exactly_once(queue_db):
    for number in range(20):
        await add_job(queue_db, payload={"event_id": number})

    with capture_logs() as logs:
        async with running_worker("worker-1"), running_worker("worker-2"):
            assert await wait_until(count_with_status(queue_db, "done", 20))

    started = Counter(entry["job_id"] for entry in logs if entry["event"] == "review_started")
    assert len(started) == 20
    assert max(started.values()) == 1
    async with AsyncSession(queue_db) as session:
        assert set((await session.scalars(select(Job.attempts))).all()) == {1}


async def test_a_job_taken_away_while_running_is_not_marked_done(queue_db, monkeypatch):
    async def handler_that_loses_the_job(job):
        async with queue_db.begin() as connection:
            await connection.execute(
                update(Job).where(Job.id == job.id).values(locked_by="someone-else")
            )

    monkeypatch.setattr(worker, "get_handler", lambda job_type: handler_that_loses_the_job)
    job_id = await add_job(queue_db)

    with capture_logs() as logs:

        async def loss_was_logged() -> bool:
            return any(entry["event"] == "job_lost_before_finishing" for entry in logs)

        async with running_worker():
            assert await wait_until(loss_was_logged)

    job = await get_job(queue_db, job_id)
    assert job.status == "running"
    assert job.locked_by == "someone-else"


async def test_a_job_that_github_rate_limited_waits_as_long_as_github_said(queue_db, monkeypatch):
    async def handler_that_is_rate_limited(job):
        raise GitHubRateLimited("GitHub asked us to slow down", retry_after=300)

    monkeypatch.setattr(worker, "get_handler", lambda job_type: handler_that_is_rate_limited)
    job_id = await add_job(queue_db)

    async def waiting() -> bool:
        job = await get_job(queue_db, job_id)
        return job.status == "queued" and job.last_error is not None

    with capture_logs() as logs:
        async with running_worker():
            assert await wait_until(waiting)

    job = await get_job(queue_db, job_id)
    wait = (job.run_at - datetime.now(UTC)).total_seconds()
    assert 250 < wait < 350  # about 300 seconds, not our usual 30 to 90
    assert job.last_error.startswith("GitHubRateLimited:")
    assert "job_rate_limited" in [entry["event"] for entry in logs]
