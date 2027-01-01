"""The API process."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.reviews import router as reviews_router
from app.api.tenants import router as tenants_router
from app.api.usage import router as usage_router
from app.api.webhooks import router as webhooks_router
from app.core import readiness
from app.core.config import get_settings
from app.core.cors import DashboardCors
from app.db.session import get_session


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    get_settings()  # fail at startup, not on the first request, if a setting is missing
    yield


def docs_enabled() -> bool:
    """The interactive API pages (`/docs`) are on for development and can be switched off."""
    return os.environ.get("ENABLE_DOCS", "true").strip().lower() not in {"0", "false", "no", "off"}


def create_app(enable_docs: bool = True) -> FastAPI:
    application = FastAPI(
        title="AI PR Reviewer",
        lifespan=lifespan,
        docs_url="/docs" if enable_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if enable_docs else None,
    )
    application.include_router(webhooks_router)
    for router in (auth_router, tenants_router, reviews_router, usage_router, admin_router):
        application.include_router(router)
    application.add_middleware(DashboardCors)

    @application.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness: the process is up. It deliberately does not check the database."""
        return {"status": "ok"}

    @application.get("/readyz")
    async def readyz(session: Annotated[AsyncSession, Depends(get_session)]) -> JSONResponse:
        """Readiness: the database answers and is at the version this code needs."""
        why = await readiness.problem(session)
        if why is None:
            return JSONResponse({"status": "ready"})
        return JSONResponse({"status": "not ready", "problem": why}, status_code=503)

    return application


app = create_app(docs_enabled())
