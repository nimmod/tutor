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
     - `export LLM_STRICT_FAILURES='true'` (fail fast instead of fallback to stub)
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
- Lightweight human pipeline probe UI is available at:
  - `http://127.0.0.1:8000/?ui=probe`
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
- Live learner integration tests (requires `DATABASE_URL` and `LIVE_LEARNER_OPENAI_API_KEY` or `OPENAI_API_KEY`): `make test-live`
  - excludes manual canary tests by default (`-m "integration and llm_live and not canary"`)
  - emits JSONL report to `test_artifacts/live_llm_report.jsonl` (override with `LIVE_TEST_REPORT_PATH`)
  - optional gates: `LIVE_MAX_TURNS_TO_PROGRESSION`, `LIVE_MAX_SUBMIT_LATENCY_MS`, `LIVE_MAX_LEARNER_CALL_LATENCY_MS`
- Manual live canary (20-50 turns with pass/fail gates): `make test-live-canary`
  - required: `RUN_LIVE_LEARNER_CANARY=1` (set automatically by target)
  - tunables: `LIVE_CANARY_TURNS` (must be 20..50), `LIVE_CANARY_REPLAY_EVERY` (>=1)
  - enforced gates: objective progression (>=1 shift), mode transitions (>=2 distinct modes), strict replay checks, fatigue invariants, submit/learner latency caps
- Foundational runtime simulation tests (stub learner): `pytest -q tests/test_foundational_tutor_simulation.py::test_foundational_stub_learner_simulation_validates_submit_contract`
- Optional live learner simulation (calls OpenAI to impersonate a learner):
  - `export RUN_LIVE_LEARNER_TESTS=1`
  - `export LIVE_LEARNER_OPENAI_API_KEY='...'` (or reuse `OPENAI_API_KEY`)
  - optional: `export LIVE_LEARNER_OPENAI_MODEL='gpt-4.1-mini'`
  - run: `pytest -q -m llm_live tests/test_foundational_tutor_simulation.py::test_foundational_live_llm_learner_simulation_validates_submit_contract`
 - Live test workflow (manual + nightly): `.github/workflows/live_llm_tests.yml`
 - Rollout/tuning playbook: `docs/rollout_playbook.md`

### Manual Canary Runbook

- Run:
  - `DATABASE_URL=... LIVE_LEARNER_OPENAI_API_KEY=... LIVE_CANARY_TURNS=25 LIVE_CANARY_REPLAY_EVERY=5 make test-live-canary`
- Pass criteria:
  - pytest exit code is `0`
  - canary report row in `test_artifacts/live_llm_report.jsonl` shows:
    - `objective_shifts >= 1`
    - `len(distinct_modes) >= 2`
    - `replay_checks >= 1`
    - `max_submit_latency_ms <= LIVE_MAX_SUBMIT_LATENCY_MS`
    - `max_learner_call_latency_ms <= LIVE_MAX_LEARNER_CALL_LATENCY_MS`
- Fail handling:
  - if replay diagnostics appear, treat as deterministic/replay integrity regression
  - if latency gates fail, treat as runtime performance/SLO regression
  - if objective/mode gates fail, treat as tutor behavior regression

## Smoke Test

- With app running: `make smoke`
- Validates:
  - streamed tutor events + `EVALUATING` transition
  - background completion back to `READY`
  - version increment on learning turn
  - no mastery mutation on `"signal":"FATIGUE"` turn

## One-Command Local E2E

- `make e2e-local`
- optional port override if `8000` is already in use:
  - `APP_PORT=8010 make e2e-local`
- script now fails fast when target port is occupied, rather than silently checking a different running process.

## Release Hardening

- Full local hardening gate (requires `DATABASE_URL`):
  - `make release-hardening`
  - runs full pytest suite, then local E2E smoke (`scripts/e2e_local.sh`) on `APP_PORT=8010` by default.
- Compose/stack hardening gate:
  - `make release-hardening-stack`
  - runs stack startup, admin health, and tutor smoke (`scripts/smoke_stack.sh`).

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
- Set `LLM_STRICT_FAILURES=true` to disable fallback behavior and fail the request when provider calls fail.
