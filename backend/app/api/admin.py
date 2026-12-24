"""Operator tools: the webhook log, replaying an event, and the dead-letter list.

These endpoints are for the person who runs the service, not for tenants. "Operator" means a
GitHub login listed in ADMIN_GITHUB_LOGINS. Being the owner of an installation never makes
someone an operator, because a webhook payload can describe other people's repositories
(blueprint, open decision 4). Even for operators the payload is only in the detail view, never in
the list.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.tenants import (
    InstallationOut,
    InstallationSettings,
    apply_installation_settings,
    installation_out,
)
from app.core.auth import admin_user, require_same_origin
from app.db.models import Installation, Job, User, WebhookEvent
from app.db.session import get_session
from app.queue.jobs import enqueue, retry_dead
from app.services import tenants
from app.services.webhook_ingest import REVIEW_ACTIONS

router = APIRouter(
    prefix="/api/v1/admin",
    dependencies=[Depends(require_same_origin), Depends(admin_user)],
    tags=["admin"],
)

Limit = Annotated[int, Query(ge=1, le=100)]


class EventOut(BaseModel):
    id: int
    delivery_id: str
    event_type: str
    action: str | None
    installation_id: int | None
    status: str
    error: str | None
    received_at: datetime
    processed_at: datetime | None


class EventDetail(EventOut):
    payload: dict[str, Any]


class EventPage(BaseModel):
    items: list[EventOut]
    next_cursor: int | None


class DeadJob(BaseModel):
    id: int
    type: str
    attempts: int
    last_error: str | None
    created_at: datetime
    payload: dict[str, Any]


def event_out(event: WebhookEvent) -> EventOut:
    return EventOut(
        id=event.id,
        delivery_id=event.delivery_id,
        event_type=event.event_type,
        action=event.action,
        installation_id=event.installation_id,
        status=event.status,
        error=event.error,
        received_at=event.received_at,
        processed_at=event.processed_at,
    )


@router.get("/events")
async def list_events(
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Limit = 20,
    cursor: Annotated[int | None, Query(ge=1)] = None,
    status: Literal["received", "ignored", "processed", "failed"] | None = None,
) -> EventPage:
    query = select(WebhookEvent)
    if status:
        query = query.where(WebhookEvent.status == status)
    if cursor:
        query = query.where(WebhookEvent.id < cursor)
    rows = list(await session.scalars(query.order_by(WebhookEvent.id.desc()).limit(limit + 1)))
    page = rows[:limit]
    return EventPage(
        items=[event_out(e) for e in page],
        next_cursor=page[-1].id if len(rows) > limit else None,
    )


@router.get("/events/{event_id}")
async def get_event(
    event_id: int, session: Annotated[AsyncSession, Depends(get_session)]
) -> EventDetail:
    event = await session.get(WebhookEvent, event_id)
    if event is None:
        raise HTTPException(404, "Event not found")
    return EventDetail(**event_out(event).model_dump(), payload=event.payload)


@router.post("/events/{event_id}/replay", status_code=202)
async def replay_event(
    event_id: int, session: Annotated[AsyncSession, Depends(get_session)]
) -> dict[str, int]:
    """Queue the review job of a stored event again.

    A commit that was already reviewed is not reviewed twice (one review per commit), so this
    mainly helps for events whose job died. To review a finished commit again, re-run the review.
    """
    event = await session.get(WebhookEvent, event_id)
    if event is None:
        raise HTTPException(404, "Event not found")
    if event.event_type != "pull_request" or event.action not in REVIEW_ACTIONS:
        raise HTTPException(409, "Only pull request events that start a review can be replayed")
    job = await enqueue(session, "review", {"event_id": event.id})
    await session.commit()
    return {"job_id": job.id}


@router.get("/dead-letter")
async def list_dead_jobs(
    session: Annotated[AsyncSession, Depends(get_session)], limit: Limit = 50
) -> list[DeadJob]:
    jobs = await session.scalars(
        select(Job).where(Job.status == "dead").order_by(Job.id.desc()).limit(limit)
    )
    return [
        DeadJob(
            id=j.id,
            type=j.type,
            attempts=j.attempts,
            last_error=j.last_error,
            created_at=j.created_at,
            payload=j.payload,
        )
        for j in jobs
    ]


@router.post("/dead-letter/{job_id}/retry", status_code=202)
async def retry_dead_job(
    job_id: int, session: Annotated[AsyncSession, Depends(get_session)]
) -> dict[str, int]:
    if not await retry_dead(session, job_id):
        raise HTTPException(404, "No dead job with that id")
    await session.commit()
    return {"job_id": job_id}


@router.patch("/installations/{installation_id}/settings")
async def change_any_installation_settings(
    installation_id: int,
    body: InstallationSettings,
    _: Annotated[User, Depends(admin_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> InstallationOut:
    """Change the cost limit of any installation. Needed for organisations, where GitHub does
    not tell us who may change settings."""
    installation = await session.get(Installation, installation_id)
    if installation is None:
        raise HTTPException(404, "Installation not found")
    apply_installation_settings(installation, body)
    await session.commit()
    spent = await tenants.spent_this_month(session, installation.github_installation_id)
    return installation_out(installation, "operator", spent)
