# AI PR Reviewer: v1 Blueprint (Full-Stack Backend Project)

Working name: TBD (ReviewPilot, DiffLens and PRLens are already used by other products; verify any new name on Google, GitHub Apps, PyPI/npm and domains before committing).

## 1. Definition

A GitHub App that automatically reviews pull requests. On PR open/update it receives a signed webhook, processes the diff asynchronously, and posts inline review comments plus a summary. A React dashboard shows review history, live status, per-repo settings, feedback and LLM cost.

Scope of v1: production-grade full-stack backend. The AI is a single LLM call behind a provider interface. No RAG, agents, embeddings or graphs (those belong to the later AI-engineering project). The bot only comments and suggests; it never edits code. No Redis: the job queue lives in PostgreSQL.

## 2. Architecture

```
GitHub --webhook--> FastAPI (verify HMAC, dedupe by delivery id, store event + insert job in ONE transaction) --> 200 OK
                         |
                         v
                    PostgreSQL  <-- worker polls: SELECT ... FOR UPDATE SKIP LOCKED
                         ^                         |
                         |                         v
    React dashboard <- REST + SSE - FastAPI     Worker process:
                                                 1. installation token (app JWT -> token, cached in memory)
                                                 2. fetch PR files/diff
                                                 3. filter + chunk
                                                 4. LLM provider -> structured findings
                                                 5. post inline comments + summary
                                                 6. record tokens/cost, update status
                                                 (retry w/ backoff -> status "dead" = dead-letter)
```

Why a Postgres queue: the event row and the job row are written in the same transaction, so a webhook can never be saved without its job (no dual-write problem). SKIP LOCKED lets several workers pull jobs safely. One less service to run and deploy. Trade-off: lower throughput ceiling than Redis/SQS and polling overhead; at this scale it is more than enough, and the queue sits behind an interface so it can be swapped later.

## 3. Stack

Backend: Python 3.12, FastAPI (async), SQLAlchemy 2.0 async + Alembic, PostgreSQL (data and job queue), httpx, PyJWT, Pydantic v2, structlog, pytest + pytest-asyncio, ruff.
Frontend: React + TypeScript + Vite, TanStack Query, Tailwind, Recharts.
Ops: Docker + docker-compose (api, worker, postgres), GitHub Actions (lint, test, build, deploy), cloud deploy (AWS target, final choice at deploy phase), health/readiness endpoints.
LLM: provider interface (one adapter first, cheap/fast model), JSON-schema-validated output.

## 4. Data model

- users: id, github_id (unique), login, avatar_url, created_at
- installations: id, github_installation_id (unique), account_login, account_type, monthly_cost_cap_usd, suspended_at, created_at
- installation_members: user_id, installation_id, role (owner/member)
- repositories: id, installation_id, github_repo_id (unique), full_name, enabled, settings JSONB (ignore_paths, min_severity, custom_instructions)
- webhook_events: id, delivery_id (unique), event_type, action, installation_id, payload JSONB, status, received_at, processed_at, error
- jobs (the queue): id, type, payload JSONB, status (queued/running/done/failed/dead), attempts, max_attempts, run_at, locked_at, locked_by, last_error, created_at; index on (status, run_at)
- reviews: id, repository_id, pr_number, head_sha, status (queued/running/done/failed/skipped), event_id, started_at, finished_at, error, model, tokens_in, tokens_out, cost_usd; unique (repository_id, pr_number, head_sha)
- findings: id, review_id, file_path, line, severity, category, message, suggestion, github_comment_id, posted_at
- feedback: id, finding_id, user_id, vote (+1/-1), created_at; unique (finding_id, user_id)

Dead-letter = jobs with status "dead", listed and retried from the admin page.
All tenant-owned queries are scoped by installation membership; isolation is covered by tests.

## 4a. Key correctness rules

- Webhook: verify X-Hub-Signature-256 with constant-time compare; reject if invalid; respond fast; dedupe on delivery_id.
- Idempotency: unique (repo, pr, head_sha) so redelivery or double-trigger never posts two reviews.
- Queue: claim with FOR UPDATE SKIP LOCKED; a job locked too long (crashed worker) is released by a visibility timeout.
- Retries: exponential backoff with jitter via run_at, max attempts, then status "dead" and admin retry.
- Untrusted input: diff content is treated as hostile (prompt-injection mitigation, output schema validation, never execute anything from it).
- Cost control: per-PR token budget, per-installation monthly cap, skip with a clear status when exceeded.
- Rate limits: respect GitHub secondary rate limits (Retry-After), per-installation concurrency limit.

## 5. API

Public/ingest: POST /webhooks/github
Auth: GET /auth/github/login, GET /auth/github/callback, POST /auth/logout, GET /me
Tenant: GET /installations; GET /installations/{id}/repos; PATCH /installations/{id}/settings; PATCH /repos/{id}/settings
Reviews: GET /reviews (filters: repo, status; cursor pagination); GET /reviews/{id}; POST /reviews/{id}/rerun; GET /reviews/stream (SSE live status); POST /findings/{id}/feedback
Usage: GET /usage/summary, GET /usage/daily
Admin: GET /admin/events; POST /admin/events/{id}/replay; GET /admin/dead-letter; POST /admin/dead-letter/{id}/retry
Ops: GET /healthz, GET /readyz

All versioned under /api/v1 (except webhook and health), documented via OpenAPI.

## 6. Frontend pages

Login (GitHub) / Repositories / Reviews (live list) / Review detail (diff + findings + thumbs up/down + rerun) / Repo settings / Usage and cost / Events admin (webhook log, replay, dead-letter).

## 7. Folder structure

