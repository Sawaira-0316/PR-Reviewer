#!/usr/bin/env bash
# Builds the production stack with throwaway secrets, checks it from the outside, and removes it.
#
#   ./deploy/smoke_test.sh                 (needs Docker, curl, openssl; takes a few minutes)
#
# It never touches your real .env, your real key or your development containers: it uses its own Compose
# project name, its own volumes and a key it makes itself. It runs on plain HTTP (SITE_ADDRESS=:80), so it
# does NOT test getting a real HTTPS certificate.
set -uo pipefail

PORT="${SMOKE_PORT:-8088}"
PROJECT="prr-smoke-$$"
WORK="$(mktemp -d)"
B="http://localhost:$PORT"
SECRET="smoke-webhook-secret-0123456789abcdef0123456789"
FAILED=0

winpath() { (cd "$1" && (pwd -W 2>/dev/null || pwd)); }  # Docker on Windows wants C:/... paths

openssl genrsa -traditional -out "$WORK/key.pem" 2048 2>/dev/null || openssl genrsa -out "$WORK/key.pem" 2048 2>/dev/null
# Prepare the key as on a real server: it belongs to the user the worker runs as (10001), nobody else can read it.
# (Only on Linux: Docker Desktop on Windows and Mac does not pass file owners through.)
if [ "$(uname -s)" = Linux ]; then
  if sudo -n chown 10001:10001 "$WORK/key.pem" 2>/dev/null; then
    chmod 400 "$WORK/key.pem"
  else
    echo "note: no sudo here, so the throwaway key is made readable by everyone instead"
    chmod 644 "$WORK/key.pem"
  fi
fi
cat > "$WORK/smoke.env" <<ENV
SITE_ADDRESS=:80
PUBLIC_BASE_URL=$B
HTTP_PORT=$PORT
HTTPS_PORT=$((PORT + 356))
POSTGRES_USER=smoke
POSTGRES_PASSWORD=smoke-only-password
POSTGRES_DB=smoke
GITHUB_WEBHOOK_SECRET=$SECRET
GITHUB_APP_CLIENT_ID=Iv23smoketest
GITHUB_APP_CLIENT_SECRET=smoke-client-secret
GITHUB_PRIVATE_KEY_FILE=$(winpath "$WORK")/key.pem
ADMIN_GITHUB_LOGINS=smoke-admin
ANTHROPIC_API_KEY=smoke-not-a-real-key
ENV
C=(docker compose -f deploy/docker-compose.prod.yml --env-file "$WORK/smoke.env" -p "$PROJECT")

cleanup() { "${C[@]}" down -v >/dev/null 2>&1; rm -rf "$WORK"; }
trap cleanup EXIT

check() {  # name, expected, actual
  if [ "$2" = "$3" ]; then echo "PASS  $1"; else echo "FAIL  $1 (expected [$2], got [$3])"; FAILED=1; fi
}
has() {  # name, text that must be in, text (no pipes: "grep -q" closing early would break "pipefail")
  local hay needle
  hay="$(printf '%s' "$3" | tr 'A-Z' 'a-z')"; needle="$(printf '%s' "$2" | tr 'A-Z' 'a-z')"
  case "$hay" in
    *"$needle"*) echo "PASS  $1" ;;
    *) echo "FAIL  $1 (no [$2] in [$(printf '%s' "$3" | head -c 200)])"; FAILED=1 ;;
  esac
}
lacks() {  # name, text that must NOT be in, text
  local hay needle
  hay="$(printf '%s' "$3" | tr 'A-Z' 'a-z')"; needle="$(printf '%s' "$2" | tr 'A-Z' 'a-z')"
  case "$hay" in
    *"$needle"*) echo "FAIL  $1 (found [$2])"; FAILED=1 ;;
    *) echo "PASS  $1" ;;
  esac
}
code() { curl -s -o /dev/null -m 15 -w '%{http_code}' "$@"; }

echo "Building and starting the stack ($PROJECT)..."
if ! "${C[@]}" up -d --build --wait; then
  echo "FAIL  the stack did not come up"; "${C[@]}" logs --tail 40; exit 1
fi

echo "--- the worker"
WLOG="$("${C[@]}" logs worker 2>&1)"
has "the worker started" "worker_started" "$WLOG"
lacks "the worker can use the private key" "github_app_not_usable" "$WLOG"

echo "--- dashboard"
check "GET / is 200" 200 "$(code $B/)"
curl -s -m 15 "$B/" > "$WORK/index.html"
has "index.html has the page root" 'id="root"' "$(cat "$WORK/index.html")"
check "a deep link falls back to the page" 200 "$(code $B/reviews/5)"
JS="$(grep -o '/assets/[^"]*\.js' "$WORK/index.html" | head -1)"
has "assets are cached for a year" "immutable" "$(curl -sI -m 15 "$B$JS")"
has "index.html is never cached" "no-cache" "$(curl -sI -m 15 "$B/")"
has "assets are compressed" "content-encoding" "$(curl -sI -m 15 -H 'Accept-Encoding: gzip' "$B$JS")"
HEAD="$(curl -sI -m 15 "$B/")"
for h in "Content-Security-Policy" "Strict-Transport-Security" "X-Frame-Options: DENY" "X-Content-Type-Options: nosniff" "Referrer-Policy"; do
  has "header $h" "$h" "$HEAD"
done
lacks "no Server header" $'\nserver:' "$HEAD"

