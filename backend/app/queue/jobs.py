"""The job queue: adding jobs, taking them, finishing them, and rescuing stuck ones."""

import random
from datetime import timedelta
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Job

MAX_ERROR_LENGTH = 2000
MAX_RETRY_SECONDS = 3600

# A working worker says "I am alive" this often. A job is stuck when it has been quiet for
# STUCK_AFTER, which is several heartbeats, so one late heartbeat does not count as dead.
HEARTBEAT_EVERY = timedelta(seconds=30)
STUCK_AFTER = timedelta(minutes=2)


async def enqueue(session: AsyncSession, job_type: str, payload: dict[str, Any]) -> Job:
    """Add a job to the queue, inside the caller's transaction.

    This does not commit. The caller commits, so a webhook event and its job
    are saved together or not at all.
    """
    job = Job(type=job_type, payload=payload)
    session.add(job)
    await session.flush()
    return job


async def claim_next(session: AsyncSession, worker_id: str) -> Job | None:
    """Take the next job that is due, or return None if there is none.

    The job is marked running in the same statement that finds it, and rows another worker
    has already locked are skipped, so two workers can never take the same job.
    This does not commit. The caller must commit straight away, so the claim becomes visible
    and the lock is released.
    """
    next_job_id = (
        select(Job.id)
        .where(Job.status == "queued", Job.run_at <= func.now())
        .order_by(Job.run_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    result = await session.execute(
        update(Job)
        .where(Job.id == next_job_id)
        .values(
            status="running",
            locked_at=func.now(),
            locked_by=worker_id,
            attempts=Job.attempts + 1,
        )
        .returning(Job)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def retry_delay(attempts: int) -> timedelta:
    """How long to wait before trying again: about 1 minute, then 2, 4, 8, up to an hour.

    The random factor spreads out jobs that failed together, for example when GitHub was
    down, so they do not all come back in the same second.
    """
    seconds = min(60 * 2 ** (attempts - 1), MAX_RETRY_SECONDS)
    return timedelta(seconds=seconds * random.uniform(0.5, 1.5))  # noqa: S311 (not security)


def held_by_its_worker(job: Job):
    """Only the worker that took a job may finish it, and only while it is still running."""
    return (Job.id == job.id, Job.status == "running", Job.locked_by == job.locked_by)


async def complete(session: AsyncSession, job: Job) -> bool:
    """Mark a job done. Returns False if the job is no longer this worker's to finish.

    This does not commit.
    """
    result = await session.execute(
        update(Job)
        .where(*held_by_its_worker(job))
        .values(status="done", locked_at=None, locked_by=None)
    )
    return result.rowcount == 1


async def fail(
    session: AsyncSession, job: Job, error: str, *, retry_after: timedelta | None = None
) -> bool:
    """Record a failed attempt: try again later, or give up as dead after the last attempt.

    The wait before the next try grows with each attempt, unless the caller knows better, for
    example when GitHub says how long to wait (`retry_after`, kept between 1 second and an hour).
    Returns False if the job is no longer this worker's to finish. This does not commit.
    """
    gave_up = job.attempts >= job.max_attempts
    values: dict[str, Any] = {
        "status": "dead" if gave_up else "queued",
        "last_error": error[:MAX_ERROR_LENGTH],
        "locked_at": None,
        "locked_by": None,
    }
    if not gave_up:
        if retry_after is None:
            wait = retry_delay(job.attempts)
        else:
            wait = min(max(retry_after, timedelta(seconds=1)), timedelta(seconds=MAX_RETRY_SECONDS))
        values["run_at"] = func.now() + wait

    result = await session.execute(update(Job).where(*held_by_its_worker(job)).values(**values))
    return result.rowcount == 1


async def heartbeat(session: AsyncSession, job: Job) -> bool:
    """Say "I am still working on this job". Returns False if the job is no longer this worker's.

    This does not commit.
    """
    result = await session.execute(
        update(Job).where(*held_by_its_worker(job)).values(locked_at=func.now())
    )
    return result.rowcount == 1


async def release_stuck_jobs(session: AsyncSession, stuck_after: timedelta = STUCK_AFTER) -> int:
    """Take back running jobs whose worker has gone quiet. Returns how many were taken back.

    A job goes back to the queue, or becomes dead if it has used all its attempts. A job that
    keeps killing its workers therefore stops after max_attempts instead of looping forever.
    The job's run_at is already in the past, so it can be taken again straight away.
    This does not commit.
    """
    result = await session.execute(
        update(Job)
        .where(Job.status == "running", Job.locked_at < func.now() - stuck_after)
        .values(
            status=case((Job.attempts >= Job.max_attempts, "dead"), else_="queued"),
            last_error="Worker stopped responding",
            locked_at=None,
            locked_by=None,
        )
    )
    return result.rowcount


async def retry_dead(session: AsyncSession, job_id: int) -> bool:
    """Put a dead job back in the queue with a fresh set of attempts (the operator's decision).

    Only a job that really is dead is touched, so a click on a job that is running or done does
    nothing. Returns False in that case. This does not commit.
    """
    result = await session.execute(
        update(Job)
        .where(Job.id == job_id, Job.status == "dead")
        .values(status="queued", attempts=0, run_at=func.now(), locked_at=None, locked_by=None)
    )
    return result.rowcount == 1
