"""The worker process: takes jobs from the queue and runs them."""

import asyncio
import os
import signal
import socket
from datetime import timedelta

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Job
from app.db.session import get_engine
from app.llm.base import LlmRateLimited
from app.queue.jobs import (
    HEARTBEAT_EVERY,
    claim_next,
    complete,
    fail,
    heartbeat,
    release_stuck_jobs,
)
from app.services.github_auth import GitHubError
from app.services.github_client import GitHubRateLimited
from app.workers.handlers import get_handler, github_login

log = structlog.get_logger()

POLL_EVERY = 1.0  # seconds to wait when the queue is empty
RESCUE_EVERY = 30.0  # how often to look for jobs whose worker died
ERROR_PAUSE = 5.0  # seconds to wait after the database fails


def new_session() -> AsyncSession:
    return AsyncSession(get_engine(), expire_on_commit=False)


async def pause(stop: asyncio.Event, seconds: float) -> None:
    """Sleep, but wake up at once if the worker is told to stop."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


async def keep_alive(job: Job) -> None:
    """While a job runs, keep telling the queue that this worker is still alive."""
    while True:
        await asyncio.sleep(HEARTBEAT_EVERY.total_seconds())
        try:
            async with new_session() as session:
                alive = await heartbeat(session, job)
                await session.commit()
        except Exception:
            log.exception("heartbeat_failed", job_id=job.id)
            continue
        if not alive:
            log.warning("job_lost", job_id=job.id)
            return


async def run_job(job: Job) -> None:
    """Run one job, then mark it done or failed."""
    heartbeats = asyncio.create_task(keep_alive(job))
    error = None
    retry_after = None
    try:
        await get_handler(job.type)(job)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, GitHubRateLimited | LlmRateLimited):
            # The service said how long to wait, so wait that long instead of our usual delay.
            retry_after = timedelta(seconds=exc.retry_after)
            log.warning("job_rate_limited", job_id=job.id, retry_after=exc.retry_after)
        else:
            log.exception("job_failed", job_id=job.id, attempt=job.attempts)
    finally:
        heartbeats.cancel()

    async with new_session() as session:
        if error is None:
            still_ours = await complete(session, job)
        else:
            still_ours = await fail(session, job, error, retry_after=retry_after)
        await session.commit()
    if not still_ours:
        log.warning("job_lost_before_finishing", job_id=job.id)
    elif error is None:
        log.info("job_done", job_id=job.id)


async def take_next_job(worker_id: str) -> Job | None:
    async with new_session() as session:
        job = await claim_next(session, worker_id)
        await session.commit()  # straight after the claim, so other workers see it
        return job


async def rescue_stuck_jobs() -> None:
    async with new_session() as session:
        count = await release_stuck_jobs(session)
        await session.commit()
    if count:
        log.warning("stuck_jobs_released", count=count)


async def run(stop: asyncio.Event, worker_id: str | None = None) -> None:
    """Take and run jobs until asked to stop. The job being run is finished first."""
    worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}"
    log.info("worker_started", worker_id=worker_id)
    loop = asyncio.get_running_loop()
    next_rescue = loop.time()
    while not stop.is_set():
        try:
            if loop.time() >= next_rescue:
                await rescue_stuck_jobs()
                next_rescue = loop.time() + RESCUE_EVERY
            job = await take_next_job(worker_id)
            if job is None:
                await pause(stop, POLL_EVERY)
            else:
                await run_job(job)
        except Exception:
            log.exception("worker_error")  # for example the database went away
            await pause(stop, ERROR_PAUSE)
    log.info("worker_stopped", worker_id=worker_id)


async def main() -> None:
    settings = get_settings()
    if settings.github_app_configured:
        try:
            github_login()  # check the private key now, not when the first job needs it
        except GitHubError as error:
            log.error("github_app_not_usable", reason=str(error))
            raise SystemExit(1) from None
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    # SIGTERM is what `docker stop` sends; SIGINT is Ctrl+C.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    await run(stop)


if __name__ == "__main__":
    asyncio.run(main())
