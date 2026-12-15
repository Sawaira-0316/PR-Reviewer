# Dev GitHub App and tunnel setup

Status: **not done yet.** Checked against the GitHub and Cloudflare docs on 2026-12-15.

The webhook endpoint is built in Phase 1. Until then, GitHub's deliveries will show a 404. That is expected.

## 1. Start a tunnel

GitHub cannot reach your laptop directly. A tunnel gives it a public URL that forwards to your computer.

1. Install `cloudflared`.
2. Start the project with `docker compose up`.
3. In a second terminal, run `cloudflared tunnel --url http://localhost:8000` and copy the URL it prints.

Good to know:

- Anyone with the URL can reach your local API. Stop the tunnel when you are not using it.
- The URL changes every time you create a tunnel. Update the App's webhook URL each time.
- Quick tunnels do not support Server-Sent Events. This matters only if the Phase 5 live stream is tested through one.

## 2. Register the App

On GitHub: profile picture > Settings > Developer settings > GitHub Apps > New GitHub App.

| Field | Value |
|---|---|
| GitHub App name | Anything unique on GitHub, 34 characters at most |
| Homepage URL | Your repo URL |
| Webhook > Active | On |
| Webhook URL | `<tunnel URL>/webhooks/github` |
| Webhook secret | A long random value (see below) |
| SSL verification | Enabled |
| Repository permissions | Pull requests: Read & write. Grant nothing else yourself. |
| Subscribe to events | Pull request |
| Where can it be installed? | Only on this account |

Leave the other fields at their defaults. Login fields are set up in Phase 5.

Generate the webhook secret with:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

## 3. Generate the private key

Next to the App, click **Edit**, then generate a private key. GitHub downloads a `.pem` file and keeps only
the public half, so store it safely. Keep it **outside this repo**.

## 4. Install it

Install the App on one test repository only.

## Secret rules

- Never commit the webhook secret or private key, and never paste them into a chat or an issue.
- If one leaks, replace it on GitHub straight away. Deleting the commit is not enough.

## To confirm in Phase 3

Posting the summary as an ordinary PR comment uses the issues API, which may need another permission.
Check the docs then, and do not grant it in advance.
