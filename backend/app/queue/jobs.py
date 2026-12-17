"""The job queue. Phase 1 only adds jobs; taking and running them comes in Phase 2."""

from typing import Any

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
