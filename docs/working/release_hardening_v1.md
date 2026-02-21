# Release Hardening v1

Date: 2026-02-20  
Scope: pre-release verification and blocker remediation for `/Users/dnimmo/bin/tutor`

## Gates Run

1. Full automated test suite (unit + integration)
2. Local E2E flow (`scripts/e2e_local.sh`)
3. Compose stack smoke (`scripts/smoke_stack.sh`)
4. Container build (`docker compose build api`)

## Results

### 1) Full test suite

Command:

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/python -m pytest -q
```

Result:
- pass (`251 passed`)

### 2) Local E2E

Command:

```bash
APP_HOST='127.0.0.1' APP_PORT='8010' APP_URL='http://127.0.0.1:8010' DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' LLM_PROVIDER='stub' LLM_STRICT_FAILURES='false' ADMIN_TOKEN='integration-admin' ./scripts/e2e_local.sh
```

Result:
- pass (`E2E local flow passed`)

### 3) Stack smoke

Command:

```bash
ADMIN_TOKEN='change-me' LLM_PROVIDER='stub' LLM_STRICT_FAILURES='false' APP_URL='http://127.0.0.1:8000' ./scripts/smoke_stack.sh
```

Result:
- pass (`Stack smoke passed`)

### 4) API container build

Command:

```bash
docker compose build api
```

Result:
- pass (`api Built`)

## Blockers Found and Fixed

### Blocker A: missing seeded subject

- Symptom:
  - integration failure: `Unknown subject: Foundational Buddhist concepts`
- Fix:
  - added `Foundational Buddhist concepts` seed rows to `/Users/dnimmo/bin/tutor/sql/001_init.sql`
    - subject catalog seed
    - seed concepts
    - seed edges

### Blocker B: JSONB payload decode regression in store helpers

- Symptom:
  - `ValueError: dictionary update sequence element #0 has length 1; 2 is required`
  - affected migration artifact and governance telemetry paths.
- Fix:
  - replaced unsafe `dict(row["payload"] or {})` with `_as_dict(row["payload"])` in:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - `fetch_curriculum_spec`
      - `persist_curriculum_spec`
      - `persist_migration_artifact`
      - `list_migration_artifacts`
      - `fetch_governance_latitude_metrics`

### Blocker C: local E2E script could false-pass readiness on wrong process

- Symptom:
  - if port `8000` already occupied, script could hit an unrelated process and fail later at health check.
- Fix:
  - `/Users/dnimmo/bin/tutor/scripts/e2e_local.sh`
    - adds configurable `APP_HOST` / `APP_PORT`
    - preflight port-in-use guard
    - process-alive readiness check.

## Repeatable Commands

Use the new make targets:

```bash
make release-hardening
make release-hardening-stack
```

