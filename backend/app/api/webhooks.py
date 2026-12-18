"""The endpoint GitHub sends webhooks to."""

import hashlib
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import verify_signature
from app.db.session import get_session
from app.services.webhook_ingest import ingest

# GitHub does not send payloads larger than 25 MB.
MAX_BODY_BYTES = 25 * 1024 * 1024

router = APIRouter()


async def read_body(request: Request) -> bytes:
    """Read the raw body, stopping as soon as it is too large."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(413, "Payload too large")
    return bytes(body)


@router.post("/webhooks/github")
async def github_webhook(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    signature: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
    event_type: Annotated[str | None, Header(alias="X-GitHub-Event")] = None,
    delivery_id: Annotated[str | None, Header(alias="X-GitHub-Delivery")] = None,
) -> dict[str, str]:
    body = await read_body(request)

    # First, before we look at anything inside the message: is it really from GitHub?
    secret = get_settings().github_webhook_secret.get_secret_value()
    if not verify_signature(secret, body, signature):
        raise HTTPException(401, "Invalid signature")

    if not event_type or not delivery_id:
        raise HTTPException(400, "Missing GitHub headers")

    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Body is not valid JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(400, "Body must be a JSON object")

    body_hash = hashlib.sha256(body).hexdigest()
    result = await ingest(session, delivery_id, body_hash, event_type, payload)
    return {"status": result}
