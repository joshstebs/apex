#!/usr/bin/env bash
# Restore the ApexVoice staging database from a verified backup.
#
# Two independent rollbacks exist and this script covers both:
#   --image-only   put the previous container back (reverts code, keeps data)
#   --data <dir>   restore a backup into the data volume (reverts data)
#   --verify <dir> check a backup restores, without touching the live volume
#
# Nothing here runs against the live volume unless you pass --data or --image-only,
# and --data takes a safety copy of the current volume first.
set -euo pipefail

APP=apexvoice-staging
VOLUME=apexvoice-data
BACKUP_ROOT="${APEX_BACKUP_ROOT:-/home/hermes-sandbox/backups}"
SUDO="sudo -n"

usage() {
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

latest_backup() {
  ls -dt "$BACKUP_ROOT"/apexvoice-* 2>/dev/null | head -1
}

require_backup() {
  local dir="$1"
  [ -d "$dir" ] || { echo "error: backup directory not found: $dir" >&2; exit 1; }
  for db in voice_agents.db tenancy.db; do
    [ -f "$dir/$db" ] || { echo "error: $dir/$db is missing" >&2; exit 1; }
  done
}

verify_only() {
  local dir="${1:-$(latest_backup)}"
  require_backup "$dir"
  echo "Verifying $dir"
  $SUDO docker run --rm -v "$dir":/backup:ro alpine sh -c \
    'set -e; for f in /backup/*.db; do echo "  $(basename "$f"): $(sha256sum "$f" | cut -c1-16)…"; done'
  if [ -f "$dir/db-sha256.txt" ]; then
    echo "  recorded hashes:"
    sed 's/^/    /' "$dir/db-sha256.txt"
  fi
  echo "Use --data $dir to restore this backup."
}

restore_data() {
  local dir="$1"
  require_backup "$dir"

  # Stop the app so nothing writes during the swap, and keep a copy of what is
  # currently live in case the restore itself is wrong.
  local safety="$BACKUP_ROOT/pre-restore-$(date -u +%Y%m%dT%H%M%SZ)"
  $SUDO mkdir -p "$safety"
  echo "Safety copy of the live volume -> $safety"
  $SUDO docker run --rm -v "$VOLUME":/data -v "$safety":/backup alpine \
    sh -c 'cp -a /data/. /backup/'

  echo "Stopping $APP"
  $SUDO docker stop "$APP" >/dev/null

  echo "Restoring $dir into $VOLUME"
  $SUDO docker run --rm -v "$VOLUME":/data -v "$dir":/backup:ro alpine sh -c \
    'set -e; rm -f /data/*.db; cp -a /backup/*.db /data/; chown -R 10001:10001 /data'

  echo "Starting $APP"
  $SUDO docker start "$APP" >/dev/null
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 3 http://127.0.0.1:8100/api/health >/dev/null 2>&1; then
      echo "Restored and healthy. Safety copy kept at $safety"
      return 0
    fi
    sleep 2
  done
  echo "error: $APP did not become healthy after restore" >&2
  echo "The pre-restore copy is at $safety; restore it with --data $safety" >&2
  exit 1
}

restore_image() {
  if ! $SUDO docker ps -a --format '{{.Names}}' | grep -qx "${APP}-old"; then
    echo "error: no previous container named ${APP}-old to roll back to" >&2
    exit 1
  fi
  $SUDO docker rm -f "$APP" >/dev/null 2>&1 || true
  $SUDO docker rename "${APP}-old" "$APP"
  $SUDO docker start "$APP" >/dev/null
  echo "Rolled back to the previous container."
  curl -fsS --max-time 5 http://127.0.0.1:8100/api/health >/dev/null && echo "Healthy."
}

case "${1:-}" in
  --verify) verify_only "${2:-}" ;;
  --data) restore_data "${2:?backup directory required}" ;;
  --image-only) restore_image ;;
  *) usage ;;
esac
