"""Save a verified GitHub webhook and, if it needs work, its job."""

from enum import StrEnum
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WebhookEvent
from app.queue.jobs import enqueue

REVIEW_ACTIONS = {"opened", "reopened", "synchronize"}


class IngestResult(StrEnum):
    QUEUED = "queued"
    IGNORED = "ignored"
    DUPLICATE = "duplicate"


def without_nul(value: Any) -> Any:
    """Remove NUL characters, which Postgres cannot store in JSONB."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [without_nul(item) for item in value]
    if isinstance(value, dict):
        return {without_nul(key): without_nul(item) for key, item in value.items()}
    return value


async def ingest(
    session: AsyncSession,
    delivery_id: str,
    body_hash: str,
    event_type: str,
    payload: dict[str, Any],
) -> IngestResult:
    """Store the event and its job in one transaction.

    The caller must have verified the signature already. A message counts as a duplicate
    if its delivery id or its body hash was already stored.
    """
    payload = without_nul(payload)

    action = payload.get("action")
    if not isinstance(action, str):
        action = None
    installation = payload.get("installation")
    installation_id = installation.get("id") if isinstance(installation, dict) else None
    if not isinstance(installation_id, int):
        installation_id = None

    needs_review = event_type == "pull_request" and action in REVIEW_ACTIONS

    try:
        # One atomic statement, not "check, then insert": two copies arriving together
        # would both pass a check. With no conflict target, a clash on either unique
        # column (delivery_id or body_hash) means "seen before".
        event_id = await session.scalar(
            insert(WebhookEvent)
            .values(
                delivery_id=delivery_id,
                body_hash=body_hash,
                event_type=event_type,
                action=action,
                installation_id=installation_id,
                payload=payload,
                status="received" if needs_review else "ignored",
            )
            .on_conflict_do_nothing()
            .returning(WebhookEvent.id)
        )
        if event_id is None:
            await session.rollback()
            return IngestResult.DUPLICATE

        if needs_review:
            await enqueue(session, "review", {"event_id": event_id})

        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return IngestResult.QUEUED if needs_review else IngestResult.IGNORED
