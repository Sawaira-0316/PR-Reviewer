# Progress

The full plan is in [pr-reviewer-v1-blueprint.md](pr-reviewer-v1-blueprint.md).
A phase is finished only when the developer says "Phase N done".

| Phase | What it is | Status | Still open |
|---|---|---|---|
| 0 | Repo, Docker Compose, CI | Done | - |
| 1 | Webhook ingest | Done | - |
| 2 | Postgres job queue | Done | - |
| 3 | GitHub client | Done, merged. Live test with real GitHub still open | The App is registered and has a private key, but is not installed on a repository yet. Live test (docs/github-app-setup.md) is combined with Phase 4's |
| 4 | Review engine | Code complete, not merged | Live test with a real model and a real pull request (needs an Anthropic key), then "Phase 4 done" |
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

## Notes for later phases

Weak spots seen during Phase 2 and left alone on purpose.

| # | Note | For |
|---|---|---|
| 1 | A job can run twice. If a worker finishes just as the job is taken back, its work is wasted and the job runs again. Only one worker can mark a job done, but the work itself can happen twice. | Phase 4 made this safe: a second run claims the review row first and finds GitHub's review by its marker. The model call can still be paid twice when two workers overlap. |
| 2 | A worker that learns its job was taken away (`job_lost`) does not stop working, it only fails to finish. With the AI call this could waste money. | Still open: tell the handler to stop |
| 3 | A job whose type is unknown is retried like any failure and is dead after 5 attempts. | Small fix, any time |
| 4 | There is no way to look at dead jobs or run them again, apart from the `status` column in the database. | Phase 5: admin endpoints |
| 5 | A worker's id is `hostname-pid`, which stays the same when its container restarts. A random part per start would be safer. | Small fix, any time |
| 6 | `docker stop` in the middle of a job: after 10 seconds Docker kills the worker. The job is not lost, rescue takes it back after 2 minutes, but it is late. | Phase 8: `stop_grace_period` |
| 7 | The app starts quietly when the database is behind the code, then answers every request with a 500 (this happened in the Phase 2 live test). | Phase 8: run `alembic upgrade head` before starting, and make `/readyz` check the migration version |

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
