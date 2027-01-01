# Progress

The full plan is in [pr-reviewer-v1-blueprint.md](pr-reviewer-v1-blueprint.md).
A phase is finished only when the developer says "Phase N done".

| Phase | What it is | Status | Still open |
|---|---|---|---|
| 0 | Repo, Docker Compose, CI | Done | - |
| 1 | Webhook ingest | Done | - |
| 2 | Postgres job queue | Done | - |
| 3 | GitHub client | Done, merged. Live test with real GitHub still open | The App is registered and has a private key, but is not installed on a repository yet. Live test (docs/github-app-setup.md) is combined with Phase 4's |
| 4 | Review engine | Done, merged. Live test with a real model still open | Needs an Anthropic key, the App installed on a test repository, and a tunnel (docs/github-app-setup.md) |
| 5 | Auth and tenant API | Code complete, not merged | Live test: log in with the real App (callback URL and client secret), see the notes below. Then "Phase 5 done" |
| 6 | Frontend pages | Code complete, not merged | Try it in a browser with the real login (needs the Callback URL and client secret), then "Phase 6 done" |
| 7 | Quality: more tests, eval set, load test | Code complete, not merged | A live eval run with an Anthropic key gives the first quality numbers; then "Phase 7 done" |
| 8 | Deploy, README, demo | Code complete, not merged | A real server, a domain and a real deploy (yours to do, see docs/deploy.md); the demo (docs/demo-script.md); the live test of phases 3 to 7 |

## Phase 0 checklist

- [x] Repo, settings, API and worker skeleton, tests
- [x] Docker Compose runs api, worker and postgres
- [x] First push to GitHub
- [x] First green CI run
- [x] Developer understands the project structure

## Phase 1 checklist

- [x] Webhook signature check (HMAC-SHA256, constant-time compare)
- [x] Required webhook secret of at least 32 characters
- [x] Database engine and session, `webhook_events` and `jobs` tables, Alembic migrations
- [x] `enqueue`, and saving an event with its job in one transaction
- [x] `POST /webhooks/github`, with duplicate protection by delivery id and by body hash
- [x] Tests for all of the above (43), CI runs them against a real Postgres and fails on skips
- [x] Script that sends signed fake webhooks to the local app
- [x] Final live test on the local Docker app (replay rejected, forged signature rejected)
- [x] Developer says "Phase 1 done", then merge into main

## Phase 2 checklist

- [x] `claim_next`: takes one due job with FOR UPDATE SKIP LOCKED, never the same job twice
- [x] `complete` and `fail`: only the worker that took a job can finish it
- [x] Retry with a growing, randomised delay (about 1, 2, 4, 8 minutes, capped at an hour), dead after 5 attempts
- [x] `heartbeat` and `release_stuck_jobs`: a worker that has been quiet for 2 minutes loses its job
- [x] Job handlers (a stand-in review that only logs; the real review is Phase 4)
- [x] Worker loop: takes and runs jobs, sends heartbeats, rescues stuck jobs, survives database errors, finishes its job before stopping
- [x] Tests for all of the above (99 in total, 56 new), each rule checked by breaking the code and watching a test fail
- [x] Live test on the local Docker app (a job run from a webhook, a failing job retried later, a killed worker's job taken over)
- [x] Developer says "Phase 2 done", then merge into main

## Phase 3 checklist

- [x] App login: a short-lived RS256 JWT, exchanged for a one-hour installation token that is cached and refreshed five minutes early
- [x] GitHub client: reads a pull request's files (paged, up to GitHub's 3000) and posts reviews that only comment
- [x] Rate limits: honours `retry-after` and `x-ratelimit-reset`, and a job that was rate limited waits as long as GitHub said
- [x] Safety: repository names, numbers and commit ids are checked before any request; errors and logs never contain a token or key
- [x] The review job reads the pull request from the webhook event, lists its files, and can post a test comment (off by default)
- [x] The private key is a read-only secret mounted into the worker only; the worker refuses to start with an unusable key
- [x] Tests with a fake GitHub (offline), each rule checked by breaking the code and watching a test fail
- [x] Setup guide: docs/github-app-setup.md
- [ ] Register the GitHub App, create its private key, install it on a test repository (account owner only)
- [ ] Live test: a real pull request produces a webhook, the worker reads its files and posts the test comment
- [ ] Developer says "Phase 3 done", then merge into main

