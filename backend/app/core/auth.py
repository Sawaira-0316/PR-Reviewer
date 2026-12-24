"""Who is asking? Sessions, and the checks every logged-in endpoint needs.

A login gives the browser a long random token in a cookie. We store only its SHA-256 hash, so a
copy of the database cannot be used to log in as anyone. The cookie is HttpOnly (page scripts
cannot read it) and SameSite=Lax. On top of that, every request that changes something must
come from our own web page (see `require_same_origin`), because a cookie alone would let any
other website make the browser send it.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import User, UserSession
from app.db.session import get_session

SESSION_COOKIE = "session"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create_session(session: AsyncSession, user: User, now: datetime | None = None) -> str:
    """Start a login. Returns the token for the cookie; the database keeps only its hash."""
    now = now or datetime.now(UTC)
    token = secrets.token_urlsafe(48)
    session.add(
        UserSession(
            token_hash=hash_token(token),
            user_id=user.id,
            expires_at=now + timedelta(days=get_settings().session_days),
        )
    )
    await session.flush()
    return token


async def user_for_token(
    session: AsyncSession, token: str | None, now: datetime | None = None
) -> User | None:
    if not token:
        return None
    return await session.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == hash_token(token),
            UserSession.expires_at > (now or datetime.now(UTC)),
        )
    )


async def end_session(session: AsyncSession, token: str | None) -> None:
    if token:
        await session.execute(
            delete(UserSession).where(UserSession.token_hash == hash_token(token))
        )


async def current_user(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> User:
    user = await user_for_token(session, request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(401, "Not logged in")
    return user


async def admin_user(user: Annotated[User, Depends(current_user)]) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Operators only")
    return user


def allowed_origins() -> set[str]:
    settings = get_settings()
    return {settings.frontend_origin.rstrip("/"), settings.public_base_url.rstrip("/")}


async def require_same_origin(request: Request) -> None:
    """Refuse a request that changes something unless it comes from our own pages.

    Browsers always say where a POST comes from (`Origin`). A request without it, or from another
    site, is refused. Safe requests (reading) are not checked.
    """
    if request.method not in UNSAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is None:
        referer = request.headers.get("referer", "")
        origin = "/".join(referer.split("/")[:3]) if referer else None
    if origin is None or origin.rstrip("/") not in allowed_origins():
        raise HTTPException(403, "Requests must come from the dashboard")
