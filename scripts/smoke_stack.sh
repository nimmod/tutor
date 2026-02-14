#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

APP_URL="${APP_URL:-http://127.0.0.1:8000}"
ADMIN_TOKEN="${ADMIN_TOKEN:-change-me}"

wait_http() {
  local url="$1"
  for _ in {1..80}; do
    if curl -fsS "$url" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.25
  done
  return 1
}

echo "[1/4] Starting compose stack"
docker compose up -d --build postgres api recover_worker >/dev/null

echo "[2/4] Waiting for API"
if ! wait_http "$APP_URL/"; then
  echo "API did not become ready"
  docker compose logs --no-color --tail=80 api
  exit 1
fi

echo "[3/4] Checking admin health"
HEALTH_JSON="$(curl -fsS -H "x-admin-token: $ADMIN_TOKEN" "$APP_URL/admin/health")"
echo "$HEALTH_JSON"
if ! echo "$HEALTH_JSON" | grep -q '"status":"ok"'; then
  echo "Admin health not OK"
  exit 1
fi

echo "[4/4] Running tutor smoke against stack"
.venv/bin/python scripts/smoke_e2e.py --base-url "$APP_URL"

echo "Stack smoke passed"
