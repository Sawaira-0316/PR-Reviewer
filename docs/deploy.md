# Deploying on one server

This is the setup from [ADR 0007](adr/0007-deploy-on-one-server-with-compose.md): one Linux server, Docker
Compose, Caddy as the only public entrance.

**Read this first.** The files were tested on a local machine only (see "What was tested" below). They have
**never run on a real server, with a real domain, a real certificate or real GitHub webhooks coming through the
proxy.** Expect to fix small things the first time, and keep the server private (firewall, no public database port)
until you have checked the list at the end.

## What you need

- A Linux server (a virtual machine at any provider) with Docker and the Compose plugin
  ([install guide](https://docs.docker.com/engine/install/)). Memory needs were **not measured**: start with 2 GB
  and watch `docker stats`.
- A domain name whose DNS `A` record points at the server. Ports 80 and 443 must be open (Caddy needs both to get
  the certificate).
- The GitHub App (`docs/github-app-setup.md`) and an Anthropic key with a **monthly spending limit** set in the
  Console.

## 1. Prepare the server

```bash
# Firewall: only SSH, HTTP and HTTPS. The database and the API are not published anyway.
sudo ufw allow OpenSSH && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw enable

git clone https://github.com/Sawaira-0316/PR-Reviewer.git /opt/pr-reviewer
cd /opt/pr-reviewer
```

Copy the GitHub App's private key to the server **from your own computer** (never paste it into a chat or a
ticket), and lock it down:

```bash
scp E:/secrets/pr-reviewer-app.pem you@server:/tmp/github-app.pem       # from your computer
sudo mkdir -p /etc/pr-reviewer && sudo mv /tmp/github-app.pem /etc/pr-reviewer/github-app.pem
sudo chown 10001:10001 /etc/pr-reviewer/github-app.pem    # 10001 is the user the worker runs as
sudo chmod 400 /etc/pr-reviewer/github-app.pem            # and nobody else can read it
```

The owner matters. On Linux Docker hands the file to the container with the owner it has on the server. If you
use `chmod 600` with your own user as owner, the worker cannot read it and stops with
`github_app_not_usable ... PermissionError` (this is exactly what the first run of the smoke test in CI found).
The copy on your own computer stays as it is.

## 2. Settings

```bash
cp deploy/prod.env.example .env.prod
chmod 600 .env.prod
nano .env.prod          # fill in every line; the file explains each one
```

`.env.prod` is in `.gitignore`. It holds secrets in plain text: anyone who can read the file can use them, so
nobody but you should have a login on this server.

## 3. Change the GitHub App for the real address

In the App's settings (`https://github.com/settings/apps/<your-app>`):

| Setting | Value |
|---|---|
| Callback URL | `https://YOUR-DOMAIN/api/v1/auth/github/callback` (exactly `PUBLIC_BASE_URL` + that path) |
| Webhook, Active | ticked |
| Webhook URL | `https://YOUR-DOMAIN/webhooks/github` |
| Webhook secret | the value of `GITHUB_WEBHOOK_SECRET` in `.env.prod` |
| Subscribe to events | Pull request |

The tunnel used for local tests is no longer needed.

## 4. Start it

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod up -d --build --wait
```

In order: Postgres starts, `migrate` brings the tables up to date and exits, the API and the worker start, the API
becomes healthy only when `/readyz` says the database is at the right version, and then Caddy starts and asks for
the certificate.

Check:

```bash
curl -s https://YOUR-DOMAIN/readyz            # {"status":"ready"}
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod ps
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod logs --tail 30 worker   # worker_started
```

Then open `https://YOUR-DOMAIN`, log in, and in the App's **Advanced** tab look at **Recent Deliveries**: each
should be HTTP 200. Open a pull request in a repository where the App is installed.

## Updating

```bash
./deploy/backup.sh                       # first: a copy of the database
git pull
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod up -d --build --wait
```

The migrations run by themselves before the new API starts. If a migration fails, `up` fails and the old API keeps
running. The API restarts for a few seconds; webhooks that arrive in that moment are retried by GitHub, and jobs
wait in the queue.

**Rolling back the code** is `git checkout <earlier version>` and the same `up` command. Migrations only go
forward here: if the new version changed the tables, restore the backup from before the update instead.

## Backups

`deploy/backup.sh` writes a compressed dump to `backups/` and deletes dumps older than 14 days. Run it daily:

```bash
crontab -e
0 3 * * *  cd /opt/pr-reviewer && ./deploy/backup.sh >> backups/backup.log 2>&1
```

**Copy the dumps to another machine or storage** (for example `rsync` or your provider's object storage). A backup
on the server that burns down does not help.

Restore (tested locally on a spare database, see "What was tested"): stop the programs that write, load the dump
into an empty database, start again.

```bash
C="docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod"
$C stop api worker
$C exec -T postgres sh -c 'dropdb -U "$POSTGRES_USER" --if-exists "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
gunzip -c backups/pr-reviewer-YYYY-MM-DD-HHMM.sql.gz | $C exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
$C up -d --wait
```

`dropdb` deletes the current data. Be sure which database you are in before you run it.

## Every day

| Look at | How |
|---|---|
| Is it up? | `curl https://YOUR-DOMAIN/readyz` |
| Dead jobs | The dashboard's Admin page, "Dead letters" (a job that failed 5 times) |
| Webhooks | The Admin page, "Webhook events"; and the App's Recent Deliveries on GitHub |
| Logs | `docker compose ... logs -f worker` (rotated: 3 files of 10 MB per container) |
| Spending | The dashboard's Usage page, and the Anthropic Console |
| Disk | `df -h`; the database and the backups grow |

## What is protected, and what is not

Done: HTTPS with an automatic certificate; HSTS, a strict Content-Security-Policy and other security headers;
Postgres and the API not reachable from outside; the API pages (`/docs`) switched off; the private key and the
Anthropic key only in the worker; secrets only in files outside git; restart on crash; log rotation; the
API container runs as a normal user.

**Not done** (your decision, or future work):

- No rate limiting or web application firewall. Anyone can send requests at `/api` (they need a login for
  almost all of it) and at `/webhooks/github` (refused without a valid signature).
- No intrusion protection such as fail2ban, and no automatic operating-system updates. Keep the server patched.
- No monitoring or alerts. Nothing tells you at 3 a.m. that the worker stopped; you find out by looking.
- Backups stay on the server unless you copy them off.
- One server, one database: see ADR 0007.
- The Docker images are not pinned to a digest and not scanned for known vulnerabilities.

## What was tested

On a laptop, with a throwaway key and throwaway secrets, as a separate Compose project, on plain HTTP (`SITE_ADDRESS=:80`).
You can repeat it any time with `bash deploy/smoke_test.sh` (Docker, curl and openssl; it cleans up after itself;
CI runs it too):
the images build; migrations run before the API; `/readyz` is ready, and becomes 503 when Postgres is stopped while
`/healthz` stays 200; the dashboard and its deep links are served; `/api` and `/webhooks` reach the API; `/docs` is off;
the security headers are present; a signed webhook is saved and its job is taken by the worker; an unsigned one is
refused; a backup can be restored into an empty database. The 41 checks and their results are in `docs/quality.md`.

**Not tested:** a real domain, getting a real HTTPS certificate, GitHub's real webhooks through the proxy, a real
login through the proxy, a real review, memory needs, and the live feed through Caddy with a logged-in browser.

## Before you tell anyone the address

- [ ] `curl https://YOUR-DOMAIN/readyz` says ready, and http:// redirects to https://
- [ ] `https://YOUR-DOMAIN/docs` does not show the API pages
- [ ] Recent Deliveries on GitHub show HTTP 200
- [ ] You can log in, and you see only your own installations
- [ ] A test pull request gets a review, and its cost shows on the Usage page
- [ ] Your Anthropic spending limit is set
- [ ] A backup exists, has been copied off the server, and has been restored once on a spare machine
- [ ] `.env.prod` is readable by you only, and the key file belongs to 10001 with mode 400 (`ls -l`)
- [ ] The worker log shows `worker_started` and not `github_app_not_usable` (`docker compose ... logs worker`)
