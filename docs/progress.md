# Progress

The full plan is in [pr-reviewer-v1-blueprint.md](pr-reviewer-v1-blueprint.md).
A phase is finished only when the developer says "Phase N done".

| Phase | What it is | Status | Still open |
|---|---|---|---|
| 0 | Repo, Docker Compose, CI | Mostly done | Developer understands each file |
| 1 | Webhook ingest | Not started | Open decision 1 (rerun vs unique rule) |
| 2 | Postgres job queue | Not started | Open decision 3 (slow jobs running twice) |
| 3 | GitHub client | Not started | Register the GitHub App just before this phase |
| 4 | Review engine | Not started | Open decision 2 (duplicate comments after a crash) |
| 5 | Auth and tenant API | Not started | Open decision 4 (admin role and payload leakage) |
| 6 | Frontend pages | Not started | - |
| 7 | Quality: more tests, eval set, load test | Not started | - |
| 8 | Deploy, README, demo | Not started | - |

## Phase 0 checklist

- [x] Repo, settings, API and worker skeleton, tests
- [x] Docker Compose runs api, worker and postgres
- [x] First push to GitHub
- [x] First green CI run
- [ ] Developer understands each file (code tour)

## Changes to the plan

- GitHub App registration and the tunnel move from Phase 0 to just before Phase 3.
- Phase 1 is tested with a local script that sends signed fake webhooks.
- Real GitHub webhooks are therefore first tested just before Phase 3.