## Phase 4 checklist

- [x] `reviews` and `findings` tables and migration (unique per repo, pull request and commit)
- [x] Diff handling: skip lock files, generated code and deleted files; work out which lines can take a comment; group files into size-limited chunks
- [x] Model adapter behind an interface (`app/llm/`): Claude through the official SDK, answer forced into a JSON schema and checked again with Pydantic; refusals, cut-off answers and rate limits are told apart
- [x] Prompt: the code is declared data, wrapped in per-request random markers, with line numbers counted for the model
- [x] Findings are checked: unknown files dropped, lines outside the diff kept only as text, duplicates and weak findings removed, capped, mentions and marker look-alikes neutralised
- [x] One review per commit, posted once: two stages, hidden marker, and GitHub's review id saved at once (open decision 2)
- [x] Re-run decision (open decision 1): see the blueprint's section 11
- [x] Cost ledger: tokens, model and dollars per review (price table in `app/services/cost.py`)
- [x] Per pull request budget: at most `REVIEW_MAX_CHUNKS` model calls of `REVIEW_MAX_CHUNK_CHARS` characters
- [x] Tests (offline): fake GitHub, fake model, real Postgres; each rule checked by breaking the code
- [ ] Live test: a real pull request, a real model call, a review on the pull request (needs `ANTHROPIC_API_KEY`; costs a few cents)
- [ ] Developer says "Phase 4 done", then merge into main

## Phase 5 checklist

- [x] Tables and migration: users, sessions, installations, installation members, repositories, feedback
- [x] Login with GitHub (web flow with `state` and PKCE); the GitHub token is thrown away, a random session token is kept as a hash
- [x] Sessions in an HttpOnly, SameSite=Lax cookie; logout; `/me`
- [x] CSRF: every request that changes something must come from the dashboard's address; CORS only for that address
- [x] Tenant scoping: every query starts from the person's installation memberships; someone else's data answers "not found"
- [x] Installations, repositories and their settings (monthly cost cap, ignore paths, minimum severity, notes for the reviewer, on/off)
- [x] Reviews: list (filters, cursor pages), detail with findings and votes, re-run, thumbs up/down
- [x] Live feed of review changes (SSE, polling the database; no Redis)
- [x] Usage: summary and daily numbers, with unpriced reviews counted
- [x] Admin (operators only): webhook log, replay, dead-letter list and retry, cost cap of any installation
- [x] The review honours the repository's settings and the installation's monthly cap, and stops for suspended or removed installations
- [x] Open decisions 1 (done in Phase 4, endpoint now) and 4 (admin role and payload leakage)
- [x] Tests (offline, real Postgres): login, sessions, CSRF, isolation between tenants, every endpoint, the live feed; each rule checked by breaking the code
- [ ] Live test: log in with the real GitHub App (needs the Callback URL and a client secret, see docs/github-app-setup.md)
- [ ] Developer says "Phase 5 done", then merge into main

## Phase 6 checklist

- [x] React + TypeScript + Vite project in `frontend/` (TanStack Query, Tailwind, Recharts, React Router)
- [x] Login page, login guard on every other page, logout that forgets everything held in memory
- [x] Reviews: live list (Server-Sent Events), status and repository filters, "load more"
- [x] Review detail: findings by file, thumbs up/down, review again, link to the pull request on GitHub
- [x] Repositories: monthly limit with a usage bar, reviews on/off, repository settings page
- [x] Usage and cost: totals, two daily charts, the same numbers as a table for screen readers
- [x] Operator page: webhook events (payload only on request), replay, dead letters and retry
- [x] Tests (Vitest, Testing Library, a fake backend): every page, the API client, the live feed, the login guard
- [x] CI runs typecheck, tests and build for the frontend
- [ ] Try the pages in a real browser against the real API with the real login
- [ ] Developer says "Phase 6 done", then merge into main

## Phase 7 checklist

