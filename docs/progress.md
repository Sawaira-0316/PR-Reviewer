# Progress

The full plan is in [pr-reviewer-v1-blueprint.md](pr-reviewer-v1-blueprint.md).
A phase is finished only when the developer says "Phase N done".

| Phase | What it is | Status | Still open |
|---|---|---|---|
| 0 | Repo, Docker Compose, CI | Done | - |
| 1 | Webhook ingest | Code complete | Final live test, then the developer says "Phase 1 done" and the branch is merged |
| 2 | Postgres job queue | Not started | Open decision 3 (slow jobs running twice) |
| 3 | GitHub client | Not started | Register the GitHub App just before this phase |
| 4 | Review engine | Not started | Open decision 1 (rerun vs unique rule), open decision 2 (duplicate comments after a crash) |
| 5 | Auth and tenant API | Not started | Open decision 4 (admin role and payload leakage) |
| 6 | Frontend pages | Not started | - |
| 7 | Quality: more tests, eval set, load test | Not started | - |
| 8 | Deploy, README, demo | Not started | - |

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
- [ ] Final live test on the local Docker app
- [ ] Developer says "Phase 1 done", then merge into main

## Changes to the plan

- GitHub App registration and the tunnel move from Phase 0 to just before Phase 3.
- Phase 1 is tested with a local script that sends signed fake webhooks.
- Real GitHub webhooks are therefore first tested just before Phase 3.
- Open decision 1 (rerun vs unique rule) moves from Phase 1 to Phase 4, because Phase 1 does not create the `reviews` table.
- Phase 1 added `webhook_events.body_hash` (not in the blueprint's data model) to close a replay gap. See the blueprint's section 11.
- Rows saved before `body_hash` existed have none. Only local test rows are affected.
