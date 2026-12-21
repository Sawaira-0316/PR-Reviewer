# AI PR Reviewer

A GitHub App that reviews pull requests with an LLM. It only comments and suggests; it never edits code,
approves or merges anything.

**Status: Phase 3 of 8 (GitHub client).** The app receives GitHub webhooks, queues the work in Postgres,
and a worker can log in as the GitHub App and read a pull request's files. It does **not** call an LLM yet;
that is Phase 4. The full plan is in [docs/pr-reviewer-v1-blueprint.md](docs/pr-reviewer-v1-blueprint.md) and
the current checklist is in [docs/progress.md](docs/progress.md).

## How it works

```
GitHub ──webhook──▶ API (FastAPI) ──▶ Postgres ◀── Worker
                     checks signature   events +      takes one job at a time,
                     saves event + job  jobs queue    talks to GitHub
```

1. GitHub sends a `pull_request` webhook to `POST /webhooks/github`.
2. The API checks the HMAC-SHA256 signature on the raw body, rejects replays (same delivery id or same body),
   and saves the event and its job in one transaction.
3. The worker takes a job from Postgres (`FOR UPDATE SKIP LOCKED`, so two workers never get the same job).
   Failed jobs are retried with a growing delay and become `dead` after 5 attempts. A worker that goes quiet
   for 2 minutes loses its job to another worker.
4. For a review job the worker logs in as the GitHub App (a short-lived JWT signed with the private key, swapped
   for a one-hour installation token), reads the pull request's files, and (only when switched on for testing)
   posts a comment. If GitHub rate limits it, the job waits as long as GitHub asked.

There is no Redis: Postgres is the queue.

## What exists today

| Phase | What | State |
|---|---|---|
| 0 | Project setup, Docker, CI | Done |
| 1 | Webhook ingest with signature check and replay protection | Done |
| 2 | Postgres job queue and worker | Done |
| 3 | GitHub App login and GitHub client | Code complete, live test pending |
| 4 to 8 | AI review, login and tenant API, frontend, quality, deploy | Not started |

## Project layout

| Folder | Contents |
|---|---|
| `backend/app/api` | HTTP routes (`/healthz`, `/webhooks/github`) |
| `backend/app/core` | Settings and the signature check |
| `backend/app/db` | Tables, sessions and Alembic migrations |
| `backend/app/queue` | Job queue: enqueue, claim, retry, heartbeat |
| `backend/app/services` | Webhook ingest, GitHub login, GitHub client, event parsing |
| `backend/app/workers` | The worker loop and job handlers |
| `backend/tests` | Tests that run against a real Postgres |
| `docs` | Blueprint, progress notes, GitHub App setup guide |
| `deploy` | Placeholder for the optional private key secret |

## Run it

You need Docker Desktop. Commands are for PowerShell, from the repo root.

1. Create your settings file, then change the password inside it and set a webhook secret of at least 32
   characters:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Start the API, worker and Postgres:

   ```powershell
   docker compose up --build
   ```

3. Create the tables:

   ```powershell
   cd backend
   uv run python scripts/migrate.py upgrade head
   ```

4. Open http://localhost:8000/healthz. You should see `{"status":"ok"}`.

Postgres saves the password the first time it starts. If you change it in `.env` later, run
`docker compose down -v` first. **This deletes the local database.**

To try the webhook without GitHub, send a signed fake one:

```powershell
cd backend
uv run python scripts/send_fake_webhook.py
```

## Settings

All settings come from `.env` (see `.env.example`). Never commit `.env`.

| Name | Meaning |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | The local database |
| `GITHUB_WEBHOOK_SECRET` | Shared secret GitHub signs webhooks with (at least 32 characters) |
| `GITHUB_APP_CLIENT_ID` | The GitHub App's Client ID. Optional until you connect a real App |
| `GITHUB_PRIVATE_KEY_FILE` | Path to the App's `.pem` key, kept **outside** the repo. Set together with the Client ID |
| `GITHUB_POST_TEST_COMMENT` | `true` makes the worker post a test comment. Leave it `false` normally |

## Run the checks

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.12 for you. The tests need a Postgres whose name
ends in `_test` (see `TEST_DATABASE_URL`); CI starts one and fails if any test is skipped.

```powershell
cd backend
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

## Security rules

- The webhook secret, the private key and `.env` are never committed. `.gitignore` blocks `.env`, `*.pem` and
  `*.key`.
- The private key is mounted into the worker only, as a read-only Docker secret.
- Tokens and keys never appear in logs or error messages.
- The only thing the bot posts to GitHub is a review of type `COMMENT`.

## Connect it to GitHub

See [docs/github-app-setup.md](docs/github-app-setup.md).
