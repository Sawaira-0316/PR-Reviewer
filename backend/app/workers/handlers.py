"""What a worker does with each type of job.

Phase 2 has a stand-in for the review. The real review is built in Phase 4.
"""

import asyncio
from collections.abc import Awaitable, Callable

import structlog

from app.db.models import Job

log = structlog.get_logger()

Handler = Callable[[Job], Awaitable[None]]


class UnknownJobType(Exception):
    pass


async def review(job: Job) -> None:
    """Stand-in for the review. It only logs, so we can watch the whole queue work.

    Two switches exist for demos and will be removed in Phase 4:
    {"seconds": 20} pretends to work for 20 seconds, and {"fail": true} fails.
    """
    log.info(
        "review_started",
        job_id=job.id,
        attempt=job.attempts,
        event_id=job.payload.get("event_id"),
    )
    await asyncio.sleep(job.payload.get("seconds", 0))
    if job.payload.get("fail"):
        raise RuntimeError("demo failure")
    log.info("review_finished", job_id=job.id)


HANDLERS: dict[str, Handler] = {"review": review}


def get_handler(job_type: str) -> Handler:
    try:
        return HANDLERS[job_type]
    except KeyError:
        raise UnknownJobType(job_type) from None
