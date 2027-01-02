# AI PR Reviewer

[![CI](https://github.com/Sawaira-0316/PR-Reviewer/actions/workflows/ci.yml/badge.svg)](https://github.com/Sawaira-0316/PR-Reviewer/actions/workflows/ci.yml)

A GitHub App that reviews pull requests with an LLM. When a pull request is opened or updated, it reads the
changed files, asks a Claude model for problems, and posts **one review** on the pull request: a summary and
inline comments. It only comments and suggests. It never edits code, approves or merges anything.

There is also a web dashboard (reviews, repositories and their settings, usage and cost, operator tools) and a
login with GitHub that shows each person only their own accounts.

## Status

| Phase | What | Code | Tried for real? |
|---|---|---|---|
| 0 | Project setup, Docker, CI | Done | Yes |
| 1 | Webhook ingest: signature check, replay protection | Done | Yes |
| 2 | Postgres job queue and worker | Done | Yes |
| 3 | GitHub App login and GitHub client | On `main` | **Not yet** |
| 4 | Review engine: model, findings, one review per commit | On `main` | **Not yet** |
| 5 | Login with GitHub, tenant-scoped API, live feed | On `main` | **Not yet** |
| 6 | Dashboard (React) | On `main` | **Not yet** |
| 7 | Quality: coverage gates, eval set, load test | On `main` | Load test yes; eval **not yet** |
| 8 | Deploy setup, diagram, decisions, demo script | On `main`, tested on one laptop | **Not on a real server**; demo not recorded |

"Not yet" means the code is tested against fakes (a fake GitHub, a fake model, a fake API) and has never run
against the real GitHub App, the real model or a real browser login. **There is no measured review quality yet**,
because that needs one run with an Anthropic key. Details and the open items are in
[docs/progress.md](docs/progress.md); the full plan is in
[docs/pr-reviewer-v1-blueprint.md](docs/pr-reviewer-v1-blueprint.md).

## Screenshots

These are real screenshots of the dashboard talking to the real API, but **the rows are made-up sample data**
in a throwaway database (users `demo-user` and `acme-demo`, invented pull requests and costs). They are not
reviews of real pull requests. The dashboard has not yet been run against a real GitHub App login and a real
Claude model (see Status).

| Reviews (live list) | One review with findings and votes |
|---|---|
| ![Reviews list](docs/screenshots/reviews.png) | ![Review detail](docs/screenshots/review-detail.png) |

| Repositories and monthly limit | Usage and cost | Operator tools |
|---|---|---|
| ![Repositories](docs/screenshots/repositories.png) | ![Usage](docs/screenshots/usage.png) | ![Admin](docs/screenshots/admin.png) |

## How it works

![Architecture: GitHub sends a signed webhook through Caddy to the API, which saves the event and a job in Postgres; a worker takes the job, reads the pull request from GitHub, asks Claude for problems and posts one review; the dashboard reaches the API through the same entrance](docs/architecture.svg)

Why it is built this way (Postgres as the queue, one review per commit, live updates, login and sessions, treating
the model's answer as untrusted, tenants, one-server deploy) is in [docs/adr/](docs/adr/README.md).

1. GitHub sends a `pull_request` webhook to `POST /webhooks/github`. The API checks the HMAC-SHA256 signature on
   the raw body, rejects replays (same delivery id or same body), and saves the event and its job in one
   transaction.
2. A worker takes the job from Postgres (`FOR UPDATE SKIP LOCKED`, so two workers never get the same job). A failed
   job is retried with a growing delay and is `dead` after 5 attempts; a worker that goes quiet for 2 minutes
   loses its job.
3. The worker logs in as the GitHub App (a short-lived JWT, swapped for a one-hour installation token), reads the
   changed files, drops lock files and generated code, and groups the rest into size-limited chunks.
4. Each chunk goes to the model, which must answer in a fixed JSON shape. The answer is checked again: findings
   about files the model was never shown are dropped, comments on lines outside the diff go into the review text,
   and the list is de-duplicated, ranked and capped.
5. One review is posted. A hidden marker in its text lets a retry find it after a crash instead of posting a second
   one, so a commit is reviewed once.
6. Tokens and cost are saved per review. A repository can be switched off or tuned, and an installation can have a
   monthly cost limit; either one makes the review skip.

There is no Redis: Postgres is the queue. The code in a pull request is treated as hostile input: the model is
told it is data, it is wrapped in markers that change on every request, and the output is validated.

## Run it

You need Docker Desktop, [uv](https://docs.astral.sh/uv/) (it installs Python 3.12) and, for the dashboard,
Node.js. Commands are for PowerShell, from the repo root.

1. Create your settings file, then set a database password and a webhook secret of at least 32 characters:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Start Postgres, the API and the worker. A `migrate` service creates or updates the tables first:

   ```powershell
   docker compose up --build -d --wait
   ```

3. Open http://localhost:8000/healthz (you should see `{"status":"ok"}`) and http://localhost:8000/docs (every
   endpoint).

4. The dashboard:

   ```powershell
   cd frontend
   npm install
   npm run dev
   ```

   Open http://localhost:5173. Logging in needs the GitHub App set up (below).

Without a GitHub App and an Anthropic key the stack still runs: webhooks are saved, and the worker skips the
review and says why in its log (`docker compose logs worker`).

Postgres saves the password the first time it starts. If you change it in `.env` later, run
`docker compose down -v` first. **This deletes the local database.**

To try the webhook without GitHub, send a signed fake one: `cd backend; uv run python scripts/send_fake_webhook.py`.

## Connect it to GitHub

Registering the App, the private key, the tunnel for local webhooks, the dashboard login and what to expect are
in [docs/github-app-setup.md](docs/github-app-setup.md).

## Put it on a server

`deploy/` holds a production setup for **one server**: Docker Compose, Caddy as the only public entrance (automatic
HTTPS, the dashboard files, a proxy to the API), migrations before start, `/readyz`, log rotation, and a backup
script. The steps are in [docs/deploy.md](docs/deploy.md), which also lists what is protected and what is not.

`deploy/smoke_test.sh` builds that stack with throwaway secrets and checks it from the outside (CI runs it as
`deploy-smoke`). **It has never been run on a real server, domain or certificate.**

## Settings

All settings come from `.env` (see `.env.example`). Never commit `.env`.

| Name | Meaning |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | The local database |
| `GITHUB_WEBHOOK_SECRET` | Secret GitHub signs webhooks with (at least 32 characters) |
| `GITHUB_APP_CLIENT_ID` | The GitHub App's Client ID |
| `GITHUB_PRIVATE_KEY_FILE` | Path to the App's `.pem` key, kept **outside** the repo; set together with the Client ID |
| `GITHUB_APP_CLIENT_SECRET` | For "Log in with GitHub" in the dashboard (API only) |
| `PUBLIC_BASE_URL`, `FRONTEND_ORIGIN` | Where the API and the dashboard live; the only address allowed to send changes to the API |
| `ADMIN_GITHUB_LOGINS` | GitHub logins (comma separated) who may use the operator page |
| `ANTHROPIC_API_KEY` | The model's key (worker only). Without it reviews are skipped |
| `ENABLE_DOCS` | `false` switches off the interactive API pages (`/docs`); the production setup does this |
| `REVIEW_MODEL` | Which model writes reviews; default `claude-haiku-5-5` |

Review limits (`REVIEW_MAX_CHUNKS`, `REVIEW_MAX_CHUNK_CHARS`, `REVIEW_MAX_FINDINGS`, `REVIEW_MIN_SEVERITY`) have
defaults in `backend/app/core/config.py`.

## Run the checks

The backend tests run against a real Postgres (a database whose name ends in `_test`; the compose one works).

```powershell
docker compose up -d --wait postgres
cd backend
uv sync
uv run pytest --cov          # 670 tests, 99% coverage; CI fails below 95%
uv run ruff check .
uv run ruff format --check .

cd ../frontend
npm run typecheck
npm run coverage             # 149 tests, 97% statements; CI fails below 90%
npm run build
```

CI runs the same checks and also fails if any backend test is skipped.

**Measure the reviewer** (needs an Anthropic key, costs money, asks first): `backend/scripts/run_eval.py` scores the
model on 26 labeled pull requests; see [eval/README.md](eval/README.md). **Load test**: `backend/scripts/load_test.py`.
Both, with the numbers measured so far and their limits, are in [docs/quality.md](docs/quality.md).

## Project layout

| Folder | Contents |
|---|---|
| `backend/app/api` | HTTP routes: webhook, login, installations, reviews, usage, operator tools |
| `backend/app/core` | Settings, the signature check, sessions and request checks |
| `backend/app/db` | Tables, sessions and Alembic migrations |
| `backend/app/queue` | Job queue: enqueue, claim, retry, heartbeat |
| `backend/app/services` | Review engine, GitHub login and client, diff handling, tenants, cost |
| `backend/app/llm` | The model interface, the Claude adapter, the prompt |
| `backend/app/evals` | Scoring for the eval |
| `backend/app/workers` | The worker loop and job handlers |
| `backend/scripts` | Migrations, fake webhook, eval and load test commands |
| `backend/tests` | Tests that run against a real Postgres |
| `frontend` | The dashboard (React, TypeScript, Vite) |
| `eval` | The labeled pull requests |
| `docs` | Blueprint, progress notes, GitHub App guide, deploy guide, quality report, decisions (`adr/`), diagram, demo script |
| `deploy` | Production compose file, Caddy setup, web image, settings template, backup and smoke test scripts |

## Security rules

- The webhook secret, the private key, the client secret, the Anthropic key and `.env` are never committed.
  `.gitignore` blocks `.env`, `*.pem` and `*.key`.
- The private key and the Anthropic key are given to the worker only; the API container never sees them.
- The GitHub token used during login is thrown away at once; only a random session token is kept, as a hash.
- Every request that changes something must come from the dashboard's own address, and every query of tenant data
  starts from the person's installations: someone else's data answers "not found".
- Tokens and keys never appear in logs or error messages. Text from the model is shown and posted as text, with
  `@mentions` and HTML comments neutralised.
- The only thing the bot posts to GitHub is a review of type `COMMENT`.

## Known limits

- Never run against the real GitHub App, model or login (see Status).
- The deploy setup is untested on a real server (see "Put it on a server"). There is no live URL, no demo
  repository and no demo video yet (`docs/demo-script.md` is the plan).
- Not in the setup: monitoring and alerts, rate limiting, intrusion protection, off-server backups.
- Organisation installations have no "owner" role (GitHub does not say who administers an organisation), so their
  settings are changed by an operator.
- The review page has no diff; it links to the pull request on GitHub, where the comments sit next to the code.
- More in the "Notes" sections of [docs/progress.md](docs/progress.md).
