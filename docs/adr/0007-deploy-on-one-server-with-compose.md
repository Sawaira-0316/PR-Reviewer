# 0007. Deploy on one server with Docker Compose and Caddy

**Status:** accepted (Phase 8). Written and tested on a local machine; **never run on a real server yet**.

## Context

The blueprint said "cloud deploy (AWS target, final choice at the deploy phase)". The system is a handful of
containers (database, migration, API, worker, entrance), a single developer, small traffic, and no hard
availability requirement. Every extra service is something to learn, pay for and keep patched.

## Decision

One Linux server (a virtual machine at any provider), Docker Compose, Caddy as the only public entrance. Caddy
gets and renews the HTTPS certificate by itself, serves the dashboard files, and proxies `/api`, `/webhooks` and
the health checks to the API. Postgres and the API have no published ports. Migrations run before the API and
the worker start; `/readyz` says "ready" only when the database is at the version the code needs. Logs are
rotated, containers restart by themselves, and `deploy/backup.sh` makes compressed dumps.

## Consequences

- Simple and cheap to run and to understand. The whole setup is a few files in `deploy/`.
- **Single point of failure**: one server, one database. A server failure means downtime until it is rebuilt and
  the latest backup restored. Backups on the same machine do not survive its loss: copy them elsewhere.
- No autoscaling. The worker can be scaled on the same machine (`--scale worker=N`), but the database and the
  machine are the limit (docs/quality.md).
- Updating means a short restart of the API. Reviews waiting in the queue are not lost.
- No infrastructure as code beyond the compose file; no monitoring or alerting beyond health checks and logs.

## What would change this

A second developer, an availability target, or load beyond one machine: move to a managed database, run the API
and worker on a container service (for example ECS), and add a load balancer, monitoring and alerts.
