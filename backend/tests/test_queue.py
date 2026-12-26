"""Tests for the job queue: taking, finishing, retrying and rescuing jobs."""

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from conftest import create_database_if_missing, test_database_url
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.models import Base, Job
from app.queue.jobs import (
    claim_next,
    complete,
    enqueue,
    fail,
    heartbeat,
    release_stuck_jobs,
    retry_delay,
)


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


def as_worker(job: Job, worker_id: str) -> Job:
    """The same job as seen by a worker that is too slow: it lost the job to someone else."""
    return Job(
        id=job.id,
        status=job.status,
        locked_by=worker_id,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
    )


async def make_due(session: AsyncSession, job: Job) -> None:
    await session.execute(update(Job).where(Job.id == job.id).values(run_at=func.now()))
    await session.commit()


async def test_complete_marks_the_job_done(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)

    assert await complete(db_session, job) is True
    await db_session.commit()
    await db_session.refresh(job)

    assert job.status == "done"
    assert job.locked_by is None
    assert job.locked_at is None


async def test_complete_only_works_once(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)

    assert await complete(db_session, job) is True
    assert await complete(db_session, job) is False


async def test_a_worker_that_lost_the_job_cannot_complete_it(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session, "worker-1")

    assert await complete(db_session, as_worker(job, "worker-2")) is False
    await db_session.refresh(job)

    assert job.status == "running"
    assert job.locked_by == "worker-1"


async def test_a_failed_job_comes_back_later_not_right_away(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)

    assert await fail(db_session, job, "GitHub was down") is True
    await db_session.commit()
    await db_session.refresh(job)

    assert job.status == "queued"
    assert job.attempts == 1
    assert job.last_error == "GitHub was down"
    assert job.locked_by is None
    assert timedelta(seconds=20) < job.run_at - datetime.now(UTC) < timedelta(seconds=100)
    assert await claim(db_session, "worker-2") is None


async def test_a_worker_that_lost_the_job_cannot_fail_it(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session, "worker-1")

    assert await fail(db_session, as_worker(job, "worker-2"), "too late") is False
    await db_session.refresh(job)

    assert job.status == "running"
    assert job.last_error is None


async def test_a_job_that_is_already_done_cannot_fail(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)
    await complete(db_session, job)

    assert await fail(db_session, job, "too late") is False


async def test_a_job_that_always_fails_is_dead_after_its_last_attempt(db_session):
    await enqueue(db_session, "review", {})

    for attempt in range(1, 6):
        job = await claim(db_session)
        assert job is not None
        assert job.attempts == attempt

        await fail(db_session, job, f"error {attempt}")
        await db_session.commit()
        await db_session.refresh(job)

        if attempt < 5:
            assert job.status == "queued"
            await make_due(db_session, job)

    assert job.status == "dead"
    assert job.last_error == "error 5"
    await make_due(db_session, job)
    assert await claim(db_session) is None


async def test_a_very_long_error_is_cut_short(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)

    await fail(db_session, job, "x" * 5000)
    await db_session.refresh(job)

    assert len(job.last_error) == 2000


@pytest.mark.parametrize(
    ("attempts", "shortest", "longest"),
    [(1, 30, 90), (2, 60, 180), (3, 120, 360), (4, 240, 720), (50, 1800, 5400)],
    ids=["1st", "2nd", "3rd", "4th", "50th is capped"],
)
def test_retry_delay_grows_and_is_capped(attempts, shortest, longest):
    delays = [retry_delay(attempts).total_seconds() for _ in range(300)]

    assert shortest <= min(delays)
    assert max(delays) <= longest


def test_retry_delay_is_random():
    assert len({retry_delay(3) for _ in range(50)}) > 1


async def go_quiet(session: AsyncSession, job: Job, minutes: int = 5) -> None:
    """Make a running job look as if its worker has said nothing for a while."""
    await session.execute(
        update(Job)
        .where(Job.id == job.id)
        .values(locked_at=func.now() - timedelta(minutes=minutes))
    )
    await session.commit()


async def test_a_job_that_is_still_working_is_left_alone(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)

    assert await release_stuck_jobs(db_session) == 0
    await db_session.refresh(job)

    assert job.status == "running"
    assert job.locked_by == "worker-1"


async def test_a_quiet_job_goes_back_to_the_queue(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)
    await go_quiet(db_session, job)

    assert await release_stuck_jobs(db_session) == 1
    await db_session.commit()
    await db_session.refresh(job)

    assert job.status == "queued"
    assert job.locked_by is None
    assert job.locked_at is None
    assert job.last_error == "Worker stopped responding"
    assert job.attempts == 1


async def test_a_released_job_can_be_taken_again_right_away(db_session):
    await enqueue(db_session, "review", {})
    first = await claim(db_session, "worker-1")
    await go_quiet(db_session, first)
    await release_stuck_jobs(db_session)
    await db_session.commit()

    second = await claim(db_session, "worker-2")

    assert second is not None
    assert second.id == first.id
    assert second.attempts == 2
    assert second.locked_by == "worker-2"


async def test_a_quiet_job_with_no_attempts_left_is_dead(db_session):
    db_session.add(
        Job(
            type="review",
            payload={},
            status="running",
            locked_by="worker-1",
            locked_at=hours_from_now(-1),
            attempts=5,
            max_attempts=5,
        )
    )
    await db_session.commit()

    assert await release_stuck_jobs(db_session) == 1
    await db_session.commit()

    assert await db_session.scalar(select(Job.status)) == "dead"
    assert await claim(db_session) is None


