from sqlalchemy import func, select

from app.db.models import Job
from app.queue.jobs import enqueue


async def count_jobs(session):
    return await session.scalar(select(func.count()).select_from(Job))


async def test_enqueue_adds_a_queued_job(db_session):
    job = await enqueue(db_session, "review", {"pr": 7})
    await db_session.refresh(job)

    assert job.id is not None
    assert job.type == "review"
    assert job.payload == {"pr": 7}
    assert job.status == "queued"
    assert job.attempts == 0
    assert await count_jobs(db_session) == 1


async def test_enqueue_does_not_commit(db_session):
    await enqueue(db_session, "review", {"pr": 7})
    await db_session.rollback()

    assert await count_jobs(db_session) == 0
