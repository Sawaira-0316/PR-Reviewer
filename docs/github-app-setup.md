# GitHub App and tunnel setup (Phase 3)

Checked against the GitHub docs on 2026-12-20. GitHub's pages may word things a little
differently when you read them; the permissions and event names below are the ones that matter.

Only the owner of the GitHub account can do these steps. They create an identity (the App) and a
secret (its private key), so they are never done by the assistant.

**Three values must stay secret: the private key file, the webhook secret, and the contents of
`.env`. Never paste them into a chat, an issue or a commit.**

## 1. Start the project

```powershell
docker compose up --build -d --wait
```

The API must answer at http://localhost:8000/healthz.

## 2. Start a tunnel

GitHub cannot reach `localhost`. A tunnel gives your API a public address.

```powershell
cloudflared tunnel --url http://localhost:8000
```

Copy the address that ends in `.trycloudflare.com`. Quick tunnels get a new address every time
they start, have no uptime guarantee, and do not support Server-Sent Events. Anyone who knows the
address can reach your API while the tunnel runs, so stop it with Ctrl+C when you are done.

## 3. Register the GitHub App

On GitHub: profile picture > Settings > Developer settings > GitHub Apps > New GitHub App.

| Field | Value |
|---|---|
| GitHub App name | Anything unique on GitHub, 34 characters at most |
| Homepage URL | The URL of this repository |
| Callback URL, Setup URL | Leave empty |
| Request user authorization (OAuth) during installation | Off |
| Webhook > Active | On |
| Webhook URL | `<tunnel address>/webhooks/github` |
| Webhook secret | The value of `GITHUB_WEBHOOK_SECRET` from your `.env` |
| SSL verification | Enabled |
| Repository permissions > Pull requests | Read and write |
| Every other permission | No access (GitHub adds read-only Metadata itself) |
| Subscribe to events | Pull request |
| Where can this GitHub App be installed? | Only on this account |

Click **Create GitHub App**. On the App's settings page, copy the **Client ID**. It looks like
`Iv23...`. It is not a secret.

Why these permissions: reading a pull request's files needs Pull requests: read, and writing a
review needs Pull requests: write. The `pull_request` event needs at least read access to Pull
requests.

## 4. Create the private key

On the App's settings page, find the private keys section and click **Generate a private key**.
GitHub downloads a `.pem` file and keeps only the public half, so this is the only copy.

Move it somewhere **outside this repository**, for example `E:\secrets\pr-reviewer-app.pem`.
(`.gitignore` already ignores `*.pem`, but do not rely on that.)

## 5. Install the App on one test repository

On the App's settings page, click **Install App**, choose your account, select
**Only select repositories**, and pick a repository you do not mind testing in.

## 6. Tell the project about the App

Edit `.env` (it is not in git). Use forward slashes in the path:

```
GITHUB_APP_CLIENT_ID=Iv23...
GITHUB_PRIVATE_KEY_FILE=E:/secrets/pr-reviewer-app.pem
ANTHROPIC_API_KEY=sk-ant-...
```

The Anthropic key comes from the Claude Console (platform.claude.com). Every review costs a little
money, so set a monthly spending limit there first. Without this line the worker still runs, but it
skips every review (`review_skipped` ... `no Anthropic key is set`).

Phase 4 added two tables (`reviews` and `findings`). Bring your local database up to date first,
or the worker fails on its first review:

```powershell
cd backend
uv run python scripts/migrate.py upgrade head
cd ..
```

Then restart so the worker picks it up:

```powershell
docker compose up --build -d --wait
docker compose logs --tail 20 worker
```

The worker log must show `worker_started` and must not show `github_app_not_usable`. If it does,
the log says why (file not found, or not a usable key).

## 7. Try it

1. On the test repository, open a pull request (any small change on a new branch).
2. On the App's settings page open **Advanced** and look at **Recent Deliveries**. The first
   delivery is a `ping`, then `pull_request`. Both should show a green tick (HTTP 200).
3. Watch the worker:

   ```powershell
   docker compose logs -f worker
   ```

   You should see `review_started`, `review_analyzed` (findings, tokens and cost), `review_posted`,
   `review_result` and `job_done`.
4. On the pull request page, the bot's review appears: a summary, and inline comments on the lines
   it found problems on. The summary ends with a hidden marker; that is how the bot recognises its
   own review after a crash.

