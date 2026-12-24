"""A live feed of review changes, for the dashboard (Server-Sent Events).

Every few seconds this looks for reviews that changed since the last one it sent. Plain polling
of the database is enough at this size and needs nothing extra to run (no Redis, as agreed). Each
look uses its own short database session, so a page left open does not hold a connection.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Review
from app.services.tenants import github_ids_of_visible_installations

BATCH = 100


def review_event(review: Review) -> str:
    data = {
        "id": review.id,
        "repo": review.repo,
        "pr_number": review.pr_number,
        "head_sha": review.head_sha,
        "status": review.status,
        "run": review.run,
        "updated_at": review.updated_at.isoformat(),
    }
    return f"event: review\ndata: {json.dumps(data)}\n\n"


async def review_changes(
    session_factory: Callable[[], AsyncSession],
    user_id: int,
    *,
    is_stopped: Callable[[], Awaitable[bool]],
    poll_seconds: float = 2.0,
    keepalive_seconds: float = 15.0,
    since: datetime | None = None,
) -> AsyncIterator[str]:
    """Yield one SSE message per changed review the person may see, until `is_stopped()`.

    Only changes after the stream started are sent. A page first loads the list (GET /reviews),
    then listens here. A line starting with ":" is a comment that keeps the connection alive.
    """
    seen = (since or datetime.now(UTC), 0)  # (updated_at, id) of the last review sent
    quiet_since = time.monotonic()
    while not await is_stopped():
        async with session_factory() as session:
            rows = await session.scalars(
                select(Review)
                .where(
                    Review.installation_id.in_(github_ids_of_visible_installations(user_id)),
                    tuple_(Review.updated_at, Review.id) > tuple_(*seen),
                )
                .order_by(Review.updated_at, Review.id)
                .limit(BATCH)
            )
            changed = list(rows)
        for review in changed:
            yield review_event(review)
            seen = (review.updated_at, review.id)
        if changed:
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= keepalive_seconds:
            yield ": keepalive\n\n"
            quiet_since = time.monotonic()
        await asyncio.sleep(poll_seconds)
