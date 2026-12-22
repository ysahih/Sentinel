#!/usr/bin/env bash
# End-to-end test of the n8n workflows (make n8n-e2e): Postgres and the pinned n8n in their own
# compose project, Sentinel with a scripted model on the host, a local sink as the chat webhook.
# Needs Docker and uv; no model, API key or external account. Leaves nothing running.
set -euo pipefail
cd "$(dirname "$0")/../.."

export COMPOSE_PROJECT_NAME=sentinel-n8n-e2e
export SENTINEL_DB_PORT="${E2E_DB_PORT:-5434}"
export N8N_PORT="${E2E_N8N_PORT:-5690}"
export E2E_PORT="${E2E_PORT:-8766}"
export E2E_SINK_PORT="${E2E_SINK_PORT:-8767}"
# n8n reaches the host through host.docker.internal; on Linux that is the bridge, not loopback.
host=127.0.0.1
if [ "$(uname -s)" = Linux ]; then host=0.0.0.0; fi
export E2E_HOST="$host" E2E_SINK_HOST="$host"

export N8N_WEBHOOK_URL="http://localhost:${N8N_PORT}/"
export N8N_SENTINEL_URL="http://host.docker.internal:${E2E_PORT}"
export N8N_SENTINEL_PUBLIC_URL="http://localhost:${E2E_PORT}"
export N8N_NOTIFY_CHANNEL=discord
export N8N_NOTIFY_WEBHOOK_URL="http://host.docker.internal:${E2E_SINK_PORT}/chat"
export N8N_APPROVAL_TIMEOUT_MINUTES=10
# Whatever a developer's .env says, nothing is sent to a real sheet, mailbox or chat.
export N8N_INCIDENT_SHEET_ID="" N8N_DIGEST_EMAIL_TO="" N8N_IMAP_USER="" N8N_SMTP_USER=""
export N8N_GOOGLE_CLIENT_ID="" N8N_GOOGLE_CLIENT_SECRET=""
export SENTINEL_DATABASE_URL="postgresql+asyncpg://sentinel:sentinel@localhost:${SENTINEL_DB_PORT}/sentinel"
export N8N_E2E_URL="http://localhost:${N8N_PORT}"
export E2E_SENTINEL_URL="http://127.0.0.1:${E2E_PORT}"

compose=(docker compose --profile automation)
log="$(mktemp -t sentinel-n8n-e2e.XXXXXX)"
server=""
cleanup() {
  status=$?
  if [ -n "$server" ]; then kill "$server" 2>/dev/null || true; fi
  if [ "$status" -ne 0 ]; then
    echo "--- Sentinel log"; tail -n 60 "$log"
    echo "--- n8n log"; "${compose[@]}" logs --tail 60 n8n || true
  fi
  "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -f "$log"
  exit "$status"
}
trap cleanup EXIT

uv run python -m integrations.n8n env
"${compose[@]}" up -d --wait db
uv run python -m tests.n8n_e2e.server >"$log" 2>&1 &
server=$!
"${compose[@]}" up -d --wait --no-deps n8n
for _ in $(seq 120); do
  if curl -fsS "${E2E_SENTINEL_URL}/health/ready" >/dev/null 2>&1; then break; fi
  kill -0 "$server" 2>/dev/null || { echo "Sentinel stopped"; exit 1; }
  sleep 1
done
curl -fsS "${E2E_SENTINEL_URL}/health/ready" >/dev/null
make --no-print-directory n8n-import
uv run pytest tests/n8n_e2e -v -p no:cacheprovider --no-cov "$@"
