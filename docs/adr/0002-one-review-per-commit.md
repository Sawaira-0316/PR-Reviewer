# 0002. One review per commit: a unique key, two stages and a marker

**Status:** accepted (Phase 4; the re-run part in Phase 5)

## Context

GitHub can send the same event twice, a job can be run twice (ADR 0001), and a worker can crash at any moment,
including just after GitHub accepted the review and before we saved that fact. Posting two reviews, or paying
the model twice, is visible and costs money.

## Decision

- `reviews` is unique on (repository, pull request, commit). A second job for the same commit finds the row
  and does nothing (one atomic `UPDATE` claims it; a claim older than 10 minutes belongs to a crashed worker).
- The work is two saved stages. Stage 1 asks the model and saves the findings (`analyzed_at`). Stage 2 posts
  **one** GitHub review with all inline comments and saves GitHub's review id at once. A retry skips every
  finished stage.
- The review text ends with a hidden marker (`review id` and `run`). After a crash between "GitHub accepted"
  and "id saved", the retry lists the pull request's reviews, finds a review by a **Bot** with the marker and
  takes its id instead of posting again. Model text cannot forge the marker (`<!--` is neutralised), and a
  person's review with the marker is ignored.
- A re-run of the same commit reuses the row: status back to `queued`, `run` plus one, findings replaced, cost
  and tokens added up. The new review carries the new run number.

## Consequences

- A commit is reviewed once, however many times its webhook arrives.
- Remaining gap: GitHub may need a moment before a new review shows in its list, so a retry within a second or
  two of a crash could still post twice. It was judged rare and harmless (a duplicate comment, not lost data).
- If GitHub refuses an inline comment (HTTP 422), everything is posted in the review text instead.
- The whole behaviour is covered by tests, including crashes between the stages.
