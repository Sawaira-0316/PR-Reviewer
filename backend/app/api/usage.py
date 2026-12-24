"""How much the reviews cost and how they went.

Money and tokens are summed from each review's own record. A review whose model has no known
price counts in `unpriced_reviews` and adds nothing to the dollars, so the total is never a
silent underestimate.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviews import visible_reviews
from app.core.auth import current_user, require_same_origin
from app.db.models import Feedback, Finding, Installation, Review, User
from app.db.session import get_session
from app.services import tenants
from app.services.tenants import visible_installation_ids

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_same_origin)], tags=["usage"])

Days = Annotated[int, Query(ge=1, le=365)]


class UsageSummary(BaseModel):
    days: int
    reviews: dict[str, int]
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal
    unpriced_reviews: int
    spent_this_month_usd: Decimal
    thumbs_up: int
    thumbs_down: int


class DailyUsage(BaseModel):
    date: date
    reviews: int
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal


async def scope(
    session: AsyncSession, user: User, installation_id: int | None
) -> tuple[list, list[int]]:
    """The review filter, and the GitHub ids of the installations it covers."""
    conditions = [visible_reviews(user)]
    wanted = select(Installation.id, Installation.github_installation_id).where(
        Installation.id.in_(visible_installation_ids(user.id))
    )
    if installation_id is not None:
        wanted = wanted.where(Installation.id == installation_id)
    github_ids = [row.github_installation_id for row in await session.execute(wanted)]
    if installation_id is not None:
        if not github_ids:
            raise HTTPException(404, "Installation not found")
        conditions.append(Review.installation_id.in_(github_ids))
    return conditions, github_ids


@router.get("/usage/summary")
async def usage_summary(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    days: Days = 30,
    installation_id: Annotated[int | None, Query(ge=1)] = None,
) -> UsageSummary:
    conditions, github_ids = await scope(session, user, installation_id)
    since = datetime.now(UTC) - timedelta(days=days)
    window = [*conditions, Review.updated_at >= since]

    by_status = await session.execute(
        select(Review.status, func.count()).where(*window).group_by(Review.status)
    )
    totals = (
        await session.execute(
            select(
                func.coalesce(func.sum(Review.tokens_in), 0),
                func.coalesce(func.sum(Review.tokens_out), 0),
                func.coalesce(func.sum(Review.cost_usd), 0),
                func.count().filter(Review.cost_usd.is_(None), Review.model.is_not(None)),
            ).where(*window)
        )
    ).one()
    votes = await session.execute(
        select(Feedback.vote, func.count())
        .join(Finding, Finding.id == Feedback.finding_id)
        .join(Review, Review.id == Finding.review_id)
        .where(*window)
        .group_by(Feedback.vote)
    )
    vote_counts = dict(votes.all())
    month = Decimal(0)
    for github_id in github_ids:
        month += await tenants.spent_this_month(session, github_id)
    return UsageSummary(
        days=days,
        reviews=dict(by_status.all()),
        tokens_in=int(totals[0]),
        tokens_out=int(totals[1]),
        cost_usd=Decimal(totals[2]),
        unpriced_reviews=int(totals[3]),
        spent_this_month_usd=month,
        thumbs_up=vote_counts.get(1, 0),
        thumbs_down=vote_counts.get(-1, 0),
    )


@router.get("/usage/daily")
async def usage_daily(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    days: Days = 30,
    installation_id: Annotated[int | None, Query(ge=1)] = None,
) -> list[DailyUsage]:
    """One row per day (UTC) of the last `days` days, with zeros for quiet days.

    A review counts on the day it last changed.
    """
    conditions, _ = await scope(session, user, installation_id)
    today = datetime.now(UTC).date()
    first = today - timedelta(days=days - 1)
    day = func.date(func.timezone("UTC", Review.updated_at))
    rows = await session.execute(
        select(
            day,
            func.count(),
            func.coalesce(func.sum(Review.tokens_in), 0),
            func.coalesce(func.sum(Review.tokens_out), 0),
            func.coalesce(func.sum(Review.cost_usd), 0),
        )
        .where(*conditions, day >= first)
        .group_by(day)
    )
    found = {r[0]: r for r in rows.all()}
    result = []
    for offset in range(days):
        current = first + timedelta(days=offset)
        row = found.get(current)
        result.append(
            DailyUsage(
                date=current,
                reviews=row[1] if row else 0,
                tokens_in=int(row[2]) if row else 0,
                tokens_out=int(row[3]) if row else 0,
                cost_usd=Decimal(row[4]) if row else Decimal(0),
            )
        )
    return result
