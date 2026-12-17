"""Shared test setup: a database session that only ever touches a test database."""

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from dotenv import dotenv_values
from sqlalchemy import URL, make_url, pool, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.models import Base


def test_database_url() -> URL:
    if value := os.environ.get("TEST_DATABASE_URL"):
        return make_url(value)

    env_file = Path(__file__).resolve().parents[2] / ".env"
    env = dotenv_values(env_file, encoding="utf-8-sig", interpolate=False)
    if not env.get("POSTGRES_USER") or not env.get("POSTGRES_PASSWORD"):
        pytest.skip("No test database configured")

    return URL.create(
        "postgresql+asyncpg",
        username=env["POSTGRES_USER"],
        password=env["POSTGRES_PASSWORD"],
        host="127.0.0.1",
        port=5433,
        database="pr_reviewer_test",
    )


test_database_url.__test__ = False  # a helper: stop pytest from running it as a test


async def create_database_if_missing(url: URL) -> None:
    # You cannot connect to a database that does not exist yet, so ask the built-in one.
    engine = create_async_engine(
        url.set(database="postgres"), poolclass=pool.NullPool, isolation_level="AUTOCOMMIT"
    )
    try:
        async with engine.connect() as connection:
            exists = await connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
            )
            if not exists:
                name = engine.dialect.identifier_preparer.quote(url.database)
                await connection.execute(text(f"CREATE DATABASE {name}"))
    except OSError:
        pytest.skip("Test database is not reachable. Is Docker running?")
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """A session with our tables ready. Everything the test does is undone afterwards."""
    url = test_database_url()
    if not (url.database or "").endswith("_test"):
        pytest.fail("Refusing to run tests: the database name must end in _test")

    await create_database_if_missing(url)

    engine = create_async_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.run_sync(Base.metadata.create_all)
            # A commit inside the test only closes a savepoint. The outer transaction stays open.
            async with AsyncSession(
                connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                yield session
            await transaction.rollback()
    finally:
        await engine.dispose()
