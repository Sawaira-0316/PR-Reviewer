"""Database connection."""

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    """One engine per process. It keeps a few connections open and shares them."""
    return create_async_engine(
        get_settings().database_url.get_secret_value(),
        pool_pre_ping=True,  # replace a dead connection, for example after a database restart
        hide_parameters=True,  # keep saved values, such as webhook contents, out of error logs
    )


async def get_session() -> AsyncIterator[AsyncSession]:
    """Give one request its own session. The caller must commit; anything else is undone."""
    async with AsyncSession(get_engine(), expire_on_commit=False) as session:
        yield session
