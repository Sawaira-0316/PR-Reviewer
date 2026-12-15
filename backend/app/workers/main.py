"""The worker process. Phase 0 placeholder: the job loop arrives in Phase 2."""

import asyncio
import signal

import structlog

from app.core.config import get_settings

log = structlog.get_logger()


async def run(stop: asyncio.Event) -> None:
    """Wait until asked to stop."""
    log.info("worker_started")
    await stop.wait()
    log.info("worker_stopped")


async def main() -> None:
    get_settings()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    # SIGTERM is what `docker stop` sends; SIGINT is Ctrl+C.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    await run(stop)


if __name__ == "__main__":
    asyncio.run(main())
