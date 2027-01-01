"""Is this API ready to take traffic? (`/readyz`)

"Alive" (`/healthz`) only says the process runs. "Ready" says it can do its job: the database
answers and its tables are the ones this code expects. Starting new code on an old database used to
give a 500 on every request; now the answer is a clear "not ready", and a deploy can wait for it.

The replies never contain the database address, a password or an error text, because anyone who can
reach the API can read them.
"""

from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

UNDEFINED_TABLE = "42P01"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@lru_cache
def expected_version() -> str:
    """The newest migration this code knows about."""
    head = ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_current_head()
    if head is None:
        raise RuntimeError("there are no migrations")
    return head


async def problem(session: AsyncSession) -> str | None:
    """Why the API is not ready, in words that are safe to show, or None when it is ready."""
    try:
        found = await session.scalar(text("SELECT version_num FROM alembic_version"))
    except SQLAlchemyError as error:
        # 42P01 is Postgres's own code for "that table does not exist": the database is there,
        # but nobody ran the migrations. Anything else means it could not be asked.
        if getattr(getattr(error, "orig", None), "sqlstate", None) == UNDEFINED_TABLE:
            return "the database has no tables yet: run the migrations"
        return "the database cannot be reached"
    except OSError:
        return "the database cannot be reached"
    if found != expected_version():
        return "the database is not at the version this code needs: run the migrations"
    return None
