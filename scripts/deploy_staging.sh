#!/usr/bin/env bash
# Deploy ApexVoice staging on an existing container host.
#
# Safe by construction: staging forces a $0 budget, the mock telephony provider
# and a rate-limited webhook, so it cannot place or bill a call even if a live
# number were pointed at it. Run this only on a host that already exists; it
# creates no infrastructure.
#
# Usage:
#   ./scripts/deploy_staging.sh              # build and start on this host
#   ./scripts/deploy_staging.sh --check      # verify a running deployment
#   ./scripts/deploy_staging.sh --env-file /etc/apexvoice.env
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="apexvoice"
IMAGE="${APP_NAME}:staging"
PORT="${APEX_PORT:-8100}"
DATA_VOLUME="${APEX_DATA_VOLUME:-apexvoice-data}"
ENV_FILE="${APEX_ENV_FILE:-/etc/apexvoice.env}"
HEALTH_PATH="/api/health"

die() { printf 'error: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

check_prerequisites() {
  command -v docker >/dev/null 2>&1 || die "docker is required"
  docker info >/dev/null 2>&1 || die "docker daemon is not reachable"
  [[ -f "$ENV_FILE" ]] || die "env file $ENV_FILE is missing (see .env.example)"
  local mode
  mode="$(stat -c '%a' "$ENV_FILE" 2>/dev/null || stat -f '%Lp' "$ENV_FILE")"
  [[ "$mode" == "600" || "$mode" == "400" ]] || die "$ENV_FILE must be mode 600, found $mode"
  # Refuse to start staging with live-calling switches on.
  if grep -qE '^RECEPTIONIST_ENABLED=(true|1|yes)' "$ENV_FILE"; then
    die "RECEPTIONIST_ENABLED must be false in $ENV_FILE for a staging deployment"
  fi
  if ! grep -qE '^APEX_ENVIRONMENT=staging' "$ENV_FILE"; then
    die "APEX_ENVIRONMENT must be staging in $ENV_FILE"
  fi
}

verify() {
  local base="${1:-http://127.0.0.1:$PORT}"
  say "Checking $base"
  local health
  health="$(curl -fsS --max-time 10 "$base$HEALTH_PATH")" || die "health endpoint unreachable"
  printf '%s' "$health" | python3 -c '
import json, sys
data = json.load(sys.stdin)
checks = {
    "staging": data.get("staging") is True,
    "mock provider": data.get("telephony_provider") == "mock",
    "live calls impossible": data.get("inbound_live_calls_possible") is False,
    "receptionist disabled": data.get("receptionist_enabled") is False,
    "outbound disabled": data.get("outbound_calling_enabled") is False,
    "durable storage": data.get("durable_storage_configured") is True,
}
for name, ok in checks.items():
    print(("  pass  " if ok else "  FAIL  ") + name)
if not all(checks.values()):
    sys.exit("deployment is not staging-safe")
print("  environment:", data.get("environment"))
print("  storage:", data.get("durable_storage_backend"))
'
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 \
    -X POST "$base/webhooks/signalwire/voice" -d 'CallSid=unsigned')"
  [[ "$code" == "403" ]] || die "an unsigned webhook must be rejected with 403, got $code"
  say "  pass  unsigned webhook rejected"
  say "Staging verification passed."
}

deploy() {
  check_prerequisites
  say "Building $IMAGE"
  docker build -t "$IMAGE" "$REPO_DIR"
  if docker ps -a --format '{{.Names}}' | grep -qx "$APP_NAME"; then
    say "Replacing existing container"
    docker rm -f "$APP_NAME" >/dev/null
  fi
  say "Starting $APP_NAME on 127.0.0.1:$PORT"
  docker run -d --name "$APP_NAME" \
    --restart unless-stopped \
    -p "127.0.0.1:$PORT:8000" \
    -v "$DATA_VOLUME:/data" \
    --env-file "$ENV_FILE" \
    "$IMAGE" >/dev/null
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 3 "http://127.0.0.1:$PORT$HEALTH_PATH" >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
  verify "http://127.0.0.1:$PORT"
}

case "${1:---deploy}" in
  --check) verify "${2:-http://127.0.0.1:$PORT}" ;;
  --env-file) ENV_FILE="$2"; deploy ;;
  --deploy|"") deploy ;;
  *) die "unknown option $1" ;;
esac