@pytest.mark.parametrize("status", ["queued", "done", "failed", "dead"])
async def test_only_running_jobs_are_ever_released(db_session, status):
    db_session.add(Job(type="review", payload={}, status=status, locked_at=hours_from_now(-9)))
    await db_session.commit()

    assert await release_stuck_jobs(db_session) == 0
    assert await db_session.scalar(select(Job.status)) == status


async def test_the_time_limit_can_be_changed(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)
    await go_quiet(db_session, job, minutes=5)

    assert await release_stuck_jobs(db_session, timedelta(minutes=10)) == 0
    assert await release_stuck_jobs(db_session, timedelta(minutes=1)) == 1


async def test_a_heartbeat_keeps_a_job_alive(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)
    await go_quiet(db_session, job)
    await db_session.refresh(job)
    before = job.locked_at

    assert await heartbeat(db_session, job) is True
    await db_session.commit()
    await db_session.refresh(job)

    assert job.locked_at > before + timedelta(minutes=4)
    assert await release_stuck_jobs(db_session) == 0
    assert job.status == "running"


async def test_a_worker_that_lost_the_job_cannot_send_a_heartbeat(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session, "worker-1")

    assert await heartbeat(db_session, as_worker(job, "worker-2")) is False


async def test_a_finished_job_gets_no_heartbeat(db_session):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)
    await complete(db_session, job)

    assert await heartbeat(db_session, job) is False


async def test_a_slow_worker_cannot_finish_a_job_that_was_given_to_someone_else(db_session):
    await enqueue(db_session, "review", {})
    slow = await claim(db_session, "slow-worker")
    slow_copy = as_worker(slow, "slow-worker")
    await go_quiet(db_session, slow)
    await release_stuck_jobs(db_session)
    await db_session.commit()
    new_owner = await claim(db_session, "new-worker")

    assert await complete(db_session, slow_copy) is False
    assert await fail(db_session, slow_copy, "too late") is False
    assert await complete(db_session, new_owner) is True


async def test_a_slow_worker_finishing_after_its_job_was_taken_back_gets_nothing(db_session):
    """Its work is wasted and the job will run again. Phase 4 must cope with the repeat."""
    await enqueue(db_session, "review", {})
    slow = await claim(db_session, "slow-worker")
    slow_copy = as_worker(slow, "slow-worker")
    await go_quiet(db_session, slow)
    await release_stuck_jobs(db_session)
    await db_session.commit()

    assert await complete(db_session, slow_copy) is False
    await db_session.refresh(slow)
    assert slow.status == "queued"


async def test_heartbeat_and_release_at_the_same_moment_never_both_win(committing_engine):
    outcomes = set()
    for _ in range(15):
        async with AsyncSession(committing_engine, expire_on_commit=False) as session:
            await session.execute(delete(Job))
            job = Job(
                type="review",
                payload={},
                status="running",
                locked_by="worker-1",
                locked_at=hours_from_now(-1),
            )
            session.add(job)
            await session.commit()

        async def beat(job=job):
            async with AsyncSession(committing_engine) as session:
                alive = await heartbeat(session, job)
                await session.commit()
                return alive

        async def reap():
            async with AsyncSession(committing_engine) as session:
                released = await release_stuck_jobs(session)
                await session.commit()
                return released

        alive, released = await asyncio.gather(beat(), reap())

        async with AsyncSession(committing_engine) as session:
            status = await session.scalar(select(Job.status).where(Job.id == job.id))
        outcomes.add((alive, released, status))

    # Either the heartbeat got there first and the job stays running, or the job was taken
    # back and the heartbeat is told so. Never both, and never neither.
    assert outcomes <= {(True, 0, "running"), (False, 1, "queued")}


@pytest.mark.parametrize(
    ("asked", "shortest", "longest"),
    [
        (timedelta(seconds=120), 100, 140),
        (timedelta(seconds=0), 0.5, 5),  # never "right now"
        (timedelta(hours=10), 3500, 3700),  # never more than an hour
    ],
    ids=["as asked", "at least a second", "at most an hour"],
)
async def test_a_failed_job_waits_as_long_as_it_was_told_to(db_session, asked, shortest, longest):
    await enqueue(db_session, "review", {})
    job = await claim(db_session)

    assert await fail(db_session, job, "GitHub said slow down", retry_after=asked) is True
    await db_session.commit()
    await db_session.refresh(job)

    # Measured with the database's own clock: both times come from the same transaction, so the
    # answer is exact and does not depend on how busy the computer was between the two lines.
    wait = (
        await db_session.scalar(select(Job.run_at - func.now()).where(Job.id == job.id))
    ).total_seconds()
    assert job.status == "queued"
    assert shortest <= wait <= longest


async def test_a_job_on_its_last_attempt_is_dead_even_if_told_to_wait(db_session):
    db_session.add(
        Job(type="review", payload={}, status="running", locked_by="worker-1", attempts=5)
    )
    await db_session.commit()
    job = await db_session.scalar(select(Job))

    assert await fail(db_session, job, "slow down", retry_after=timedelta(seconds=30)) is True
    await db_session.commit()
    await db_session.refresh(job)

    assert job.status == "dead"
