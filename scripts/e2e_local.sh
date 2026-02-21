#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

DB_URL="${DATABASE_URL:-postgresql://postgres:postgres@localhost:5432/agentic_tutor}"
APP_HOST="${APP_HOST:-127.0.0.1}"
APP_PORT="${APP_PORT:-8000}"
APP_URL="${APP_URL:-http://${APP_HOST}:${APP_PORT}}"
LLM_PROVIDER="${LLM_PROVIDER:-stub}"
LLM_STRICT_FAILURES="${LLM_STRICT_FAILURES:-false}"
ADMIN_TOKEN="${ADMIN_TOKEN:-change-me}"
OPENAI_API_KEY="${OPENAI_API_KEY:-}"
OPENAI_BASE_URL="${OPENAI_BASE_URL:-https://api.openai.com/v1}"
OPENAI_MODEL="${OPENAI_MODEL:-gpt-4.1-mini}"
OPENAI_TIMEOUT_SECONDS="${OPENAI_TIMEOUT_SECONDS:-20}"

cleanup() {
  if [[ -n "${APP_PID:-}" ]]; then
    kill "$APP_PID" >/dev/null 2>&1 || true
    wait "$APP_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

if lsof -iTCP:"$APP_PORT" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
  echo "Port ${APP_PORT} is already in use. Set APP_PORT to a free port (for example APP_PORT=8010)."
  exit 1
fi

echo "[1/4] Starting Postgres container"
docker compose up -d postgres >/dev/null

echo "[2/4] Applying schema"
docker exec -i agentic_tutor_postgres psql -U postgres -d agentic_tutor < sql/001_init.sql >/dev/null

echo "[3/4] Starting app"
DATABASE_URL="$DB_URL" \
LLM_PROVIDER="$LLM_PROVIDER" \
LLM_STRICT_FAILURES="$LLM_STRICT_FAILURES" \
ADMIN_TOKEN="$ADMIN_TOKEN" \
OPENAI_API_KEY="$OPENAI_API_KEY" \
OPENAI_BASE_URL="$OPENAI_BASE_URL" \
OPENAI_MODEL="$OPENAI_MODEL" \
OPENAI_TIMEOUT_SECONDS="$OPENAI_TIMEOUT_SECONDS" \
.venv/bin/uvicorn app.main:app --host "$APP_HOST" --port "$APP_PORT" >/tmp/agentic_tutor_uvicorn.log 2>&1 &
APP_PID=$!

for _ in {1..40}; do
  if ! kill -0 "$APP_PID" >/dev/null 2>&1; then
    echo "App process exited before readiness check. Logs:"
    cat /tmp/agentic_tutor_uvicorn.log
    exit 1
  fi
  if curl -fsS "$APP_URL/" >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done

if ! curl -fsS "$APP_URL/" >/dev/null 2>&1; then
  echo "App did not become ready. Logs:"
  cat /tmp/agentic_tutor_uvicorn.log
  exit 1
fi

echo "[3.5/4] Checking admin health"
curl -fsS -H "x-admin-token: $ADMIN_TOKEN" "$APP_URL/admin/health" >/dev/null

echo "[4/4] Running smoke"
DATABASE_URL="$DB_URL" \
LLM_PROVIDER="$LLM_PROVIDER" \
LLM_STRICT_FAILURES="$LLM_STRICT_FAILURES" \
OPENAI_API_KEY="$OPENAI_API_KEY" \
OPENAI_BASE_URL="$OPENAI_BASE_URL" \
OPENAI_MODEL="$OPENAI_MODEL" \
OPENAI_TIMEOUT_SECONDS="$OPENAI_TIMEOUT_SECONDS" \
.venv/bin/python scripts/smoke_e2e.py --base-url "$APP_URL"

echo "E2E local flow passed"
