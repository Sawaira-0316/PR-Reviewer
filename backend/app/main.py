"""The API process."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.reviews import router as reviews_router
from app.api.tenants import router as tenants_router
from app.api.usage import router as usage_router
from app.api.webhooks import router as webhooks_router
from app.core.config import get_settings
from app.core.cors import DashboardCors


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    get_settings()  # fail at startup, not on the first request, if a setting is missing
    yield


app = FastAPI(title="AI PR Reviewer", lifespan=lifespan)
app.include_router(webhooks_router)
for router in (auth_router, tenants_router, reviews_router, usage_router, admin_router):
    app.include_router(router)

app.add_middleware(DashboardCors)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. It deliberately does not check the database."""
    return {"status": "ok"}
