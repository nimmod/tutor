# Agentic Tutor V0

Deterministic FastAPI implementation of the V0 handoff docs.

## Run

1. Create virtualenv + install:
   - `make venv`
   - `make install`
2. Start local Postgres (Docker):
   - `make db-up`
3. Set `DATABASE_URL` (Postgres DSN):
   - `export DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor'`
   - `export ADMIN_TOKEN='change-me'`
   - optional LLM provider config:
     - `export LLM_PROVIDER='openai'` (default)
     - `export LLM_PROVIDER='stub'`
     - `export OPENAI_API_KEY='...'`
     - `export OPENAI_MODEL='gpt-4.1-mini'`
     - `export LLM_PROVIDER='ollama'`
     - `export OLLAMA_BASE_URL='http://127.0.0.1:11434'`
     - `export OLLAMA_MODEL='llama3.1:8b'`
4. Apply schema:
   - `make db-init`
5. Start app:
   - `make run`
6. Open:
   - `http://127.0.0.1:8000/`

## Identity Model

- Users are represented in DB (`users` table) with API keys.
- Register user:
  - `curl -X POST http://127.0.0.1:8000/auth/register -H "Content-Type: application/json" -d '{"display_name":"Alice"}'`
- Learner endpoints require `x-api-key`:
  - `GET /subjects` (available subjects with unlock/completion status)
  - `POST /subjects` (create a user-defined subject)
    - body: `{"name":"Early Buddhism","parent_subject_name":"General Reasoning"}` (parent optional)
  - `POST /session/bootstrap`
    - optional body: `{"subject":"Algebra Foundations"}`
  - `GET /session/{session_id}/state`
  - `POST /submit`
  - `GET /events` (`api_key` query is supported for EventSource)
- The web UI auto-registers once, stores API key in browser `localStorage`, and lets you switch subjects from a dropdown.

## Docker Stack

- Build and run Postgres + API + recovery worker:
  - `make stack-up`
- Stop all services:
  - `make stack-down`
- API URL when using stack: `http://127.0.0.1:8000/`
- Full stack verification:
  - `make stack-smoke`

## Test

- Unit/API tests (default): `make test`
- DB integration tests (requires `DATABASE_URL` + Postgres): `make test-integration`
- CI workflow runs both suites on push/PR: `.github/workflows/ci.yml`

## Smoke Test

- With app running: `make smoke`
- Validates:
  - streamed tutor events + `EVALUATING` transition
  - background completion back to `READY`
  - version increment on learning turn
  - no mastery mutation on `"signal":"FATIGUE"` turn

## One-Command Local E2E

- `make e2e-local`

## Recovery Utility

- Recover stale `EVALUATING` sessions:
  - `make recover`
  - custom threshold: `.venv/bin/python scripts/recover_sessions.py --older-than-seconds 300`
- Recover via admin API (server running):
  - `make recover-api` (uses `ADMIN_TOKEN` and `APP_URL`)
  - direct call: `curl -X POST "$APP_URL/admin/recover" -H "x-admin-token: $ADMIN_TOKEN" -H "Content-Type: application/json" -d '{"older_than_seconds":120}'`
- Run periodic recovery worker:
  - `make recover-watch`
  - one pass only: `.venv/bin/python scripts/recover_worker.py --once`

## Admin Health

- Token-gated health endpoint:
  - `make health` (uses `APP_URL` and `ADMIN_TOKEN`)
  - direct call: `curl -H "x-admin-token: $ADMIN_TOKEN" "$APP_URL/admin/health"`

## Key invariants

- One active turn per session.
- Bounded turn context.
- Foreground streams tutor response.
- Background handles mastery/retrieval updates.
- Input unlocks only on backend `READY` push.

## LLM Adapter

- Runtime uses a provider adapter in `app/llm.py`.
- `LLM_PROVIDER=openai` is the default and uses the OpenAI Chat Completions API (`OPENAI_API_KEY` required), with automatic fallback to stub on provider errors.
- `LLM_PROVIDER=stub` keeps deterministic local behavior.
- `LLM_PROVIDER=ollama` uses local Ollama for tutor generation/evaluation, with automatic fallback to stub on provider errors.