- [x] Backend coverage measured with branch coverage and the greenlet setting: 98%; CI fails below 95%
- [x] Frontend coverage: 97% statements, 94% branches; CI fails below 90% / 85%
- [x] Eval set: 26 labeled pull requests (17 real problems, 3 with a prompt-injection trick, 6 clean changes)
- [x] Scorer: precision, recall, F1, category accuracy, false alarm rate, tricked-diff resistance, latency and cost
- [x] `scripts/run_eval.py`: live run (asks before spending), recording, free replay, minimum thresholds with an exit code
- [x] CI gate that replays a committed baseline against committed thresholds (waits until both exist)
- [x] Load test script and measured numbers for webhook intake and the job queue (docs/quality.md)
- [x] Tests for all of the above; each rule checked by breaking the code and watching a test fail
- [ ] Live eval run with a real model (needs an Anthropic key) and a committed baseline and thresholds
- [ ] Developer says "Phase 7 done", then merge into main

## Phase 8 checklist

- [x] `/readyz`: ready only when the database answers and is at the migration version the code needs (answers never leak details)
- [x] A `migrate` service runs before the API and the worker (development and production compose files)
- [x] Worker stops gracefully (`stop_grace_period`), API pages (`/docs`) can be switched off (`ENABLE_DOCS`)
- [x] Production stack in `deploy/`: Caddy entrance with HTTPS, security headers and the dashboard files; no published database or API port; log rotation; restart policy
- [x] `deploy/smoke_test.sh`: builds that stack with throwaway secrets and checks it from the outside (runs in CI as `deploy-smoke`)
- [x] `deploy/backup.sh`, and a restore that was tried
- [x] Architecture diagram (`docs/architecture.svg`), 7 ADRs (`docs/adr/`), deploy guide (`docs/deploy.md`), demo script (`docs/demo-script.md`), README
- [ ] Deploy to a real server with a real domain (needs a server, a domain and the GitHub App pointed at it)
- [ ] The public demo repository, and the demo video or GIF (need the live system)
- [ ] Live test of phases 3 to 7, then the numbers the blueprint asks for: review latency, cost per pull request, eval precision and recall
- [ ] Developer says "Phase 8 done"

## Changes to the plan

