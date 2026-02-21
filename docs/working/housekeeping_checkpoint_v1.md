# Housekeeping Checkpoint v1

Date: 2026-02-21
Owner: Codex
Scope: execute housekeeping plan (tests, cleanup, docs/CI alignment, governance sanity, release readiness)

## 1) Test Matrix Results

- `make test` (unit/API): PASS
  - Result: `213 passed, 1 skipped, 48 deselected`
- `make test-integration` (DB integration): PASS
  - Result: `44 passed, 4 skipped, 214 deselected`
- `make test-live` (non-canary live): PASS
  - Result: `3 passed, 259 deselected`
- Manual canary (live, 25 turns): PASS
  - Command: `DATABASE_URL=... RUN_LIVE_LEARNER_TESTS=1 RUN_LIVE_LEARNER_CANARY=1 LIVE_TEST_REPORT_PATH=test_artifacts/live_llm_report.jsonl pytest -q tests/test_integration_db.py::test_e2e_live_learner_canary_20_to_50_turns_with_gates`
  - Result: `1 passed`
  - Metrics row (`test_artifacts/live_llm_report.jsonl`):
    - `turns`: 25
    - `objective_shifts`: 6
    - `distinct_modes`: ["check", "practice", "reflect"]
    - `fatigue_turns`: 2
    - `replay_checks`: 5
    - `max_submit_latency_ms`: 424 (gate 8000)
    - `max_learner_call_latency_ms`: 5091 (gate 12000)

## 2) Cleanup and Hygiene

Applied:
- `.gitignore` updated to ignore generated local artifacts:
  - `test_artifacts/`
  - `.playwright-cli/`
- `test_artifacts/live_llm_report.jsonl` reset and re-generated with fresh canary run data.

## 3) Docs and CI Boundary Alignment

Applied:
- `README.md` corrected to reference existing workflow:
  - `.github/workflows/live_llm_tests.yml` (manual + nightly)
- `README.md` now includes a manual canary runbook with pass/fail interpretation.
- `live_llm_tests.yml` explicitly pins canary off in CI context:
  - `RUN_LIVE_LEARNER_CANARY: "0"`

Boundary status:
- canary remains manual-only (`make test-live-canary`)
- default live target excludes canary (`integration and llm_live and not canary`)

## 4) Governance Compliance Sweep (agent_latitude_governance_v0)

Quick findings:
- No new deterministic policy rules were introduced in this housekeeping pass.
- Runtime fix maintained agent boundary intent:
  - canonical projection is primary for navigator arbitration
  - heuristic snapshot is fallback only when event-prefix reconstruction is unavailable (harness/non-DB contexts)
- No narrowing of protected agent decision surfaces was introduced.

Conclusion: No governance violations observed in this pass.

## 5) Known Risks

- In non-DB/mocked test harnesses, arbitration can use heuristic fallback; this is intentional for harness compatibility but should remain non-primary.
- Live report output is local and ignored by git; if historical trend data is needed, move to artifact retention in CI or a metrics sink.

## 6) Next Priority (recommended)

- Implement a small CI lane for deterministic replay conformance (non-live) that fails on replay diagnostics regressions, independent of live LLM availability.
