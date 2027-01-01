# 0003. Live updates with Server-Sent Events that poll the database

**Status:** accepted (Phase 5)

## Context

The dashboard should show a review changing from "running" to "done" without a reload. The server only ever
pushes, and only to one person at a time.

## Decision

`GET /api/v1/reviews/stream` is a Server-Sent Events stream. Every 2 seconds it asks the database for reviews
the person may see that changed since the last one it sent (`updated_at`, set with `clock_timestamp()`), and
sends a small message per change. The dashboard then fetches fresh data. Each look uses its own short database
session, so an open page does not hold a connection.

## Why not the alternatives

- **WebSockets**: two-way, but we only push. More moving parts (upgrade handling, ping/pong), no gain.
- **Postgres LISTEN/NOTIFY**: no polling, but needs a long-lived connection per open page or a fan-out layer.
- **Polling from the browser**: simplest, but every page asks for a whole list every few seconds.
- **Redis pub/sub**: a new service (ADR 0001).

## Consequences

- Works through any ordinary HTTP proxy. The proxy must not buffer it (Caddy: `flush_interval -1`), and the
  browser reconnects by itself.
- Load grows with the number of open pages (one query per page every 2 seconds). Fine for a few people; this is
  the first thing to replace with LISTEN/NOTIFY if many pages stay open.
- Cloudflare's free quick tunnels do not carry event streams, so it cannot be tried through one.
- Not load tested (docs/quality.md).
