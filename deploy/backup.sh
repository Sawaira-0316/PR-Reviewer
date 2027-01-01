#!/usr/bin/env bash
# A compressed copy of the database, and removal of copies older than 14 days.
#
#   ./deploy/backup.sh                     from the repository folder, on the server
#   0 3 * * *  cd /opt/pr-reviewer && ./deploy/backup.sh     (daily at 03:00, in crontab)
#
# Restore with the steps in docs/deploy.md ("Backups"). A backup you have never restored is a hope,
# not a backup: try it once on a spare machine.
set -euo pipefail

COMPOSE=(docker compose -f deploy/docker-compose.prod.yml --env-file "${ENV_FILE:-.env.prod}" -p "${COMPOSE_PROJECT:-pr-reviewer}")
DIR="${BACKUP_DIR:-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"

mkdir -p "$DIR"
FILE="$DIR/pr-reviewer-$(date +%Y-%m-%d-%H%M).sql.gz"
# The user and database names come from the container's own environment, so no password is typed here.
"${COMPOSE[@]}" exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner' | gzip > "$FILE"

# A dump that is nearly empty means something went wrong.
if [ "$(stat -c %s "$FILE" 2>/dev/null || stat -f %z "$FILE")" -lt 1000 ]; then
  echo "Backup looks too small: $FILE" >&2
  rm -f "$FILE"
  exit 1
fi
find "$DIR" -name 'pr-reviewer-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
echo "Saved $FILE"
