"""What a worker does with each type of job.

The review job reads the webhook event, finds out which pull request it is about, and hands it to
the review engine. This file only connects the pieces; the thinking is in services/review_engine.py.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import lru_cache

import anthropic
import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Job, WebhookEvent
from app.db.session import get_engine
from app.llm.anthropic_provider import AnthropicReviewer
from app.llm.base import ReviewProvider
from app.services.github_auth import GitHubAppAuth
from app.services.github_client import GitHubClient
from app.services.github_events import pull_request_from_payload
from app.services.review_engine import EngineLimits, review_pull_request
from app.services.tenants import prepare_tenant, tenant_from_payload

log = structlog.get_logger()

Handler = Callable[[Job], Awaitable[None]]


class UnknownJobType(Exception):
    pass


@lru_cache
def github_login() -> GitHubAppAuth | None:
    """The App's login, or None when no GitHub App is set up.

    It lives as long as the process, so its one-hour tokens are reused from job to job.
    Raises GitHubError if the private key cannot be used.
    """
    settings = get_settings()
    if not settings.github_app_configured:
        return None
    return GitHubAppAuth.from_key_file(
        settings.github_app_client_id, settings.github_private_key_path
    )


@asynccontextmanager
async def github_session() -> AsyncIterator[GitHubClient | None]:
    """A GitHub client for the length of one job, or None when no GitHub App is set up."""
    auth = github_login()
    if auth is None:
        yield None
        return
    async with httpx.AsyncClient(timeout=30) as http:
        yield GitHubClient(http, auth)


def make_provider() -> ReviewProvider | None:
    """The model that writes reviews, or None when no Anthropic key is set."""
    settings = get_settings()
    if settings.anthropic_api_key is None:
        return None
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key.get_secret_value())
    return AnthropicReviewer(client, settings.review_model)


def engine_limits() -> EngineLimits:
    settings = get_settings()
    return EngineLimits(
        max_chunk_chars=settings.review_max_chunk_chars,
        max_chunks=settings.review_max_chunks,
        max_findings=settings.review_max_findings,
        min_severity=settings.review_min_severity,
    )


async def review_event(event_id: int) -> None:
    """Review the pull request that a webhook event is about."""
    async with AsyncSession(get_engine()) as session:
        event = await session.get(WebhookEvent, event_id)
    if event is None:
        raise LookupError(f"webhook event {event_id} does not exist")

    pull_request = pull_request_from_payload(event.payload)
    if pull_request is None:
        log.info("review_skipped", event_id=event_id, reason="no pull request details in the event")
        return

    async with github_session() as github:
        if github is None:
            log.info("review_skipped", event_id=event_id, reason="no GitHub App is set up")
            return
        provider = make_provider()
        if provider is None:
            log.info("review_skipped", event_id=event_id, reason="no Anthropic key is set")
            return

        # expire_on_commit=False: the engine keeps using the review after each commit.
        async with AsyncSession(get_engine(), expire_on_commit=False) as session:
            ref = tenant_from_payload(event.payload)
            tenant = await prepare_tenant(session, ref) if ref else None
            review = await review_pull_request(
                session,
                github,
                provider,
                pull_request,
                event_id=event_id,
                limits=engine_limits(),
                tenant=tenant,
            )
        log.info(
            "review_result",
            repo=pull_request.repo,
            number=pull_request.number,
            review_id=review.id,
            status=review.status,
        )


async def review(job: Job) -> None:
    """Run a review job.

    Two demo switches remain because the queue tests use them to make a job slow or failing:
    {"seconds": 20} pretends to work for 20 seconds, and {"fail": true} fails. Only we write job
    payloads, so nobody outside can set them.
    """
    log.info(
        "review_started",
        job_id=job.id,
        attempt=job.attempts,
        event_id=job.payload.get("event_id"),
    )
    await asyncio.sleep(job.payload.get("seconds", 0))
    if job.payload.get("fail"):
        raise RuntimeError("demo failure")

    event_id = job.payload.get("event_id")
    if event_id is not None:
        await review_event(event_id)
    log.info("review_finished", job_id=job.id)


HANDLERS: dict[str, Handler] = {"review": review}


def get_handler(job_type: str) -> Handler:
    try:
        return HANDLERS[job_type]
    except KeyError:
        raise UnknownJobType(job_type) from None
