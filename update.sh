#!/usr/bin/env bash
# TimeVent update on archi02 — run after a push to GitHub:
#
#   ./update.sh
#
# What it does, in order:
#   1. git pull --ff-only (refuses if the box checkout diverged)
#   2. pg_dump backup of the timevent DB into backups/ (keep newest 10)
#      — if the backup fails, the update aborts before touching anything
#   3. build a new image tagged timevent:<git-sha>
#   4. docker compose up -d (migrations run on container start)
#   5. wait for /healthz/ (readiness: app up AND DB answering)
#   6. on failure: show logs, roll back to the previous image, exit 1
#
# This script is for UPDATES: it assumes the shared Postgres container
# and the timevent database already exist (first deploy is manual,
# see README "Production deploy + update").
#
# Rollback caveat: rolling back restores the previous CODE image.
# If the new version ran a migration that changed data irreversibly,
# code rollback alone is not enough — restore the pre-update backup
# printed at the end (backups/timevent-...-pre-<sha>.sql.gz).

set -euo pipefail
cd "$(dirname "$0")"

COMPOSE="docker compose -f docker-compose.prod.yml"
APP_CONTAINER="timevent"
DB_CONTAINER="postgres"
DB_NAME="timevent"
DB_USER="timevent"
APP_URL="https://timevent.expertpath.id"

fail() { echo "ERROR: $*" >&2; exit 1; }

# --- Preconditions ---------------------------------------------------
[ -f .env ] || fail ".env not found — first deploy not done yet? See README."
docker inspect "$DB_CONTAINER" >/dev/null 2>&1 \
    || fail "database container '$DB_CONTAINER' not found — aborting."
[ "$(docker inspect -f '{{.State.Running}}' "$DB_CONTAINER")" = "true" ] \
    || fail "database container '$DB_CONTAINER' is not running — aborting."

# --- 1. Pull ---------------------------------------------------------
echo "==> git pull"
git pull --ff-only
SHA="$(git rev-parse --short HEAD)"
echo "==> deploying $SHA"

# --- 2. Backup (abort the update if this fails) ----------------------
mkdir -p backups
BACKUP="backups/timevent-$(date +%Y%m%d-%H%M%S)-pre-${SHA}.sql.gz"
echo "==> backing up database to $BACKUP"
if ! docker exec "$DB_CONTAINER" pg_dump -U "$DB_USER" "$DB_NAME" \
        | gzip > "$BACKUP"; then
    rm -f "$BACKUP"
    fail "pg_dump failed — update aborted, nothing changed."
fi
# Keep the newest 10 backups.
ls -1t backups/timevent-*.sql.gz 2>/dev/null | tail -n +11 \
    | while read -r old; do rm -f "$old"; done

# --- 3. Remember the currently running image for rollback ------------
PREV_IMAGE=""
if docker inspect "$APP_CONTAINER" >/dev/null 2>&1; then
    PREV_IMAGE="$(docker inspect -f '{{.Config.Image}}' "$APP_CONTAINER")"
    echo "$PREV_IMAGE" > .last-image
    echo "==> current image: $PREV_IMAGE"
fi

# --- 4. Build + start the new image ----------------------------------
echo "==> building timevent:$SHA"
IMAGE_TAG="$SHA" $COMPOSE build
echo "==> starting"
IMAGE_TAG="$SHA" $COMPOSE up -d

# --- 5. Wait for readiness -------------------------------------------
echo "==> waiting for /healthz/ ..."
healthy=0
for _ in $(seq 1 30); do
    if docker exec "$APP_CONTAINER" python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz/', timeout=3)" \
        >/dev/null 2>&1; then
        healthy=1
        break
    fi
    sleep 2
done

if [ "$healthy" = "1" ]; then
    echo "==> OK: $SHA is live at $APP_URL"
    echo "    backup: $BACKUP"
    exit 0
fi

# --- 6. Roll back -----------------------------------------------------
echo "ERROR: $SHA did not become healthy. Last log lines:" >&2
docker logs --tail 50 "$APP_CONTAINER" >&2 || true
if [ -n "$PREV_IMAGE" ]; then
    PREV_TAG="${PREV_IMAGE##*:}"
    echo "==> rolling back to $PREV_IMAGE" >&2
    IMAGE_TAG="$PREV_TAG" $COMPOSE up -d
    echo "    rolled back. Pre-update DB backup: $BACKUP" >&2
    echo "    NOTE: if $SHA ran an irreversible migration, restore" >&2
    echo "    that backup manually — code rollback may not suffice." >&2
else
    echo "    no previous image to roll back to." >&2
    echo "    Pre-update DB backup: $BACKUP" >&2
fi
exit 1
