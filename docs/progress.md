# Progress

The full plan is in [pr-reviewer-v1-blueprint.md](pr-reviewer-v1-blueprint.md).
A phase is finished only when the developer says "Phase N done".

| Phase | What it is | Status | Still open |
|---|---|---|---|
| 0 | Repo, Docker Compose, CI | Done | - |
| 1 | Webhook ingest | Done | - |
| 2 | Postgres job queue | Code complete | The developer says "Phase 2 done", then the branch is merged |
| 3 | GitHub client | Not started | Register the GitHub App just before this phase |
| 4 | Review engine | Not started | Open decisions 1 and 2, and a job can run twice (see "Notes for later phases") |
| 5 | Auth and tenant API | Not started | Open decision 4, and viewing and retrying dead jobs |
| 6 | Frontend pages | Not started | - |
| 7 | Quality: more tests, eval set, load test | Not started | - |
| 8 | Deploy, README, demo | Not started | Run migrations before starting the app, readiness check, shutdown grace period |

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
- [ ] Developer says "Phase 2 done", then merge into main

## Changes to the plan

- GitHub App registration and the tunnel move from Phase 0 to just before Phase 3.
- Phase 1 is tested with a local script that sends signed fake webhooks.
- Real GitHub webhooks are therefore first tested just before Phase 3.
- Open decision 1 (rerun vs unique rule) moves from Phase 1 to Phase 4, because Phase 1 does not create the `reviews` table.
- Phase 1 added `webhook_events.body_hash` (not in the blueprint's data model) to close a replay gap. See the blueprint's section 11.
- Rows saved before `body_hash` existed have none. Only local test rows are affected.
- Phase 2 needed no new tables or migrations.
- The stand-in review in `app/workers/handlers.py` has two demo switches (`seconds`, `fail`) that Phase 4 removes.

## Notes for later phases

Weak spots seen during Phase 2 and left alone on purpose.

| # | Note | For |
|---|---|---|
| 1 | A job can run twice. If a worker finishes just as the job is taken back, its work is wasted and the job runs again. Only one worker can mark a job done, but the work itself can happen twice. | Phase 4: no duplicate comments on GitHub (open decision 2) |
| 2 | A worker that learns its job was taken away (`job_lost`) does not stop working, it only fails to finish. With the AI call this could waste money. | Phase 4: tell the handler to stop |
| 3 | A job whose type is unknown is retried like any failure and is dead after 5 attempts. | Small fix, any time |
| 4 | There is no way to look at dead jobs or run them again, apart from the `status` column in the database. | Phase 5: admin endpoints |
| 5 | A worker's id is `hostname-pid`, which stays the same when its container restarts. A random part per start would be safer. | Small fix, any time |
| 6 | `docker stop` in the middle of a job: after 10 seconds Docker kills the worker. The job is not lost, rescue takes it back after 2 minutes, but it is late. | Phase 8: `stop_grace_period` |
| 7 | The app starts quietly when the database is behind the code, then answers every request with a 500 (this happened in the Phase 2 live test). | Phase 8: run `alembic upgrade head` before starting, and make `/readyz` check the migration version |
