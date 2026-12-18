"""Run Alembic against the local database, using the values from .env.

Usage, from backend/:  uv run python scripts/migrate.py upgrade head
"""

import os
import sys
from pathlib import Path

from alembic.config import main as alembic
from dotenv import dotenv_values
from sqlalchemy import URL

BACKEND = Path(__file__).resolve().parents[1]
ENV_FILE = BACKEND.parent / ".env"
NEEDED = ["POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "GITHUB_WEBHOOK_SECRET"]

env = dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False)

missing = [name for name in NEEDED if not env.get(name)]
if missing:
    sys.exit(f"Missing in {ENV_FILE}: {', '.join(missing)}")

url = URL.create(
    "postgresql+asyncpg",
    username=env["POSTGRES_USER"],
    password=env["POSTGRES_PASSWORD"],
    host="127.0.0.1",
    port=5433,
    database=env["POSTGRES_DB"],
)

# Only this process sees these values. They disappear when the command ends.
os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
os.environ["GITHUB_WEBHOOK_SECRET"] = env["GITHUB_WEBHOOK_SECRET"]

alembic(argv=["-c", str(BACKEND / "alembic.ini"), *sys.argv[1:]])
