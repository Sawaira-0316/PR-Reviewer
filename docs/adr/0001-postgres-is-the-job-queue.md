# 0001. Postgres is the job queue (no Redis)

**Status:** accepted (Phase 0, built in Phases 1 and 2)

## Context

A webhook must be answered fast, but a review takes seconds to minutes (reading files, a model call, posting).
So the work has to be queued. The usual answer is Redis or a cloud queue. The risk in any queue is the
"dual write": saving the event in one place and the job in another, so that a crash between the two loses work.

## Decision

The queue is a table in the same Postgres database (`jobs`). The webhook handler saves the event and its job in
**one transaction**. A worker takes a job with one `UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED)`.
Failed jobs come back later with a growing delay and are `dead` after 5 attempts. A worker sends a heartbeat
every 30 seconds, and a job that has been quiet for 2 minutes is given to another worker. Finishing or failing a
job only works for the worker that holds it (compared on `locked_by`).

## Consequences

- An event can never be saved without its job, and there is one service less to run, secure and pay for.
- **Measured** (docs/quality.md, one laptop): 1, 4 and 8 workers took 2000 jobs with **0** taken twice.
  Throughput stopped growing at about 85 jobs per second, limited by the database on that machine.
- The work itself can still run twice (a slow worker whose job was taken back). The review engine is therefore
  written to be safe to repeat (ADR 0002).
- Polling costs a query per second per idle worker. Throughput has a ceiling below a real queue's.
- The queue is behind a small interface (`app/queue/jobs.py`), so it can be replaced.

## What would change this

Hundreds of jobs per second, or many workers polling, or jobs that need fan-out and routing. Then move to a
managed queue (for example SQS) and keep the event and job rows for the audit trail.
