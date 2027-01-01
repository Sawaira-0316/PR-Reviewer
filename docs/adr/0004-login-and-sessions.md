# 0004. Login with GitHub, server-side sessions, and a same-origin check instead of tokens

**Status:** accepted (Phase 5)

## Context

People who use the dashboard already have GitHub accounts, and what they may see depends on which accounts
installed the App. The browser holds the login.

## Decision

- Login is the GitHub App's web flow with a random `state` and PKCE. The user access token is used twice (who
  are you, which installations can you reach) and then thrown away. It is never stored or logged.
- The login is a random 48-byte session token in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` over HTTPS). The
  database stores only its SHA-256 hash, with an expiry (7 days). Logout deletes the row.
- Every request that changes something must carry an `Origin` (or `Referer`) equal to the dashboard's address,
  so another website cannot make the browser send a change. CORS allows only that address.
- Memberships are refreshed from GitHub at each login.

## Why not JWTs in the browser

A JWT cannot be revoked before it expires without a server-side list, which is a session table again. Tokens in
`localStorage` can be read by any script that runs on the page; an `HttpOnly` cookie cannot.

## Consequences

- Logging out, or a stolen database, does not give an attacker a working login (only hashes are stored).
- Someone who loses access on GitHub keeps it here until their session ends or they log in again.
- Sessions are not rotated and there is no "log out everywhere".
- Organisation installations have no "owner" role: GitHub's list does not say who administers an organisation.
  Their settings are changed by an operator (`ADMIN_GITHUB_LOGINS`).