```
/backend
  app/
    api/ (routers: webhooks, auth, reviews, repos, usage, admin)
    core/ (config, security, logging, deps)
    db/ (models, session, migrations)
    services/ (github_client, review_engine, diff_utils, cost)
    queue/ (postgres job queue: enqueue, claim, retry, dead-letter)
    llm/ (provider interface + adapter)
    workers/ (worker loop, job handlers)
  tests/
/frontend
  src/ (pages, components, api client, hooks)
/eval (labeled diffs + scoring script)
/deploy (compose, IaC, CI helpers)
/docs (architecture, ADRs, demo)
docker-compose.yml
README.md
```

## 8. Build order (strictly sequential)

0. Repo, compose (api, worker, postgres), CI skeleton.
1. Webhook ingest: signature verification, idempotent event store, enqueue job in the same transaction.
2. Postgres job queue: claim with SKIP LOCKED, retries with backoff, dead-letter, visibility timeout.
   Before Phase 3: register a dev GitHub App, tunnel for local webhooks.
3. GitHub client: app JWT, installation tokens (cached), fetch diff, post comments.
4. Review engine: filter + chunk, LLM adapter, schema-validated findings, comment posting, cost ledger.
5. Auth + tenant API: GitHub OAuth, sessions, scoped endpoints, SSE.
6. Frontend pages.
7. Quality: unit + integration tests, eval set (labeled diffs, precision/recall), CI gate, load test.
8. Deploy, README with architecture diagram, demo GIF/video, public demo repo.

## 9. Definition of done (what goes on the CV)

- Live URL + public demo repo where anyone can open a PR and see a review.
- CI green with tests; coverage reported.
- Measured numbers in README: review latency p50/p95, cost per PR, webhook throughput under load, eval precision/recall on the labeled set.
- Architecture diagram, ADRs for key decisions (why a Postgres queue, why idempotency key, why SSE).
- Demo video (about 2 minutes).

### Where the project stands against this list (2027-01-01)

| Item | State |
|---|---|
| Live URL | Not done: needs a server and a domain (docs/deploy.md) |
| Public demo repo where anyone can open a pull request | Not done: needs the live system (docs/demo-script.md) |
| CI green with tests; coverage reported | Done: 670 backend and 149 frontend tests, 99% and 97% coverage, gated in CI |
| Review latency p50/p95 | Not measured: needs a live run with a model |
| Cost per pull request | Not measured: needs a live run (the price table and the ledger exist) |
| Webhook throughput under load | Measured on one laptop: 55 to 116 requests/s (docs/quality.md) |
| Eval precision/recall on the labeled set | Not measured: harness and 26 cases exist, no run yet |
| Architecture diagram | Done (docs/architecture.svg) |
| ADRs: Postgres queue, idempotency key, SSE | Done, plus four more (docs/adr/) |
| Demo video (about 2 minutes) | Not done: script is ready |

## 10. Deferred to the AI-engineering project

RAG over the repository, multi-agent graph, feedback-driven memory, LLM-as-judge evals, tracing and guardrails.

## 11. Open decisions

Known weak spots in this blueprint, and how each was decided.

No decision is open any more. New weak spots found later go here.

### Resolved

| # | Weak spot | How it was resolved |
|---|---|---|
| 3 | Slow jobs running twice | A slow but healthy worker looks the same as a dead one, so a plain timeout would give its job to a second worker. Phase 2 uses three layers: a working worker sends a heartbeat every 30 seconds, a job is only taken back after 2 quiet minutes, and `complete`, `fail` and `heartbeat` only work for the worker that took the job (compared on `locked_by`). A job whose worker died is taken back and run again, and a slow worker that finishes too late changes nothing. This does not stop the work itself from running twice, which Phase 4 must handle (open decision 2). Covered by tests, including a heartbeat racing the release. |
| 5 | Replay with a new delivery id | GitHub signs the body but not the `X-GitHub-Delivery` header, so a copied message could carry a new id and pass the delivery-id check. Phase 1 stores a SHA-256 of the raw body in `webhook_events.body_hash` (unique), and the same body twice is a duplicate. Covered by tests. Rows saved before the column existed have no hash. |
| 1 | Rerun vs unique rule | The unique rule stays. A rerun of the same commit does not create a second row: it resets the same `reviews` row to `queued`, raises `run` by one and replaces its findings (`POST /api/v1/reviews/{id}/rerun`, Phase 5; it refuses while the review is queued or running, so two clicks start one run). The earlier GitHub review stays on the pull request, and the new one carries a marker with the new `run` number, so the two cannot be confused. |
| 2 | Duplicate comments after a crash | Two stages and a marker. Stage 1 saves the findings (`analyzed_at`), stage 2 posts one review and saves GitHub's review id at once. All inline comments travel in that one review, so GitHub accepts them together or not at all. The review text ends with a hidden marker (`review id` and `run`). After a crash between "GitHub accepted" and "id saved", the retry lists the pull request's reviews, finds a review by a Bot with the marker, and takes its id instead of posting again. Model text cannot forge the marker (`<!--` is neutralised), and a review written by a person with the marker is ignored. Remaining gap: GitHub may need a moment before a new review shows in the list, so a retry within a second or two of a crash could still post twice. A claim on the review row (10 minute lease) stops two workers doing this at once. Covered by tests. |
| 4 | Admin role and payload leakage | An "operator" is a GitHub login listed in `ADMIN_GITHUB_LOGINS`, saved as `users.is_admin` at each login. It is not an installation role, so being the owner of an installation never gives admin rights. Every `/admin` endpoint checks it (401 without a login, 403 for everyone else). The webhook list shows no payloads; only the single-event view does, and only to operators. Tenant endpoints never use `is_admin`: even an operator sees tenant data only through their own memberships. Covered by tests. Open: payloads are kept forever (retention is a Phase 8 job). |
