"""The job queue: adding jobs, and taking them."""

from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Job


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
