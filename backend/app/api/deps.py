"""Things many endpoints need."""

from collections.abc import AsyncIterator

import httpx


async def get_http_client() -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client for calling GitHub during a request. Tests replace it with a fake."""
    async with httpx.AsyncClient(timeout=15) as http:
        yield http