echo "--- API through the entrance"
check "/api/v1/me without login is 401" 401 "$(code $B/api/v1/me)"
check "/healthz" 200 "$(code $B/healthz)"
check "/readyz" 200 "$(code $B/readyz)"
check "/docs through the entrance is not the API page" 0 "$(curl -s -m 15 $B/docs | grep -ci swagger)"
check "/docs inside the API is switched off" "404" "$("${C[@]}" exec -T api python -c "
import urllib.request, urllib.error
try: urllib.request.urlopen('http://localhost:8000/docs', timeout=3); print(200)
except urllib.error.HTTPError as e: print(e.code)" | tr -d '\r')"
check "logout without Origin is refused" 403 "$(code -X POST $B/api/v1/auth/logout)"
check "logout from another website is refused" 403 "$(code -X POST -H 'Origin: https://evil.example' $B/api/v1/auth/logout)"
check "logout from the dashboard's address works" 204 "$(code -X POST -H "Origin: $B" $B/api/v1/auth/logout)"
has "the dashboard's address may read answers" "Access-Control-Allow-Origin: $B" "$(curl -s -m 15 -o /dev/null -D - -H "Origin: $B" $B/api/v1/me)"
lacks "another website may not" "Access-Control-Allow-Origin" "$(curl -s -m 15 -o /dev/null -D - -H 'Origin: https://evil.example' $B/api/v1/me)"
check "the live feed needs a login" 401 "$(code $B/api/v1/reviews/stream)"

echo "--- webhook"
BODY='{"action":"opened","smoke":"run1"}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | sed 's/^.* //')"
hook() { curl -s -m 15 -X POST $B/webhooks/github -H "X-GitHub-Event: pull_request" -H "X-GitHub-Delivery: $1" -H "X-Hub-Signature-256: $2" -d "$BODY"; }
check "an unsigned webhook is refused" 401 "$(code -X POST $B/webhooks/github -H 'X-GitHub-Event: pull_request' -H 'X-GitHub-Delivery: u1' -d "$BODY")"
has "a signed webhook is queued" '"queued"' "$(hook smoke-1 "$SIG")"
has "the same body again is a duplicate" '"duplicate"' "$(hook smoke-2 "$SIG")"
LOG=""; for _ in $(seq 1 20); do sleep 2; LOG="$("${C[@]}" logs --tail 30 worker 2>&1)"; case "$LOG" in *job_done*) break ;; esac; done
has "the worker took the job" "job_done" "$LOG"

echo "--- who can see what"
check "the API runs as a normal user" appuser "$("${C[@]}" exec -T api id -un | tr -d '\r')"
check "the API has no secret files" 0 "$("${C[@]}" exec -T api sh -c 'ls /run/secrets 2>/dev/null | wc -l' | tr -d '\r')"
has "the worker has the key file" github_app_key "$("${C[@]}" exec -T worker sh -c 'ls /run/secrets' | tr -d '\r')"
check "the API does not have the Anthropic key" False "$("${C[@]}" exec -T api python -c "import os; print(bool(os.environ.get('ANTHROPIC_API_KEY')))" | tr -d '\r')"
check "the worker does" True "$("${C[@]}" exec -T worker python -c "import os; print(bool(os.environ.get('ANTHROPIC_API_KEY')))" | tr -d '\r')"
PUBLISHERS="$("${C[@]}" ps --format '{{.Service}}={{.Publishers}}')"
has "the entrance publishes its ports" "web=[{0.0.0.0 80" "$PUBLISHERS"
# A published port shows an address (0.0.0.0 or ::) before the port numbers; an exposed-only port does not.
lacks "the API publishes no port" "api=[{0.0.0.0" "$PUBLISHERS"
lacks "postgres publishes no port" "postgres=[{0.0.0.0" "$PUBLISHERS"
lacks "the worker publishes no port" "worker=[{0.0.0.0" "$PUBLISHERS"

echo "--- database goes away and comes back"
"${C[@]}" stop postgres >/dev/null 2>&1; sleep 3
check "/readyz is 503 without the database" 503 "$(code $B/readyz)"
check "/healthz still answers" 200 "$(code $B/healthz)"
"${C[@]}" start postgres >/dev/null 2>&1
READY=000; for _ in $(seq 1 20); do sleep 2; READY="$(code $B/readyz)"; [ "$READY" = 200 ] && break; done
check "/readyz recovers by itself" 200 "$READY"

echo "--- backup and restore"
count() { "${C[@]}" exec -T postgres sh -c "psql -U \"\$POSTGRES_USER\" -d $1 -tAc \"select (select count(*) from webhook_events)||'/'||(select count(*) from jobs)||'/'||(select version_num from alembic_version)\"" | tr -d '\r'; }
BEFORE="$(count smoke)"
ENV_FILE="$WORK/smoke.env" COMPOSE_PROJECT="$PROJECT" BACKUP_DIR="$WORK/backups" ./deploy/backup.sh >/dev/null 2>&1
DUMP="$(ls -t "$WORK"/backups/*.sql.gz 2>/dev/null | head -1)"
check "a backup file was made" 1 "$([ -n "$DUMP" ] && echo 1 || echo 0)"
"${C[@]}" exec -T postgres sh -c 'createdb -U "$POSTGRES_USER" restore_test' >/dev/null 2>&1
gunzip -c "$DUMP" | "${C[@]}" exec -T postgres sh -c 'psql -q -U "$POSTGRES_USER" -d restore_test' >/dev/null 2>&1
check "the backup restores into an empty database with the same data" "$BEFORE" "$(count restore_test)"

echo
if [ "$FAILED" = 0 ]; then
  echo "SMOKE TEST PASSED"
else
  echo "SMOKE TEST FAILED. The last lines of every container:"
  "${C[@]}" logs --tail 60 2>&1
  echo "SMOKE TEST FAILED"
fi
exit "$FAILED"
