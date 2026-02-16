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
5. Build frontend bundle (served by FastAPI at `/`):
   - `make frontend-build`
6. Start app:
   - `make run`
7. Open:
   - `http://127.0.0.1:8000/`
   - legacy UI fallback: `http://127.0.0.1:8000/legacy`

## Vue Frontend

- The app serves the built Vue bundle from `frontend-vue/dist` at `/`.
- If the Vue bundle is missing, `/` falls back to the legacy static UI.
- The legacy UI is always available at `/legacy`.
- Migrated flow in this preview:
  - learner identity (`Create User`, `Load User by API key`, `Reset User`)
  - learner profile load/save (`age_band`, `ability_level`, `writing_fluency`, `cognitive_style`)
- Run it:
  - `make frontend-install`
  - `make frontend-dev`
  - open `http://127.0.0.1:5173/`
- Vite dev server proxies API calls to `http://127.0.0.1:8000` by default.
- To point at a different backend:
  - `cd frontend-vue && BACKEND_URL='http://127.0.0.1:8000' npm run dev`

## Identity Model

- Users are represented in DB (`users` table) with API keys.
- Register user:
  - `curl -X POST http://127.0.0.1:8000/auth/register -H "Content-Type: application/json" -d '{"display_name":"Alice"}'`
- Resolve current user from API key:
  - `curl http://127.0.0.1:8000/auth/me -H "x-api-key: <API_KEY>"`
- Learner endpoints require `x-api-key`:
  - `GET /subjects` (available subjects with unlock/completion status)
  - `POST /subjects` (create a user-defined subject)
    - body: `{"name":"Early Buddhism","parent_subject_name":"General Reasoning"}` (parent optional)
  - `POST /session/bootstrap`
    - optional body: `{"subject":"Algebra Foundations"}`
  - `GET /session/{session_id}/state`
  - `GET /profile?session_id={session_id}` (read learner profile for the active domain)
  - `PATCH /profile?session_id={session_id}` (update `age_band`, `ability_level`, `writing_fluency`, `cognitive_style`)
    - `cognitive_style` is a free-text brief (max 4000 chars)
  - `POST /submit`
  - `GET /events` (`api_key` query is supported for EventSource)
- The web UI stores API key in browser `localStorage` and provides explicit identity controls:
  - create a new user by display name
  - load an existing user by API key
  - reset current user identity/session
- Plus learner/session controls:
  - subject switching/creation/deletion + subject context editing
  - learner profile controls (age band, ability, writing fluency, cognitive style)
  - a live writing-target panel (`demand level`, response shape, rationale)
  - a persistent `I'm Stuck (Downshift)` action for immediate load reduction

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
- Rollout/tuning playbook: `docs/rollout_playbook.md`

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

## Admin Metrics

- Turn instrumentation summary endpoint:
  - `curl -H "x-admin-token: $ADMIN_TOKEN" "$APP_URL/admin/metrics/turns?since_hours=168"`
- Returns:
  - total turns and fatigue turns in the window
  - average learner/tutor response length (chars)
  - per-mode outcome and success-rate breakdown, including average retry count
- Segment metrics summary:
  - `make segment-metrics` (groups by `age_band` + `ability_level` snapshots)

## Key invariants

- One active turn per session.
- Bounded turn context.
- Foreground streams tutor response.
- Background handles mastery/retrieval updates.
- Input unlocks only on backend `READY` push.
- Each turn computes a deterministic writing-demand contract (`L1-L4`) from mode + learner profile + recent outcomes + fatigue.
- Tutor prompts surface an explicit `Expected response shape:` target and mode-specific task framing.
- Evaluator records rubric scores per turn (correctness, format adherence, completeness, structure, reasoning clarity, evidence use, confidence) and guardrail flags for low stamina.

## LLM Adapter

- Runtime uses a provider adapter in `app/llm.py`.
- `LLM_PROVIDER=openai` is the default and uses the OpenAI Chat Completions API (`OPENAI_API_KEY` required), with automatic fallback to stub on provider errors.
- `LLM_PROVIDER=stub` keeps deterministic local behavior.
- `LLM_PROVIDER=ollama` uses local Ollama for tutor generation/evaluation, with automatic fallback to stub on provider errors.
