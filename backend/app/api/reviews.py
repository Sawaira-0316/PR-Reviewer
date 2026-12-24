"""Reviews: the list, one review with its findings, the live feed, re-run, and thumbs up/down.

Every query is limited to the installations the logged-in person belongs to. A review of someone
else's installation answers "not found", the same as a review that does not exist.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import SESSION_COOKIE, current_user, require_same_origin, user_for_token
from app.db.models import Feedback, Finding, Review, User
from app.db.session import get_engine, get_session
from app.queue.jobs import enqueue
from app.services.review_stream import review_changes
from app.services.tenants import github_ids_of_visible_installations

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_same_origin)], tags=["reviews"])

Status = Literal["queued", "running", "done", "failed", "skipped"]
MAX_PAGE = 100


class ReviewOut(BaseModel):
    id: int
    repo: str
    pr_number: int
    head_sha: str
    run: int
    status: str
    error: str | None
    summary: str | None
    model: str | None
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal | None
    findings: int
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None


class ReviewPage(BaseModel):
    items: list[ReviewOut]
    next_cursor: int | None


class FindingOut(BaseModel):
    id: int
    file_path: str
    line: int
    severity: str
    category: str
    message: str
    suggestion: str | None
    posted_inline: bool
    votes_up: int
    votes_down: int
    my_vote: int | None


class ReviewDetail(ReviewOut):
    notes: str | None
    findings_list: list[FindingOut]


class FeedbackIn(BaseModel):
    vote: Literal[1, -1]


class FeedbackOut(BaseModel):
    finding_id: int
    vote: int


def visible_reviews(user: User):
    return Review.installation_id.in_(github_ids_of_visible_installations(user.id))


def count_of_findings():
    return (
        select(func.count(Finding.id))
        .where(Finding.review_id == Review.id)
        .correlate(Review)
        .scalar_subquery()
    )


def review_out(review: Review, findings: int) -> ReviewOut:
    return ReviewOut(
        id=review.id,
        repo=review.repo,
        pr_number=review.pr_number,
        head_sha=review.head_sha,
        run=review.run,
        status=review.status,
        error=review.error,
        summary=review.summary,
        model=review.model,
        tokens_in=review.tokens_in,
        tokens_out=review.tokens_out,
        cost_usd=review.cost_usd,
        findings=findings,
        created_at=review.created_at,
        updated_at=review.updated_at,
        finished_at=review.finished_at,
    )


@router.get("/reviews")
async def list_reviews(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    repo: Annotated[str | None, Query(max_length=200)] = None,
    status: Status | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 20,
    cursor: Annotated[int | None, Query(ge=1)] = None,
) -> ReviewPage:
    """Newest first. `cursor` is the `next_cursor` of the previous page."""
    query = select(Review, count_of_findings()).where(visible_reviews(user))
    if repo:
        query = query.where(Review.repo == repo)
    if status:
        query = query.where(Review.status == status)
    if cursor:
        query = query.where(Review.id < cursor)
    rows = (await session.execute(query.order_by(Review.id.desc()).limit(limit + 1))).all()
    page = rows[:limit]
    return ReviewPage(
        items=[review_out(review, count) for review, count in page],
        next_cursor=page[-1][0].id if len(rows) > limit else None,
    )


def get_session_factory() -> Callable[[], AsyncSession]:
    """Short-lived sessions for the live feed. Tests replace this."""
    return lambda: AsyncSession(get_engine(), expire_on_commit=False)


@router.get("/reviews/stream")
async def stream_reviews(
    request: Request,
    factory: Annotated[Callable[[], AsyncSession], Depends(get_session_factory)],
) -> StreamingResponse:
    """Server-Sent Events: one message each time a review of yours changes.

    The person is looked up with a session of its own that is closed at once. A normal
    dependency would keep a database connection open for as long as the page stays connected.
    """
    async with factory() as session:
        user = await user_for_token(session, request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(401, "Not logged in")
    return StreamingResponse(
        review_changes(factory, user.id, is_stopped=request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/reviews/{review_id}")
async def get_review(
    review_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ReviewDetail:
    row = (
        await session.execute(
            select(Review, count_of_findings()).where(Review.id == review_id, visible_reviews(user))
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Review not found")
    review, count = row

    my_vote = (
        select(Feedback.vote)
        .where(Feedback.finding_id == Finding.id, Feedback.user_id == user.id)
        .correlate(Finding)
        .scalar_subquery()
    )

    def votes(direction: int):
        return (
            select(func.count(Feedback.id))
            .where(Feedback.finding_id == Finding.id, Feedback.vote == direction)
            .correlate(Finding)
            .scalar_subquery()
        )

    findings = await session.execute(
        select(Finding, votes(1), votes(-1), my_vote)
        .where(Finding.review_id == review.id)
        .order_by(Finding.id)
    )
    base = review_out(review, count)
    return ReviewDetail(
        **base.model_dump(),
        notes=review.notes,
        findings_list=[
            FindingOut(
                id=f.id,
                file_path=f.file_path,
                line=f.line,
                severity=f.severity,
                category=f.category,
                message=f.message,
                suggestion=f.suggestion,
                posted_inline=f.posted_at is not None,
                votes_up=up,
                votes_down=down,
                my_vote=mine,
            )
            for f, up, down, mine in findings.all()
        ],
    )


@router.post("/reviews/{review_id}/rerun", status_code=202)
async def rerun_review(
    review_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ReviewOut:
    """Review the same commit again. The same row is reused (blueprint, open decision 1).

    The row goes back to "queued" and its `run` number goes up, so the new GitHub review carries
    a new marker. Tokens and cost keep adding up. The old findings are replaced, the old GitHub
    review stays where it is.
    """
    review = await session.scalar(
        select(Review).where(Review.id == review_id, visible_reviews(user))
    )
    if review is None:
        raise HTTPException(404, "Review not found")
    if review.event_id is None:
        raise HTTPException(409, "The webhook event of this review is gone, so it cannot be re-run")

    # One statement checks the state and changes it, so two clicks cannot start two runs.
    reset = await session.scalar(
        update(Review)
        .where(Review.id == review.id, Review.status.in_(["done", "failed", "skipped"]))
        .values(
            status="queued",
            run=Review.run + 1,
            analyzed_at=None,
            github_review_id=None,
            summary=None,
            notes=None,
            error=None,
            started_at=None,
            finished_at=None,
        )
        .returning(Review.id)
    )
    if reset is None:
        raise HTTPException(409, "This review is still being worked on")
    await session.execute(delete(Finding).where(Finding.review_id == review.id))
    await enqueue(session, "review", {"event_id": review.event_id})
    await session.commit()
    await session.refresh(review)
    count = await session.scalar(
        select(func.count(Finding.id)).where(Finding.review_id == review.id)
    )
    return review_out(review, count or 0)


@router.post("/findings/{finding_id}/feedback")
async def give_feedback(
    finding_id: int,
    body: FeedbackIn,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> FeedbackOut:
    """Thumbs up or down. Voting again changes the vote."""
    exists = await session.scalar(
        select(Finding.id)
        .join(Review, Review.id == Finding.review_id)
        .where(Finding.id == finding_id, visible_reviews(user))
    )
    if exists is None:
        raise HTTPException(404, "Finding not found")
    await session.execute(
        insert(Feedback)
        .values(finding_id=finding_id, user_id=user.id, vote=body.vote)
        .on_conflict_do_update(constraint="uq_feedback_finding_user", set_={"vote": body.vote})
    )
    await session.commit()
    return FeedbackOut(finding_id=finding_id, vote=body.vote)