- GitHub App registration and the tunnel move from Phase 0 to just before Phase 3.
- Phase 1 is tested with a local script that sends signed fake webhooks.
- Real GitHub webhooks are therefore first tested just before Phase 3.
- Open decision 1 (rerun vs unique rule) moves from Phase 1 to Phase 4, because Phase 1 does not create the `reviews` table.
- Phase 1 added `webhook_events.body_hash` (not in the blueprint's data model) to close a replay gap. See the blueprint's section 11.
- Rows saved before `body_hash` existed have none. Only local test rows are affected.
- Phase 2 needed no new tables or migrations.
- The stand-in review in `app/workers/handlers.py` has two demo switches (`seconds`, `fail`). Phase 4 kept them, because the queue tests use them to make a job slow or failing. Only we write job payloads.
- Phase 4 removed `GITHUB_POST_TEST_COMMENT`: the real review replaces the test comment.
- Phase 4 keys a review by repository name and installation id instead of a `repository_id` link, because the `repositories` and `installations` tables belong to Phase 5. Phase 5 adds the link.
- The per-installation monthly cost cap needs the `installations` table, so it moves to Phase 5. Phase 4 has the per-pull-request budget only.
- Phase 3's live test was not run on its own; it is combined with Phase 4's (one real pull request tests both).
- Phase 5 added `reviews.repository_id` and `reviews.updated_at` (the live feed and the usage numbers need it). Older reviews have no repository link and still show up, because they are scoped by installation.
- Phase 5 started before "Phase 4 done" was said: the developer asked for it directly.

## Notes for later phases

Weak spots seen during Phase 2 and left alone on purpose.

| # | Note | For |
|---|---|---|
| 1 | A job can run twice. If a worker finishes just as the job is taken back, its work is wasted and the job runs again. Only one worker can mark a job done, but the work itself can happen twice. | Phase 4 made this safe: a second run claims the review row first and finds GitHub's review by its marker. The model call can still be paid twice when two workers overlap. |
| 2 | A worker that learns its job was taken away (`job_lost`) does not stop working, it only fails to finish. With the AI call this could waste money. | Still open: tell the handler to stop |
| 3 | A job whose type is unknown is retried like any failure and is dead after 5 attempts. | Small fix, any time |
| 4 | There is no way to look at dead jobs or run them again, apart from the `status` column in the database. | Phase 5: admin endpoints |
| 5 | A worker's id is `hostname-pid`, which stays the same when its container restarts. A random part per start would be safer. | Small fix, any time |
| 6 | `docker stop` in the middle of a job: after 10 seconds Docker kills the worker. The job is not lost, rescue takes it back after 2 minutes, but it is late. | Done in Phase 8: `stop_grace_period: 120s` on the worker |
| 7 | The app starts quietly when the database is behind the code, then answers every request with a 500 (this happened in the Phase 2 live test). | Done in Phase 8: a `migrate` service runs `alembic upgrade head` first, and `/readyz` says "not ready" when the version is wrong |

## Notes from Phase 3

- `httpx` is now a runtime dependency (it was only a test tool), and so are `PyJWT` and `cryptography`.
- The API never sees the private key; only the worker mounts it.
- Real GitHub webhooks have not been seen yet. The reader of the payload (`app/services/github_events.py`) assumes `repository.full_name`, `number`, `installation.id` and `pull_request.head.sha`. If the live test shows otherwise, fix it there.
- Review comments use `line` and `side`, not the older diff `position`. Phase 4 must check that a line is part of the diff, or GitHub answers 422.
- Posting reviews quickly can trigger GitHub's secondary rate limit, so Phase 4 should post one review per job.
- `list_pull_request_files` keeps every file's patch in memory (up to 3000 files). That is fine while the review only counts them. Phase 4 should skip or cut very large patches before sending anything to the AI.
- `GITHUB_POST_TEST_COMMENT=true` makes the bot comment on every pull request of every repository the App is installed on. Keep the App installed on one test repository only, and switch the flag off after the live test. Phase 4 removes it.
- The private key is mounted by Docker Compose as a file the non-root `appuser` must be able to read. If the worker log says `PermissionError`, that is why; it has not been tried on a real key yet.

## Notes from Phase 4

- The model answers in JSON that the API forces to match a schema, and the answer is checked again. The model's own text is never put into an error message or a log.
- The model is `claude-haiku-5-5` by default (cheap, as the blueprint asks). The price table in `app/services/cost.py` is copied from Anthropic's price list of 2026-12-10 and can go out of date. A model not in the table gets cost `null`, never zero.
- Quality of the reviews has not been measured. There is no eval set yet (Phase 7). Until then, judge the reviews by reading them, and expect some noise.
- Prompt injection: the diff is declared data, wrapped in random markers, and the answer is checked, but a clever diff may still bend a review. The bot cannot do harm with it: it can only post a comment, with mentions removed.
- A draft pull request is reviewed like any other. Skipping drafts is a small change in `webhook_ingest.py` if wanted.
- If a review is re-run for the same commit (Phase 5's rerun button), it reuses the same row; see the blueprint's section 11.
- The Anthropic key is passed only to the worker container. The API container never sees it.
- Unreviewed: very large pull requests are cut to the budget; the review text says which files were left out.

## Notes from Phase 5

- **Roles are coarse.** A person is "owner" of an installation only when it is on their own GitHub account. Organisation installations make everyone a "member", because GitHub's list of installations does not say who administers an organisation. Members can read and re-run; only owners change settings. For organisations the operator changes the cost cap (`PATCH /api/v1/admin/installations/{id}/settings`). Repository settings of an organisation cannot be changed yet. Fix idea: ask GitHub for the person's organisation role at login.
- **Memberships are refreshed at login only.** Someone who loses access on GitHub keeps seeing the data until their session ends (7 days) or they log in again. Fix idea: re-read memberships now and then, or shorten the session.
- **Cost accounting by day.** A review counts on the day it last changed. A re-run moves the whole review (with its earlier cost) to the new day, so "spent this month" can count a re-run's earlier cost again if the first run was in an earlier month. The cap is therefore a little strict, never loose.
- **Cap check is before the review.** A review that starts under the cap may end over it by its own cost (about a cent). Skipped reviews can be re-run after the cap is raised.
- **The live feed polls the database every 2 seconds** per open page. Fine for a few people; it is the first thing to replace (Postgres LISTEN/NOTIFY) if many pages are open. Cloudflare quick tunnels do not carry event streams, so the feed cannot be tried through one.
- **No rate limit on the API** itself yet. Re-run is guarded (one run at a time), but a logged-in member could still click it for every finished review. Each run costs money and is subject to the monthly cap.
- **Sessions are not rotated** and there is no "log out everywhere".
- **The webhook log keeps payloads forever** (they contain repository names and PR titles of every tenant). Only operators can read them. A retention rule belongs to Phase 8.
- `/docs` and `/openapi.json` are public (they only describe the API). Switch them off in production if unwanted.

## Notes from Phase 6

- **The pages were tested against a fake API, not against the real one.** A mistake in how the real API and the pages fit together (a field name, a cookie) would only show in a browser. That is the live test.
- **The review page has no diff.** The API does not store the diff and the API container has no GitHub key. The page links to the pull request on GitHub, where the comments sit next to the code. Showing the diff here would need a new endpoint that reads it from GitHub with the App's key.
- **Only the cost limit of an installation and the settings of a repository can be changed**, and only by an owner. The operator's override of an organisation's limit (`PATCH /api/v1/admin/installations/{id}/settings`) has no button yet.
- **No code splitting except the Usage page** (the charts library is big). The main script is about 325 kB before compression (100 kB gzipped); the Usage page adds 415 kB when opened.
- **The live feed cannot be tried through a Cloudflare quick tunnel** (it does not carry event streams). Use `localhost`.
- **Vitest's default worker pool (`forks`) timed out on Windows**, so the config uses `threads`. If tests hang on another machine, check `pool` in `vite.config.ts`.
- **Mobile layout was not designed**; the tables scroll sideways on narrow screens.
- **No Dockerfile for the frontend yet**: running it in production (static files behind the API's domain, or a CDN) is a Phase 8 decision. If the dashboard and the API end up on different addresses, set `VITE_API_BASE` when building and `FRONTEND_ORIGIN` for the API.

## Notes from Phase 7

- **There are no reviewer-quality numbers yet.** The eval harness is built and tested, but nobody has run it against the real model. Until that happens, "how good is the bot" is unmeasured.
- **The 26 cases were written and labeled by the same author who built the reviewer.** They are a sanity check, not a benchmark. Collecting real pull requests (with the repository owner's permission) and having a second person label them is the way to a trustworthy number.
- **The CI eval gate replays a recording, so it cannot see a worse prompt.** Compare a fresh live run with the previous table before changing the prompt or the model.
- **The load numbers come from one laptop with everything on it.** They show the shape (throughput falls as concurrency rises; no job is ever taken twice), not capacity. The reason throughput falls was not investigated.
- **Possible follow-ups from the load test**: a bulk insert for the queue, a bigger connection pool, and finding out where the time goes in a webhook request (the handler takes about 10 ms of work per request on this machine).
- **Mutation checks are manual.** An automated tool (for example `mutmut`) would run them in CI; it was not added because a run takes many minutes on this machine.
- **No dependency vulnerability scan in CI** (`npm audit`, `pip-audit`); advisories appear without any code change, so a blocking check would fail builds at random. A scheduled, non-blocking report would suit better.

## Notes from Phase 8

- **The deploy setup has never run on a real server.** It was tested as a separate Compose project on one laptop, on plain HTTP. Getting a real HTTPS certificate, GitHub's real webhooks through the proxy, a real login through the proxy and the live feed through Caddy were not tested.
- **Hosting was decided as one server with Docker Compose** (ADR 0007), not AWS services. The blueprint left the choice open.
- **Development now runs the migrations for you** (`docker compose up`): the manual `migrate.py` step is no longer needed, only for a database outside Docker.
- **No monitoring or alerting**, no rate limiting or firewall rules in the app, no vulnerability scan of the images. See "What is protected, and what is not" in docs/deploy.md.
- **Backups stay on the server** unless copied away; the script does not do that.
- **Memory needs were not measured.**
- **The demo and the public demo repository need the live system**, so they are a checklist (docs/demo-script.md), not done.