Push another commit to the branch to see a second review (event `synchronize`). Sending the same
commit again does nothing: one review per commit.

## When something is wrong

| What you see | Likely cause |
|---|---|
| Delivery shows 401 | The webhook secret in GitHub differs from `GITHUB_WEBHOOK_SECRET` in `.env` |
| Delivery shows 500 | The database is behind the code. Run `uv run --directory backend python scripts/migrate.py upgrade head` |
| Delivery shows a connection error | The tunnel stopped or got a new address. Update the Webhook URL in the App settings |
| `github_app_not_usable` in the worker log | The key file path is wrong or the file is not the App's private key |
| `github_app_not_usable` with `PermissionError` | The worker runs as a normal user (number 10001) and cannot read the key file. On Windows or Mac, check that the path in `.env` is the host path. On Linux the file must belong to 10001 with mode 400 (`sudo chown 10001:10001 key.pem && sudo chmod 400 key.pem`) |
| `HTTP 401` or `Bad credentials` from GitHub | Wrong Client ID, or the key does not belong to this App |
| `HTTP 404` on the installation token | The App is not installed on the account or repository |
| `Resource not accessible by integration` | Pull requests permission is missing. After changing a permission, GitHub asks the account owner to accept it on the installation page |
| `job_rate_limited` | GitHub asked the bot to slow down. The job waits as long as GitHub said |
| `review_skipped` ... `no GitHub App is set up` | `GITHUB_APP_CLIENT_ID` or the key file is empty in `.env` |
| `review_skipped` ... `no Anthropic key is set` | `ANTHROPIC_API_KEY` is empty in `.env` |
| Job error `LlmError: Anthropic answered HTTP 401` | The Anthropic key is wrong or was revoked |
| Job error `LlmError: ... HTTP 400` ... `credit balance` | The Console account has no credit left |
| Job error `LlmRateLimited` | Anthropic asked the bot to slow down. The job waits as long as it said |
| `inline_comments_refused` in the log | GitHub refused a comment's line. The bot posts everything in the review text instead |

## Turning the review off

Remove `ANTHROPIC_API_KEY` from `.env` and restart the worker. Webhooks are still saved, but no
review is made and nothing is posted. To stop the bot completely, uninstall the App from the
repository (App settings, **Install App**).

## Login for the dashboard (Phase 5)

The API lets people log in with GitHub and then shows each person only their own installations. Two
things are needed on the App, and one in `.env`.

1. **Callback URL.** App settings, "Identifying and authorizing users", **Callback URL**:
   `http://localhost:8000/api/v1/auth/github/callback` (when deployed, your public address instead).
   It must match `PUBLIC_BASE_URL` in `.env` exactly.
2. **Client secret.** On the same page, "Client secrets", **Generate a new client secret**. GitHub
   shows it once. Put it in `.env` as `GITHUB_APP_CLIENT_SECRET=...`. Never paste it in a chat.
3. **Operators.** `ADMIN_GITHUB_LOGINS=your-github-login` in `.env` gives you the `/api/v1/admin/...`
   tools (webhook log, replay, dead-letter list). Other people get no admin rights, even as owners.

Restart the API (`docker compose up --build -d --wait`). To try it, open
`http://localhost:8000/api/v1/auth/github/login` in a browser. After you approve, you are sent to
`FRONTEND_ORIGIN` (the page built in Phase 6; until then it simply does not load). Then
`http://localhost:8000/api/v1/me` shows who you are. `http://localhost:8000/docs` lists every endpoint.

What to expect:

| What you see | Likely cause |
|---|---|
| 503 "Login with GitHub is not set up" | `GITHUB_APP_CLIENT_ID` or `GITHUB_APP_CLIENT_SECRET` is empty |
| GitHub says "redirect_uri is not associated" | The Callback URL in the App settings differs from `PUBLIC_BASE_URL` |
| 400 "The login expired or did not start here" | You opened the callback link directly, or cookies are blocked. Start again at `/login` |
| 502 "GitHub did not accept the login" | Wrong or expired client secret |
| `/me` shows no installations | The App is not installed on your account, or you logged in before installing. Log in again |

Notes:

- Your list of installations is read from GitHub at login. If you install the App afterwards, log in again.
- The GitHub token used during login is thrown away at once. Only a random session token is kept (as a hash).
- Reviews do not need a login. The App still reviews every repository it is installed on.
