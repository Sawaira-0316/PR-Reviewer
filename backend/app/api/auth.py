"""Login with GitHub, logout, and "who am I".

The login only starts a session. What a person may see comes from their installations, which
are read from GitHub at login (see services/tenants.py).
"""

import hmac
from typing import Annotated

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_http_client
from app.core.auth import (
    SESSION_COOKIE,
    create_session,
    current_user,
    end_session,
    require_same_origin,
)
from app.core.config import Settings, get_settings
from app.db.models import Installation, InstallationMember, User
from app.db.session import get_session
from app.services import github_oauth, tenants
from app.services.github_oauth import OAuthError

log = structlog.get_logger()

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_same_origin)], tags=["auth"])

STATE_COOKIE = "oauth_state"
VERIFIER_COOKIE = "oauth_verifier"
FLOW_COOKIE_PATH = "/api/v1/auth"
FLOW_SECONDS = 600


def callback_url(settings: Settings) -> str:
    return f"{settings.public_base_url.rstrip('/')}/api/v1/auth/github/callback"


def cookie_options(settings: Settings, *, max_age: int, path: str) -> dict:
    return {
        "max_age": max_age,
        "path": path,
        "httponly": True,  # page scripts cannot read it
        "samesite": "lax",
        "secure": settings.cookie_secure,
    }


@router.get("/auth/github/login")
async def login() -> Response:
    """Send the person to GitHub. A random `state` and a PKCE verifier wait in cookies."""
    settings = get_settings()
    if not settings.login_configured:
        raise HTTPException(503, "Login with GitHub is not set up on this server")
    state = github_oauth.new_state()
    verifier, challenge = github_oauth.new_pkce()
    response = RedirectResponse(
        github_oauth.authorize_url(
            settings.github_app_client_id, callback_url(settings), state, challenge
        ),
        status_code=302,
    )
    options = cookie_options(settings, max_age=FLOW_SECONDS, path=FLOW_COOKIE_PATH)
    response.set_cookie(STATE_COOKIE, state, **options)
    response.set_cookie(VERIFIER_COOKIE, verifier, **options)
    return response


@router.get("/auth/github/callback")
async def callback(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    http: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    code: Annotated[str | None, Query(max_length=200)] = None,
    state: Annotated[str | None, Query(max_length=200)] = None,
    error: Annotated[str | None, Query(max_length=100)] = None,
) -> Response:
    settings = get_settings()
    if not settings.login_configured:
        raise HTTPException(503, "Login with GitHub is not set up on this server")
    if error or not code:
        raise HTTPException(400, "GitHub login was cancelled or failed")

    # The state we sent must come back unchanged, in the same browser. Otherwise someone may be
    # trying to log us in as them (or us in as someone else) with a link they made.
    expected = request.cookies.get(STATE_COOKIE)
    verifier = request.cookies.get(VERIFIER_COOKIE)
    if not expected or not verifier or not state or not hmac.compare_digest(expected, state):
        raise HTTPException(400, "The login expired or did not start here. Please try again")

    try:
        token = await github_oauth.exchange_code(
            http,
            client_id=settings.github_app_client_id,
            client_secret=settings.github_app_client_secret.get_secret_value(),
            code=code,
            redirect_uri=callback_url(settings),
            verifier=verifier,
        )
        github_user = await github_oauth.fetch_user(http, token)
        installations = await github_oauth.fetch_installations(http, token)
    except OAuthError as error_:
        log.warning("login_failed", reason=str(error_))
        raise HTTPException(502, str(error_)) from None
    finally:
        token = ""  # not kept anywhere

    user = await tenants.upsert_user(session, github_user, settings.admin_logins)
    await tenants.sync_memberships(session, user, installations)
    session_token = await create_session(session, user)
    await session.commit()
    log.info("login", user_id=user.id, installations=len(installations))

    response = RedirectResponse(settings.frontend_origin, status_code=302)
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        **cookie_options(settings, max_age=settings.session_days * 86400, path="/"),
    )
    response.delete_cookie(STATE_COOKIE, path=FLOW_COOKIE_PATH)
    response.delete_cookie(VERIFIER_COOKIE, path=FLOW_COOKIE_PATH)
    return response


@router.post("/auth/logout", status_code=204)
async def logout(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> Response:
    await end_session(session, request.cookies.get(SESSION_COOKIE))
    await session.commit()
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


class InstallationOut(BaseModel):
    id: int
    account_login: str
    account_type: str
    role: str


class Me(BaseModel):
    id: int
    login: str
    avatar_url: str | None
    is_admin: bool
    installations: list[InstallationOut]


@router.get("/me")
async def me(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Me:
    rows = await session.execute(
        select(Installation, InstallationMember.role)
        .join(InstallationMember, InstallationMember.installation_id == Installation.id)
        .where(InstallationMember.user_id == user.id)
        .order_by(Installation.account_login)
    )
    return Me(
        id=user.id,
        login=user.login,
        avatar_url=user.avatar_url,
        is_admin=user.is_admin,
        installations=[
            InstallationOut(
                id=installation.id,
                account_login=installation.account_login,
                account_type=installation.account_type,
                role=role,
            )
            for installation, role in rows
        ],
    )
