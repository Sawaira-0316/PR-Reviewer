# Quality: tests, the eval, and the load test

Everything here was measured, not estimated, except where a line says "not measured".

## Tests and coverage

| | Tests | Coverage | CI fails below |
|---|---|---|---|
| Backend (pytest, real Postgres, branch coverage) | 670 | 99% | 95% |
| Frontend (Vitest, fake API) | 149 | 97% statements, 94% branches | 90% statements, 85% branches |

- Backend coverage needs `concurrency = ["greenlet", "thread"]` (in `pyproject.toml`). Without it SQLAlchemy's
  async code is not counted and the report shows a false 93%. The files Alembic generates (`app/db/migrations`) are
  left out of the count; the smoke test and every test database setup run them for real.
- CI also fails if any backend test is skipped (a skipped test would hide untested code behind a green check).
- Coverage says which lines ran, not that the tests would notice a bug. For that, every feature of Phases 4 to 7 was
  checked by hand with **mutation checks**: break the code on purpose (flip a condition, remove a check) and confirm a
  test fails. About 170 such changes were tried across the phases. A few survived at first and led to better tests; a
  few were harmless duplicates of other code. This is manual, not automated, and is not run in CI.

## The eval (how good are the reviews?)

26 labeled pull requests, a scorer for precision and recall, a runner for the real model and a free replay of a
recording. **There are no quality numbers yet**: they need one live run with an Anthropic key. How it works, how to
turn it into a CI gate and why 26 author-labeled cases are a weak yardstick are in [eval/README.md](../eval/README.md).

## Load test (measured 2026-12-26)

**Where it ran.** One laptop (Intel Core i5-8250U, 4 cores / 8 threads, 7.6 GB RAM, Windows), with everything on it
at once: the load generator (Python), the API (uvicorn) and Postgres 17 (Docker Desktop). A fresh, empty database
(not the development one). The API ran outside Docker. This is **not** a production capacity figure: a real server
would not share its CPU with the load generator, and would use a managed or tuned database.

**Webhooks.** 2000 signed `pull_request` webhooks per run; each is stored together with its job in one transaction.
Command: `uv run python scripts/load_test.py webhooks --url ... --secret ... --count 2000 --concurrency N`.

| API processes | At a time | Requests/s | Latency p50 | p95 | p99 | Answers |
|---|---|---|---|---|---|---|
| 1 | 10 | 94 | 97 ms | 153 ms | 201 ms | 2000 x 200 queued |
| 1 | 50 | 63 | 714 ms | 1,673 ms | 2,337 ms | 2000 x 200 queued |
| 1 | 100 | 55 | 1,093 ms | 5,692 ms | 7,219 ms | 2000 x 200 queued |
| 4 | 10 | 116 | 68 ms | 161 ms | 226 ms | 2000 x 200 queued |
| 4 | 50 | 72 | 465 ms | 1,997 ms | 3,466 ms | 2000 x 200 queued |

Correctness checks inside every run all passed: 20 copies of one message sent at the same moment gave exactly **1**
accepted; a forged signature gave **401**; no request failed.

What this says, and what it does not:

- On this laptop the API takes in roughly 55 to 115 webhooks per second. A pull request produces a handful of
  webhooks, so that is far more than a small deployment needs. It is not a statement about other hardware.
- Throughput **falls** as more requests arrive at once, and the slowest requests wait seconds. Four processes helped
  only a little (94 to 116 requests/s), so the limit is not just the one Python process. The cause was **not
  investigated**: the shared CPU, the database connection pool (the default of 15 connections) and the database's
  disk flush on every commit are all candidates.
- Webhooks arrive in bursts, but GitHub only needs a fast answer, and the work after that happens in the queue.

**Job queue.** 2000 jobs added, then taken by N workers that each pretend to work for 10 ms
(`uv run python scripts/load_test.py queue --database-url ... --jobs 2000 --workers N`):

| Workers | Jobs/s | Claim latency p50 / p95 / p99 | Jobs taken twice | Jobs done |
|---|---|---|---|---|
| 1 | 17 | 20 / 39 / 49 ms | **0** | 2000 / 2000 |
| 4 | 83 | 21 / 37 / 72 ms | **0** | 2000 / 2000 |
| 8 | 86 | 38 / 62 / 137 ms | **0** | 2000 / 2000 |

