"""What a worker does with each type of job.

The review is still a stand-in: it reads the pull request's files from GitHub and logs what it
found, and can post a short test comment. The real review is built in Phase 4.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import lru_cache

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Job, WebhookEvent
from app.db.session import get_engine
from app.services.github_auth import GitHubAppAuth
from app.services.github_client import GitHubClient
from app.services.github_events import pull_request_from_payload

log = structlog.get_logger()

Handler = Callable[[Job], Awaitable[None]]

TEST_COMMENT = (
    "This is a connection test from the PR Reviewer bot. I can see {files} changed file(s) in "
    "this pull request. Real reviews come later."
)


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


async def look_at_pull_request(event_id: int) -> None:
    """Read the pull request's files from GitHub, and post a test comment if that is switched on."""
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

        files = await github.list_pull_request_files(
            pull_request.installation_id, pull_request.repo, pull_request.number
        )
        log.info(
            "pull_request_files_read",
            repo=pull_request.repo,
            number=pull_request.number,
            files=len(files),
            additions=sum(f.additions for f in files),
            deletions=sum(f.deletions for f in files),
        )

        if get_settings().github_post_test_comment:
            review_id = await github.create_review(
                pull_request.installation_id,
                pull_request.repo,
                pull_request.number,
                commit_sha=pull_request.head_sha,
                body=TEST_COMMENT.format(files=len(files)),
            )
            log.info("test_comment_posted", repo=pull_request.repo, review_id=review_id)


async def review(job: Job) -> None:
    """Stand-in for the review.

    Two switches exist for demos and will be removed in Phase 4:
    {"seconds": 20} pretends to work for 20 seconds, and {"fail": true} fails.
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
        await look_at_pull_request(event_id)
    log.info("review_finished", job_id=job.id)


HANDLERS: dict[str, Handler] = {"review": review}


def get_handler(job_type: str) -> Handler:
    try:
        return HANDLERS[job_type]
    except KeyError:
        raise UnknownJobType(job_type) from None
