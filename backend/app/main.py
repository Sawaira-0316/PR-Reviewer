"""The API process."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    get_settings()  # fail at startup, not on the first request, if a setting is missing
    yield


app = FastAPI(title="AI PR Reviewer", lifespan=lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. It deliberately does not check the database."""
    return {"status": "ok"}
