# Architecture decisions

One short page for each decision that is hard to change later: what we faced, what we chose, what it costs us,
and what would make us choose again. Newest decisions go at the end. The plan they belong to is in
[../pr-reviewer-v1-blueprint.md](../pr-reviewer-v1-blueprint.md); the diagram is [../architecture.svg](../architecture.svg).

| # | Decision |
|---|---|
| [0001](0001-postgres-is-the-job-queue.md) | Postgres is the job queue (no Redis) |
| [0002](0002-one-review-per-commit.md) | One review per commit: a unique key, two stages and a marker |
| [0003](0003-live-updates-with-server-sent-events.md) | Live updates with Server-Sent Events that poll the database |
| [0004](0004-login-and-sessions.md) | Login with GitHub, server-side sessions, and a same-origin check instead of tokens |
| [0005](0005-the-model-is-untrusted.md) | What the model and the code under review say is untrusted input |
| [0006](0006-the-installation-is-the-tenant.md) | The installation is the tenant, and other tenants' data is "not found" |
| [0007](0007-deploy-on-one-server-with-compose.md) | Deploy on one server with Docker Compose and Caddy |