- No job was ever taken by two workers (`FOR UPDATE SKIP LOCKED` works under contention).
- Going from 4 to 8 workers added almost nothing: on this machine the database, not the workers, is the limit.
- Adding the 2000 jobs took 8 to 13 seconds (150 to 240 per second), one row at a time.
- A real review takes seconds (the model call), so a worker is busy for seconds per job; 17 jobs/s per worker is not
  the bottleneck. **Review latency and cost per pull request are not measured**: they need the live eval run.

**Not measured:** the live feed (SSE) with many pages open, the dashboard under load, database growth over time, a long
soak test, and anything on production hardware.

## Deploy smoke test (2027-01-01)

`bash deploy/smoke_test.sh` builds the production stack (`deploy/docker-compose.prod.yml`) with a key and secrets it
makes up, as its own Compose project, and checks it from the outside through the Caddy entrance. It also runs in CI
(`deploy-smoke`). **41 checks, all passed** on the laptop:

- The dashboard and a deep link are served; assets are cached for a year, `index.html` never; gzip works.
- Security headers are present (Content-Security-Policy, HSTS, X-Frame-Options, nosniff, Referrer-Policy) and the
  `Server` header is gone.
- `/api` reaches the API (401 without a login), `/healthz` and `/readyz` answer 200, and `/docs` is off.
- A change without the dashboard's `Origin` is refused (403), one with it works (204); another website gets no CORS
  permission; the live feed needs a login.
- An unsigned webhook is refused (401), a signed one is queued, the same body again is a duplicate, and the worker
  takes the job.
- The API runs as a normal user and has no secret files and no Anthropic key; the worker has both; only the entrance
  publishes ports (not the API, the worker or the database).
- With Postgres stopped, `/readyz` is 503 while `/healthz` stays 200, and `/readyz` recovers by itself when Postgres
  comes back.
- A backup is made and restored into an empty database with the same rows and the same migration version. The
  procedure in `docs/deploy.md` (stop writers, drop, create, load, start) was also tried on the running database.
- Stopping an idle worker took 6 seconds and logged `worker_stopped`.

**Does the script catch mistakes?** Yes: with five mistakes put in on purpose (API pages on, a published database
port, the `Server` header back, no Content-Security-Policy, the Anthropic key given to the API) it reported exactly
those five as FAIL and exited with 1; the other 36 checks still passed.

The first run of the script on a Linux machine (CI) found a real deployment mistake that no Windows test could show: the
private key, with the `chmod 600` the guide recommended, could not be read by the worker's user inside the container
(`github_app_not_usable ... PermissionError`), so the worker would not start on a real server. The container's user now
has a fixed number (10001) and the guide tells you to give the key to that user (mode 400).

The first run of the script on the laptop also found two real mistakes in the setup that were then fixed: a `Caddyfile` line
Caddy rejected (so the entrance crashed in a loop, which `--wait` did not notice until a healthcheck was added), and
two helper functions of the script itself that failed for the wrong reason.

What it does **not** cover: a real domain, a real HTTPS certificate (it uses plain HTTP), GitHub's real webhooks,
a real login, a real review, the live feed with a logged-in browser, and memory needs.

## Re-run it

The load test creates thousands of rows. Use a throwaway database, never your normal one:

```powershell
docker run -d --name prr-loadtest-pg -e POSTGRES_PASSWORD=loadtest-only -e POSTGRES_DB=loadtest -p 127.0.0.1:5544:5432 postgres:17
$env:DATABASE_URL = "postgresql+asyncpg://postgres:loadtest-only@127.0.0.1:5544/loadtest"
$env:GITHUB_WEBHOOK_SECRET = "load-test-secret-0123456789abcdef0123456789"
cd backend
uv run alembic -c alembic.ini upgrade head
uv run uvicorn app.main:app --port 8011          # leave running; use a second terminal for the next lines
uv run python scripts/load_test.py webhooks --url http://127.0.0.1:8011 --secret $env:GITHUB_WEBHOOK_SECRET --count 2000 --concurrency 50
uv run python scripts/load_test.py queue --database-url $env:DATABASE_URL --jobs 2000 --workers 4
docker rm -f prr-loadtest-pg
```

The queue test refuses to run when jobs are already waiting (their work would be counted).
