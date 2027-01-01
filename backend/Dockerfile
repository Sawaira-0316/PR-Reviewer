FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

WORKDIR /srv

# Dependencies first: this slow layer is reused until the lock file changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY app ./app
# The migration tool and its settings: the "migrate" service runs them before the app starts, and
# /readyz asks them which version the code expects.
COPY alembic.ini ./alembic.ini

# Run as an ordinary user, so a break-in does not get root inside the container. The number is fixed on
# purpose: on Linux a mounted secret keeps the owner it has on the host, so the private key can be given to
# exactly this user (`chown 10001 key.pem; chmod 400 key.pem`, see docs/deploy.md) and nobody else.
RUN useradd --uid 10001 --no-create-home appuser
USER appuser

ENV PATH="/srv/.venv/bin:$PATH"

# Default is the API; docker-compose.yml overrides this for the worker.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
