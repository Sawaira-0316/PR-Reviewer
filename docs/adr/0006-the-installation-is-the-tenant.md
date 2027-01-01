# 0006. The installation is the tenant, and other tenants' data is "not found"

**Status:** accepted (Phase 5)

## Context

Many GitHub accounts can install the same App, and a person can belong to several. One account's reviews,
settings and costs must never be visible to another.

## Decision

- The tenant is the GitHub **installation**. `installation_members` says who may see which. A member of an
  organisation installation is a `member`; the `owner` role exists only where the installation is on the person's
  own account.
- Every query of tenant data starts from the person's own installations. There is no endpoint that takes a
  tenant id and trusts it.
- Something that belongs to someone else answers **404, the same as something that does not exist**. A 403
  would confirm that it is there.
- Operators (`ADMIN_GITHUB_LOGINS`) are not an installation role. Their tools (webhook log, replay, dead
  letters) are separate endpoints. The webhook list shows no payloads; only the single-event view does.
- Money: a per-installation monthly cost cap stops reviews before they start.

## Consequences

- Isolation is checked by tests for every endpoint and by deliberate breaking of the code (mutation checks).
- Organisation settings need an operator until GitHub's organisation role is read at login.
- Webhook payloads (repository names, titles of every tenant) are kept forever and readable by operators. A
  retention rule is still to do.
