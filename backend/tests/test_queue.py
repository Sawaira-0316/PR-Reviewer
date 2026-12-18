"""Tests for taking jobs from the queue."""

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from conftest import create_database_if_missing, test_database_url
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.models import Base, Job
from app.queue.jobs import claim_next, enqueue


def hours_from_now(hours: float) -> datetime:
    return datetime.now(UTC) + timedelta(hours=hours)


async def claim(session: AsyncSession, worker_id: str = "worker-1") -> Job | None:
    job = await claim_next(session, worker_id)
    await session.commit()
    return job


async def test_empty_queue_gives_nothing(db_session):
    assert await claim(db_session) is None


async def test_claim_marks_the_job_as_taken(db_session):
    await enqueue(db_session, "review", {"pr": 7})

    job = await claim(db_session, "worker-1")

    assert job is not None
    assert job.payload == {"pr": 7}
    assert job.status == "running"
    assert job.locked_by == "worker-1"
    assert job.locked_at is not None
    assert job.attempts == 1


async def test_a_job_is_not_taken_twice(db_session):
    await enqueue(db_session, "review", {})

    assert await claim(db_session, "worker-1") is not None
    assert await claim(db_session, "worker-2") is None


async def test_a_job_that_is_not_due_yet_is_left_alone(db_session):
    db_session.add(Job(type="later", payload={}, run_at=hours_from_now(1)))
    await db_session.commit()

    assert await claim(db_session) is None


@pytest.mark.parametrize("status", ["running", "done", "failed", "dead"])
async def test_only_queued_jobs_are_taken(db_session, status):
    db_session.add(Job(type="review", payload={}, status=status))
    await db_session.commit()

    assert await claim(db_session) is None


async def test_the_oldest_due_job_goes_first(db_session):
    db_session.add(Job(type="newer", payload={}, run_at=hours_from_now(-1)))
    db_session.add(Job(type="older", payload={}, run_at=hours_from_now(-9)))
    await db_session.commit()

    assert (await claim(db_session)).type == "older"
    assert (await claim(db_session)).type == "newer"


@pytest.fixture
async def committing_engine():
    """An engine whose connections really commit, for tests that need several workers at once.

    The usual db_session shares one connection and rolls everything back, so it cannot show
    two workers competing. Here the tables are created for real and dropped afterwards.
    """
    url = test_database_url()
    if not (url.database or "").endswith("_test"):
        pytest.fail("Refusing to run tests: the database name must end in _test")
    await create_database_if_missing(url)

    engine = create_async_engine(url, pool_size=30, max_overflow=0, hide_parameters=True)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await engine.dispose()


async def test_many_workers_never_take_the_same_job(committing_engine):
    async with AsyncSession(committing_engine) as session:
        for number in range(10):
            await enqueue(session, "review", {"number": number})
        await session.commit()

    async def worker(name: str) -> Job | None:
        async with AsyncSession(committing_engine, expire_on_commit=False) as session:
            return await claim(session, name)

    results = await asyncio.gather(*(worker(f"worker-{n}") for n in range(20)))

    taken = [job.id for job in results if job is not None]
    assert len(taken) == 10
    assert max(Counter(taken).values()) == 1
    assert results.count(None) == 10

    async with AsyncSession(committing_engine) as session:
        attempts = (await session.scalars(select(Job.attempts))).all()
        assert attempts == [1] * 10
        assert await session.scalar(select(func.count()).where(Job.status == "running")) == 10


async def test_a_worker_does_not_wait_for_another_workers_unfinished_claim(committing_engine):
    """Worker 2 must skip the job worker 1 is holding and take the next one straight away."""
    async with AsyncSession(committing_engine) as session:
        await enqueue(session, "review", {"number": 1})
        await enqueue(session, "review", {"number": 2})
        await session.commit()

    first = AsyncSession(committing_engine, expire_on_commit=False)
    second = AsyncSession(committing_engine, expire_on_commit=False)
    try:
        job_one = await claim_next(first, "worker-1")  # not committed: its row stays locked
        job_two = await asyncio.wait_for(claim_next(second, "worker-2"), timeout=3)

        assert job_one is not None
        assert job_two is not None
        assert job_one.id != job_two.id
    finally:
        await first.rollback()
        await second.rollback()
        await first.close()
        await second.close()
