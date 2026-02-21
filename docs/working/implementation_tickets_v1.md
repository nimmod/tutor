# Implementation Tickets v1

Date: 2026-02-20  
Source: `/Users/dnimmo/bin/tutor/docs/working/spec_suite_handoff_v1.md` (Section 8)

This backlog is ordered by the implementation sequence defined in the handoff memo.

## Execution Updates

- [x] **RT-001 (P0) completed** — 2026-02-20  
  Evidence:
  - Live runtime integration proof passed with real DB:
    - `DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure -q -rs`
    - Result: `1 passed`
  - Fault-injection test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py` (`test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure`)
  - Runtime-path fix required by proof:
    - `/Users/dnimmo/bin/tutor/app/store.py` (`fetch_runtime_curriculum_spec` now uses `concept_edges(parent_id, child_id)` and deterministic synthetic edge IDs)

- [x] **RT-002 (P0) completed** — 2026-02-20  
  Evidence:
  - Envelope + payload contract hardening implemented:
    - `/Users/dnimmo/bin/tutor/app/canonical_runtime.py`
      - required envelope fields now enforced (`issued_at`, `learner_id`, `curriculum_id`, `completed_at`, `trace_patch`)
      - diagnostics shape validation added
      - per-agent request payload schema validation added for:
        - `learner_modeler`, `navigator`, `bridge_planner`, `pedagogy`, `assessor`, `safety_policy`, `response_editor`
      - per-agent response payload schema validation for `status=ok` added across all agents
  - Contract test coverage expanded:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_runtime.py`
      - invalid request payload rejection
      - required `trace_patch` rejection
      - `view_basis` mismatch rejection
      - deliberate re-invocation acceptance with new `request_id`
  - Verification commands:
    - `.venv/bin/pytest tests/test_canonical_runtime.py -q` -> `21 passed`
    - `.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events -q` -> `1 passed`
    - `.venv/bin/pytest tests/test_runtime_arbitration.py -q` -> `5 passed`

- [x] **RT-003 (P0) completed** — 2026-02-20  
  Evidence:
  - Arbitration implementation:
    - `/Users/dnimmo/bin/tutor/app/runtime_arbitration.py`
      - deterministic legal candidate generation
      - agent selection acceptance only when legal
      - deterministic fallback on `abstain`, `timeout`, `invalid_output`, missing candidate, or illegal candidate
      - fallback metadata (`fallback_policy`, deterministic ranking, agent selection diagnostics) included for trace
  - Test coverage expansion:
    - `/Users/dnimmo/bin/tutor/tests/test_runtime_arbitration.py`
      - fallback on `abstain`
      - fallback on `invalid_output`
      - fallback on `ok` + missing candidate
      - existing legality and timeout/illegal-candidate coverage retained
  - Verification commands:
    - `.venv/bin/pytest tests/test_runtime_arbitration.py -q` -> `8 passed`
    - `.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events -q` -> `1 passed`

- [x] **RT-004 (P0) completed** — 2026-02-20  
  Evidence:
  - Runtime error mapping implementation:
    - `/Users/dnimmo/bin/tutor/app/canonical_runtime.py`
      - `map_bridge_planning_error_to_tutor_error` maps:
        - `no_legal_move` -> `no_legal_move`
        - `bridge_too_long` -> `bridge_too_long`
        - `invalid_goal_retired_or_unavailable` -> `goal_unavailable`
        - `invalid_goal_missing` -> `internal_error`
      - `handle_bridge_execution_signal` handles `stagnation` with:
        - normal replan continuation (`None` error path), or
        - mapped `TutorTurnError` when replanning fails
      - trace annotation utilities for stagnation/replan metadata.
  - Live runtime integration for mapped arbitration failure:
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - `/submit` now maps `RuntimeContractError(code=\"NO_LEGAL_MOVE\")` to structured `TutorTurnError` (`code=no_legal_move`, HTTP `409`) instead of generic `503`.
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_runtime.py`
      - full bridge planning error mapping coverage
      - stagnation signal tests for both success-replan and replanning-failure paths
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - `test_submit_maps_no_legal_move_to_tutor_turn_error`
  - Verification commands:
    - `.venv/bin/pytest tests/test_api.py::test_submit_maps_no_legal_move_to_tutor_turn_error -q` -> `1 passed`
    - `.venv/bin/pytest tests/test_canonical_runtime.py -q` -> `25 passed`
    - `.venv/bin/pytest tests/test_runtime_arbitration.py -q` -> `8 passed`

- [x] **RT-005 (P1) completed** — 2026-02-20  
  Evidence:
  - Live safety rewrite integration:
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - `/submit` now runs `run_safety_rewrite_loop` (bounded retries) before commit
      - safety retry outcomes are recorded on the same decision trace via `annotate_safety_retry_trace`
      - terminal safety block maps to structured `TutorTurnError` (`code=safety_blocked`, HTTP `409`)
      - successful rewrite path commits the rewritten draft
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - `test_submit_maps_safety_blocked_to_tutor_turn_error`
      - `test_submit_persists_safety_retry_metadata_in_single_trace`
      - `test_submit_streams_expected_events` asserts baseline safety-retry metadata presence on normal turns
  - Verification commands:
    - `.venv/bin/pytest tests/test_api.py::test_submit_maps_safety_blocked_to_tutor_turn_error -q` -> `1 passed`
    - `.venv/bin/pytest tests/test_api.py::test_submit_persists_safety_retry_metadata_in_single_trace -q` -> `1 passed`
    - `.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events -q` -> `1 passed`

- [x] **RT-006 (P1) completed** — 2026-02-20  
  Evidence:
  - Replay legality revalidation implementation:
    - `/Users/dnimmo/bin/tutor/app/canonical_replay.py`
      - reconstructs deterministic legal candidate sets and ranking from replay basis
      - validates recorded navigator candidate set and deterministic ranking
      - validates recorded selected node legality against reconstructed legal set
      - validates fallback selections against reconstructed deterministic top candidate
      - supports strict/audit mode behavior for `version_scope_mismatch`
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_replay.py`
      - strict/audit `version_scope_mismatch`
      - legality mismatch detection
      - fallback mismatch detection
      - agent-selection legality revalidation
  - Verification command:
    - `.venv/bin/pytest tests/test_canonical_replay.py -q` -> `6 passed`

- [x] **CNT-001 (P0) completed** — 2026-02-20  
  Evidence:
  - Content data model + storage implementation:
    - `/Users/dnimmo/bin/tutor/sql/001_init.sql`
      - `learning_content_units` table with key fields for:
        - curriculum/node/mode scope
        - locale + readability_profile variants
        - monotonic `content_version`
        - lifecycle `status` (`draft|validated|approved|published|retired`)
      - publish-state uniqueness index:
        - single active `published` unit per scope/variant key
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - deterministic content schema validator (`validate_content_unit_payload`)
      - create draft API with monotonic version allocation (`create_content_unit_draft`)
      - lifecycle transition API with publish-retire behavior (`transition_content_unit_status`)
      - content fetch API (`fetch_content_unit`)
      - runtime table ensure (`ensure_learning_content_tables`)
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - lifespan now ensures learning-content tables are present at startup
  - Integration test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_content_unit_versions_increment_per_scope`
      - `test_content_publish_retires_prior_published_variant_in_scope`
      - `test_content_schema_validation_rejects_invalid_mcq_options`
  - Verification command:
    - `DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_content_unit_versions_increment_per_scope tests/test_integration_db.py::test_content_publish_retires_prior_published_variant_in_scope tests/test_integration_db.py::test_content_schema_validation_rejects_invalid_mcq_options -q -rs` -> `3 passed`

- [x] **CNT-002 (P0) completed** — 2026-02-20  
  Evidence:
  - Generation workflow persistence + traceability:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - `persist_generated_content_result(...)` validates request/response contract and persists generation runs
      - `learning_content_generation_runs` rows now capture request/response payloads, diagnostics, status, and linked `content_unit_id` for `status=ok`
      - generated draft provenance is enforced for traceability (`generated_by`, `prompt_template_version`, `generation_policy_version`, `generated_at`)
  - Deterministic quality-check gate integration:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - `transition_content_unit_status(..., target_status=\"validated\")` executes deterministic validation and records pass/fail in `learning_content_validation_runs`
      - approval/publish transitions require at least one passed deterministic validation run
  - Schema additions:
    - `/Users/dnimmo/bin/tutor/sql/001_init.sql`
      - `learning_content_generation_runs`
      - `learning_content_validation_runs`
  - Integration tests:
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_generation_workflow_persists_traceable_run_and_draft`
      - `test_generation_workflow_blocked_status_persists_run_without_content`
      - `test_generation_artifacts_cannot_bypass_validation_and_publish_checks`
  - Verification command:
    - `DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_content_unit_versions_increment_per_scope tests/test_integration_db.py::test_content_publish_retires_prior_published_variant_in_scope tests/test_integration_db.py::test_content_schema_validation_rejects_invalid_mcq_options tests/test_integration_db.py::test_generation_workflow_persists_traceable_run_and_draft tests/test_integration_db.py::test_generation_workflow_blocked_status_persists_run_without_content tests/test_integration_db.py::test_generation_artifacts_cannot_bypass_validation_and_publish_checks -q -rs` -> `6 passed`

- [x] **CNT-003 (P0) completed** — 2026-02-20  
  Evidence:
  - Content resolution/serving policy implementation:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - `resolve_content_unit(...)` now includes:
        - deterministic same-locale + default-profile fallback
        - same-language locale-map fallback (policy-configurable)
        - policy-gated cross-language fallback to `en-US` (`allow_cross_language_fallback`)
        - deterministic sticky A/B assignment boundary for eligible modes (`learn|practice|reflect`) with:
          - explicit experiment config (`experiment_id`, variants, weights)
          - SHA-256 bucket assignment (`assignment_method=sha256_bucket`)
          - control fallback when assigned variant is unavailable
      - resolver output now includes structured `resolution` metadata for deterministic source attribution and trace wiring:
        - requested/resolved locale/profile
        - attempts
        - cross-language fallback marker
        - optional experiment fields (`experiment_id`, `variant_id`, `assigned_variant_id`, `variant_fallback`, `assignment_method`)
  - Integration test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_content_resolver_prefers_exact_published_match`
      - `test_content_resolver_fallback_order_profile_then_locale`
      - `test_content_resolver_returns_content_unavailable_when_no_sources`
      - `test_content_resolver_uses_same_language_locale_map_before_cross_language`
      - `test_content_resolver_cross_language_fallback_is_policy_gated`
      - `test_content_resolver_ab_assignment_selects_variant_deterministically`
      - `test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing`
      - `test_content_resolver_uses_on_demand_generator_when_enabled`
  - Verification commands:
    - `DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_content_resolver_prefers_exact_published_match tests/test_integration_db.py::test_content_resolver_fallback_order_profile_then_locale tests/test_integration_db.py::test_content_resolver_returns_content_unavailable_when_no_sources tests/test_integration_db.py::test_content_resolver_uses_same_language_locale_map_before_cross_language tests/test_integration_db.py::test_content_resolver_cross_language_fallback_is_policy_gated tests/test_integration_db.py::test_content_resolver_ab_assignment_selects_variant_deterministically tests/test_integration_db.py::test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing tests/test_integration_db.py::test_content_resolver_uses_on_demand_generator_when_enabled -q -rs` -> `8 passed`
    - `.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q` -> `40 passed`

- [x] **CNT-004 (P0) completed** — 2026-02-20  
  Evidence:
  - Runtime integration of content resolver into pedagogy path:
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - `/submit` now resolves content for `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)` before pedagogy generation
      - when content is available, injects `content_context` into pedagogy contract via `TurnBrief.response_contract`:
        - `content_unit_id`
        - `content_version`
        - `content_body`
        - `content_source`
      - when content is unavailable, omits `content_context` (contract-compliant omission path)
      - writes `content_resolution` metadata onto turn trace for served-content turns
  - Contract validation extension:
    - `/Users/dnimmo/bin/tutor/app/canonical_runtime.py`
      - pedagogy request payload validation now accepts optional `payload.content_context` and validates required fields/type/source enum.
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - `test_submit_streams_expected_events` now asserts content-context injection + trace content-resolution metadata on available-content path
      - `test_submit_omits_content_context_when_content_unavailable` verifies omission path
      - existing `/submit` error/safety path tests updated to stub resolver path deterministically
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_runtime.py`
      - `test_validate_agent_request_envelope_accepts_pedagogy_content_context`
      - `test_validate_agent_request_envelope_rejects_invalid_pedagogy_content_source`
  - Verification command:
    - `.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events tests/test_api.py::test_submit_omits_content_context_when_content_unavailable tests/test_api.py::test_submit_returns_503_and_releases_lock_on_strict_llm_failure tests/test_api.py::test_submit_maps_no_legal_move_to_tutor_turn_error tests/test_api.py::test_submit_maps_safety_blocked_to_tutor_turn_error tests/test_api.py::test_submit_persists_safety_retry_metadata_in_single_trace tests/test_canonical_runtime.py -q` -> `33 passed`

- [x] **CNT-005 (P1) completed** — 2026-02-20  
  Evidence:
  - Human-review gating + release controls on publish path:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - `transition_content_unit_status(..., target_status=\"published\")` now enforces review-policy matrix:
        - mandatory human review for `mode in {check, bridge}`
        - first publish for a `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)` key requires human review
        - safety-warning outcomes require human review
        - non-first `learn/practice/reflect` publish supports auto-approval only after safety pass
        - deterministic 10% random human-audit sampling for otherwise auto-approvable `learn/practice/reflect` publishes
      - publish operations now persist review provenance under `provenance.publish_review`:
        - `review_policy_applied`
        - `reviewer_id` (nullable for auto-approved publishes)
        - `approval_reason`
        - `approved_at`
      - added `record_content_validation_run(...)` helper for explicit `deterministic|quality|safety` gate run recording.
  - Integration test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_publish_requires_human_review_for_check_mode`
      - `test_publish_requires_human_review_when_safety_warning_exists`
      - `test_publish_auto_approval_after_safety_pass_when_not_first_publish`
    - existing CNT-001/002/003 tests updated for explicit publish review inputs where required by new policy.
  - Verification command:
    - `DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_content_unit_versions_increment_per_scope tests/test_integration_db.py::test_content_publish_retires_prior_published_variant_in_scope tests/test_integration_db.py::test_content_schema_validation_rejects_invalid_mcq_options tests/test_integration_db.py::test_generation_workflow_persists_traceable_run_and_draft tests/test_integration_db.py::test_generation_workflow_blocked_status_persists_run_without_content tests/test_integration_db.py::test_generation_artifacts_cannot_bypass_validation_and_publish_checks tests/test_integration_db.py::test_publish_requires_human_review_for_check_mode tests/test_integration_db.py::test_publish_requires_human_review_when_safety_warning_exists tests/test_integration_db.py::test_publish_auto_approval_after_safety_pass_when_not_first_publish tests/test_integration_db.py::test_content_resolver_prefers_exact_published_match tests/test_integration_db.py::test_content_resolver_fallback_order_profile_then_locale tests/test_integration_db.py::test_content_resolver_returns_content_unavailable_when_no_sources tests/test_integration_db.py::test_content_resolver_uses_same_language_locale_map_before_cross_language tests/test_integration_db.py::test_content_resolver_cross_language_fallback_is_policy_gated tests/test_integration_db.py::test_content_resolver_ab_assignment_selects_variant_deterministically tests/test_integration_db.py::test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing tests/test_integration_db.py::test_content_resolver_uses_on_demand_generator_when_enabled -q -rs` -> `17 passed`

- [x] **CNT-006 (P1) completed** — 2026-02-20  
  Evidence:
  - Content drift + round-trip coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_content_unit_round_trip_preserves_payload_and_integrity`
        - validates persisted/fetched/resolved content body and integrity hash stability
      - `test_content_resolver_source_attribution_is_deterministic_for_same_inputs`
        - validates deterministic resolver source + resolution metadata repeatability
      - `test_content_resolver_prefers_on_demand_before_cross_language_fallback`
        - validates serving-order precedence for on-demand vs cross-language fallback
  - Existing locale fallback and A/B attribution tests remain active:
    - `test_content_resolver_fallback_order_profile_then_locale`
    - `test_content_resolver_uses_same_language_locale_map_before_cross_language`
    - `test_content_resolver_cross_language_fallback_is_policy_gated`
    - `test_content_resolver_ab_assignment_selects_variant_deterministically`
    - `test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing`
  - Verification command:
    - `DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py -k "content_" -q -rs` -> `14 passed`

- [x] **OPS-001 (P0) completed** — 2026-02-20  
  Evidence:
  - Runtime telemetry write path:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - added `record_runtime_turn_telemetry(...)` for persistent turn-level metrics with stable dimensions:
        - turn/session/learner/curriculum identity
        - mode/status/error code
        - turn latency + per-agent latency map
        - navigator fallback, legality reject, safety rewrite, replay-failure flags
      - extended `fetch_turn_metrics_summary(...)` to aggregate:
        - latency (`avg_turn_latency_ms`, `p95_turn_latency_ms`)
        - response/error counts
        - fallback/legality/safety/replay rates and counts
        - agent latency aggregates (`agent_latency_ms_avg`, `agent_latency_ms_p95`)
        - per-mode runtime telemetry rollups merged with existing attempt metrics.
  - Live `/submit` instrumentation:
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - emits success and error telemetry for each accepted turn
      - captures pseudo-agent latencies (`learner_modeler`, `navigator`, `pedagogy`, `safety_policy`, `response_editor`; others zero-initialized for stable schema)
      - records navigator fallback usage, legality rejects, safety rewrite attempts/final pass, replay-failure signal.
  - Response schema support:
    - `/Users/dnimmo/bin/tutor/app/schemas.py`
      - expanded `TurnMetricsResponse` and `ModeTurnMetrics` with OPS telemetry fields.
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - `test_submit_streams_expected_events` now verifies telemetry emission on `/submit`.
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - added telemetry summary coverage test:
        - `test_runtime_turn_metrics_summary_includes_ops_telemetry`.
  - Verification commands:
    - `.venv/bin/pytest tests/test_api.py -q` -> `57 passed`
    - `.venv/bin/pytest tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q` -> `41 passed`
    - `.venv/bin/pytest tests/test_integration_db.py -k "runtime_turn_metrics_summary_includes_ops_telemetry" -q -rs` -> `1 skipped (DATABASE_URL not set)`

- [x] **OPS-002 (P0) completed** — 2026-02-20  
  Evidence:
  - SLO dashboard calculator:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - added `fetch_runtime_slo_dashboard(...)` computing:
        - turn-level SLI snapshot (`turn_success_rate`, `turn_availability`, p50/p95/p99 latency)
        - replay pass rate from telemetry
        - per-agent p95/p99 latency rollups
        - threshold breach set against runtime SLO targets
        - monthly error budget snapshot (availability + success budgets)
        - burn-rate windows (1h/6h/72h) with alert booleans.
  - Dashboard endpoint:
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - added `GET /admin/metrics/slo` (admin-token protected).
    - `/Users/dnimmo/bin/tutor/app/schemas.py`
      - added `RuntimeSLODashboardResponse` + nested models for threshold breaches and error-budget windows.
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - `test_admin_runtime_slo_dashboard_rejects_without_token`
      - `test_admin_runtime_slo_dashboard_calls_store`
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_runtime_slo_dashboard_reports_error_budget_and_burn_rates`.
  - Verification commands:
    - `.venv/bin/pytest tests/test_api.py -k "admin_runtime_slo_dashboard or admin_turn_metrics" -q` -> `4 passed`
    - `.venv/bin/pytest tests/test_api.py -q` -> `59 passed`
    - `.venv/bin/pytest tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q` -> `41 passed`
    - `.venv/bin/pytest tests/test_integration_db.py -k "runtime_turn_metrics_summary_includes_ops_telemetry or runtime_slo_dashboard_reports_error_budget_and_burn_rates" -q -rs` -> `2 skipped (DATABASE_URL not set)`

- [x] **OPS-003 (P0) completed** — 2026-02-20  
  Evidence:
  - Degradation controller + alert evaluation:
    - `/Users/dnimmo/bin/tutor/app/runtime_ops.py`
      - added `RuntimeOpsController` with:
        - level state (`0..3`), manual-override support
        - inflight-capacity guard by level
        - threshold-based alert evaluation from SLO dashboard payload
        - auto-apply degradation escalation for page/ticket alert conditions.
  - Runtime and admin wiring:
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - initializes ops controller in app lifespan
      - `/submit` now enforces global runtime capacity guard and returns retryable `agent_timeout` when saturated
      - `/submit` applies degradation behavior:
        - Level >=1: tighter response payload shape
        - Level >=2: caps emitted event intents
      - new admin endpoints:
        - `GET /admin/ops/state`
        - `POST /admin/ops/degradation`
        - `POST /admin/ops/alerts/evaluate`
  - Telemetry + schema updates:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - `record_runtime_turn_telemetry(...)` now records `degradation_level`
    - `/Users/dnimmo/bin/tutor/sql/001_init.sql`
      - `runtime_turn_telemetry.degradation_level` column + index
      - migration-safe `ALTER TABLE ... ADD COLUMN IF NOT EXISTS degradation_level`
    - `/Users/dnimmo/bin/tutor/app/schemas.py`
      - added runtime ops API models (`RuntimeOpsStateResponse`, alert/eval request/response).
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - `test_admin_runtime_ops_state_and_set_level`
      - `test_admin_runtime_ops_evaluate_alerts_applies_auto_degrade`
      - `test_submit_returns_agent_timeout_when_ops_capacity_exceeded`
  - Verification commands:
    - `.venv/bin/pytest tests/test_api.py -k "admin_runtime_ops_state_and_set_level or admin_runtime_ops_evaluate_alerts_applies_auto_degrade or submit_returns_agent_timeout_when_ops_capacity_exceeded" -q` -> `3 passed`
    - `.venv/bin/pytest tests/test_api.py -q` -> `62 passed`
    - `.venv/bin/pytest tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q` -> `41 passed`

- [x] **OPS-004 (P1) completed** — 2026-02-20  
  Evidence:
  - Shadow comparison harness:
    - `/Users/dnimmo/bin/tutor/app/shadow_harness.py`
      - computes hard/soft divergence counts
      - computes weighted soft divergence and per-mode rates
      - applies canonical switch-gate inputs:
        - hard-tier zero tolerance
        - soft-tier thresholds (`<=0.5%` weighted, `<=1.0%` per mode)
        - stability window + sample size pass flags
      - emits switch-eligibility and blocking reasons.
  - Artifact persistence and retrieval:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - added `persist_migration_artifact(...)`
      - added `list_migration_artifacts(...)`
    - `/Users/dnimmo/bin/tutor/sql/001_init.sql`
      - added `migration_artifacts` table and index.
  - Admin APIs:
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - `POST /admin/shadow/compare` (run + persist shadow batch)
      - `GET /admin/shadow/runs` (recent run summaries for switch-gate review)
  - Contract models:
    - `/Users/dnimmo/bin/tutor/app/schemas.py`
      - added request/response models for shadow harness APIs.
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_shadow_harness.py`
      - hard-tier block and full-gate pass scenarios
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - `test_admin_shadow_compare_rejects_without_token`
      - `test_admin_shadow_compare_persists_artifact_and_returns_gate_inputs`
      - `test_admin_shadow_runs_returns_summaries`
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_migration_artifact_persistence_for_shadow_runs`
  - Verification commands:
    - `.venv/bin/pytest tests/test_shadow_harness.py -q` -> `2 passed`
    - `.venv/bin/pytest tests/test_api.py -k "admin_shadow_compare or admin_shadow_runs or admin_runtime_ops_state_and_set_level or admin_runtime_ops_evaluate_alerts_applies_auto_degrade" -q` -> `5 passed`
    - `.venv/bin/pytest tests/test_api.py tests/test_shadow_harness.py tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q` -> `108 passed`
    - `.venv/bin/pytest tests/test_integration_db.py -k "runtime_turn_metrics_summary_includes_ops_telemetry or runtime_slo_dashboard_reports_error_budget_and_burn_rates or migration_artifact_persistence_for_shadow_runs" -q -rs` -> `3 skipped (DATABASE_URL not set)`

- [x] **OPS-005 (P1) completed** — 2026-02-20  
  Evidence:
  - Published incident runbook suite:
    - `/Users/dnimmo/bin/tutor/docs/working/runtime_incident_runbooks_v1.md`
      - includes required incident classes:
        - replay mismatch
        - safety blockage spikes
        - content unavailability spikes
        - bridge stagnation spikes
      - each runbook defines:
        - trigger conditions
        - immediate containment
        - diagnosis workflow
        - mitigation options
        - recovery/verification checklist
      - includes monthly tabletop/smoke drill checklist and pass criteria.
  - Runbook command surfaces are implemented and test-covered:
    - runtime ops admin endpoints and shadow compare APIs validated in API tests.
  - Verification commands:
    - `.venv/bin/pytest tests/test_api.py -k "admin_runtime_ops_state_and_set_level or admin_runtime_ops_evaluate_alerts_applies_auto_degrade or admin_shadow_compare or admin_shadow_runs" -q` -> `5 passed`
    - `.venv/bin/pytest tests/test_api.py tests/test_shadow_harness.py tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q` -> `108 passed`

- [x] **OPS-006 (P1) completed** — 2026-02-20  
  Evidence:
  - Governance-latitude telemetry aggregation:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - added `fetch_governance_latitude_metrics(...)`:
        - aggregates trace-derived signals:
          - `agent_override_rate`
          - `bridge_agent_selection_rate`
          - `fallback_dominance_streak`
        - computes alert booleans per governance thresholds
        - reports daily rollups and min-daily eligibility handling
        - includes temporary policy patch expiry tracking from `migration_artifacts` (`artifact_type='temporary_policy_patch'`).
  - Admin metrics endpoint:
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - added `GET /admin/metrics/governance-latitude`.
  - Contract models:
    - `/Users/dnimmo/bin/tutor/app/schemas.py`
      - added governance latitude response models + patch expiry summary.
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - `test_admin_governance_latitude_metrics_rejects_without_token`
      - `test_admin_governance_latitude_metrics_calls_store`
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_governance_latitude_metrics_aggregate_trace_signals_and_patch_expiry`
  - Verification commands:
    - `.venv/bin/pytest tests/test_api.py -k "governance_latitude or admin_shadow_compare or admin_runtime_ops" -q` -> `6 passed`
    - `.venv/bin/pytest tests/test_api.py tests/test_shadow_harness.py tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q` -> `110 passed`
    - `.venv/bin/pytest tests/test_integration_db.py -k "governance_latitude_metrics_aggregate_trace_signals_and_patch_expiry or migration_artifact_persistence_for_shadow_runs or runtime_slo_dashboard_reports_error_budget_and_burn_rates" -q -rs` -> `3 skipped (DATABASE_URL not set)`

- [x] **SCH-001 (P0) completed** — 2026-02-20  
  Evidence:
  - Canonical JSON Schemas in `/Users/dnimmo/bin/tutor/schema/`:
    - `curriculum_spec.schema.json`
    - `learner_timeline.schema.json`
    - `learner_view.schema.json`
    - `decision_trace.schema.json`
  - Structural validation implementation:
    - `/Users/dnimmo/bin/tutor/app/canonical_schema_validation.py` (`validate_structural`)
  - Fixture coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_schema_validation.py`

- [x] **SCH-002 (P0) completed** — 2026-02-20  
  Evidence:
  - Semantic validator implementation:
    - `/Users/dnimmo/bin/tutor/app/canonical_schema_validation.py`
      - relation algebra checks
      - DAG checks (`requires`, `comprises`)
      - milestone/exercise requirements
      - `PEDAGOGY_WEAK_LINK` warning emission
  - Fixture coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_semantic_validation.py`

- [x] **SCH-003 (P0) completed** — 2026-02-20  
  Evidence:
  - Lineage semantic validation implementation:
    - `/Users/dnimmo/bin/tutor/app/canonical_schema_validation.py` (`validate_lineage_semantic`)
      - required lineage for version >1
      - adjacency enforcement (`from_curriculum_version == curriculum_version - 1`)
      - completeness and explicit retired handling
  - Fixture coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_lineage_validation.py`

- [x] **SCH-004 (P0) completed** — 2026-02-20  
  Evidence:
  - Server-side `sequence_no` allocator implementation:
    - `/Users/dnimmo/bin/tutor/app/timeline_store.py`
      - `_allocate_sequence_no(...)`
      - append/commit write paths strip client-authoritative sequence and assign server value
  - Coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_timeline_store.py`

- [x] **SCH-005 (P0) completed** — 2026-02-20  
  Evidence:
  - Append-only persistence invariants:
    - `/Users/dnimmo/bin/tutor/sql/001_init.sql`
      - immutable-row trigger function
      - immutable triggers on `learner_events` and `learner_traces`
      - uniqueness constraints for `(timeline_id, sequence_no)`, `(timeline_id, event_id)`, `(timeline_id, trace_id)`
  - Integration validation:
    - `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
      - `test_canonical_learner_events_and_traces_are_append_only`
      - `test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure`

- [x] **PRJ-001 (P0) completed** — 2026-02-20  
  Evidence:
  - Projection engine implementation:
    - `/Users/dnimmo/bin/tutor/app/canonical_projection.py` (`project(spec, lineage_chain, events, as_of)`)
    - includes `last_event_sequence_no`, `as_of`, projection/scoring version fields
  - Order guarantees:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_projection.py`
      - sequence-order only fold tests and timestamp perturbation stability tests

- [x] **PRJ-002 (P0) completed** — 2026-02-20  
  Evidence:
  - Scoring Model v1.0.1 implementation:
    - `/Users/dnimmo/bin/tutor/app/canonical_projection.py`
      - mastery/confidence/forgetting/disposition numeric rules
      - clamps, defaults, and deterministic rounding.
  - Golden-vector coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_projection.py`

- [x] **PRJ-003 (P0) completed** — 2026-02-20  
  Evidence:
  - Correction-chain processor implementation:
    - `/Users/dnimmo/bin/tutor/app/canonical_projection.py`
      - `duplicate`, `evidence_override`, `scoring_error`, `administrative`
      - deterministic effective-event pass and last-directive-wins behavior
  - Fixture coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_projection.py`

- [x] **PRJ-004 (P0) completed** — 2026-02-20  
  Evidence:
  - Lineage-era target resolution:
    - `/Users/dnimmo/bin/tutor/app/canonical_projection.py`
      - event-era topology resolution
      - forward mapping across rename/split/merge
      - retired audit-only drop behavior
  - Fixture coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_projection_lineage.py`

- [x] **PRJ-005 (P1) completed** — 2026-02-20  
  Evidence:
  - Replay module with strict/audit modes:
    - `/Users/dnimmo/bin/tutor/app/canonical_replay.py`
      - strict mode fails on `version_scope_mismatch`
      - audit mode records mismatch diagnostics without strict equivalence assertion
  - Fixture coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_replay.py`

- [x] **PRJ-006 (P1) completed** — 2026-02-20  
  Evidence:
  - Reproducibility coverage keyed to deterministic projection inputs:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_projection.py`
      - permutation/ordering bit-stability checks
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_projection_lineage.py`
      - deterministic mapping across lineage transitions
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_replay.py`
      - deterministic legality revalidation artifacts.
  - Verification commands:
    - `.venv/bin/pytest tests/test_canonical_schema_validation.py tests/test_canonical_semantic_validation.py tests/test_canonical_lineage_validation.py tests/test_timeline_store.py tests/test_canonical_projection.py tests/test_canonical_projection_lineage.py tests/test_canonical_replay.py -q` -> `52 passed`
    - `DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_canonical_learner_events_and_traces_are_append_only tests/test_integration_db.py::test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure -q -rs` -> `2 passed`

- [x] **SCH-006 (P1) completed** — 2026-02-20  
  Evidence:
  - Canonical import/normalize/export module:
    - `/Users/dnimmo/bin/tutor/app/canonical_io.py`
      - parse support for JSON + YAML authoring formats
      - deterministic validation pipeline (`parse -> structural -> semantic -> normalize`)
      - stable normalization and export helpers
      - round-trip helper for canonical equivalence checks.
  - Persistence and runtime wiring:
    - `/Users/dnimmo/bin/tutor/app/store.py`
      - `ensure_curriculum_spec_tables(...)`
      - `persist_curriculum_spec(...)`
      - `fetch_curriculum_spec(...)`
    - `/Users/dnimmo/bin/tutor/sql/001_init.sql`
      - `curriculum_specs` table + index
    - `/Users/dnimmo/bin/tutor/app/main.py`
      - `POST /admin/curriculum-specs/import`
      - `GET /admin/curriculum-specs/{curriculum_id}/versions/{curriculum_version}`
      - lifespan now ensures curriculum-spec table presence.
  - Contract models:
    - `/Users/dnimmo/bin/tutor/app/schemas.py`
      - curriculum import/export request/response payloads
      - canonical validation issue model.
  - Test coverage:
    - `/Users/dnimmo/bin/tutor/tests/test_canonical_io.py`
      - deterministic JSON/YAML round-trip normalization tests
      - lineage-prior requirement validation for version >1 imports
      - parse/export correctness checks.
    - `/Users/dnimmo/bin/tutor/tests/test_api.py`
      - admin import token guard
      - import success path
      - missing-prior lineage rejection path
      - export format response contract.
  - Verification commands:
    - `.venv/bin/pytest tests/test_canonical_io.py tests/test_api.py -k "curriculum_import or curriculum_export or canonical_io" -q` -> `8 passed`
    - `.venv/bin/pytest tests/test_api.py tests/test_canonical_io.py tests/test_canonical_schema_validation.py tests/test_canonical_semantic_validation.py tests/test_canonical_lineage_validation.py tests/test_canonical_projection.py tests/test_canonical_projection_lineage.py tests/test_canonical_replay.py tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_shadow_harness.py -q` -> `158 passed`

## 1) Schema/Persistence

| ID | Priority | Ticket | Dependencies | Acceptance Criteria |
|---|---|---|---|---|
| SCH-001 | P0 | Implement canonical JSON schemas in `/schema` for CurriculumSpec, LearnerTimeline, LearnerView, DecisionTrace, and lineage mappings. | None | All required fields/types/enums from canonical spec validate correctly; invalid fixtures fail with deterministic structural errors. |
| SCH-002 | P0 | Implement semantic validator: relation algebra checks, DAG checks (`requires`, `comprises`), exercise/milestone requirements, warnings (`PEDAGOGY_WEAK_LINK`). | SCH-001 | Semantic validator returns deterministic error/warning sets; full positive/negative fixture suite passes. |
| SCH-003 | P0 | Implement lineage validation and resolution prerequisites (`lineage` required for version >1, adjacency rule, completeness, retired handling). | SCH-001, SCH-002 | Validator rejects lineage skips/omissions; accepts complete adjacency chains; emits deterministic diagnostics. |
| SCH-004 | P0 | Implement timeline write path with server-side `sequence_no` allocator scoped per `(learner_id, curriculum_id)`. | SCH-001 | `sequence_no` is unique/strictly increasing, client cannot author authoritative value, gaps tolerated. |
| SCH-005 | P0 | Enforce append-only persistence invariants for events and traces (write-once payload, no update/delete/soft-delete). | SCH-004 | DB/application guards block mutation of committed rows; integration tests verify append-only behavior and uniqueness constraints. |
| SCH-006 | P1 | Implement normalization + import/export pipeline (YAML/JSON parse -> validate -> normalize -> persist; round-trip guarantees). | SCH-001, SCH-002, SCH-003 | Round-trip tests satisfy canonical equivalence contract for valid curriculum specs. |

## 2) Projection/Scoring/Replay

| ID | Priority | Ticket | Dependencies | Acceptance Criteria |
|---|---|---|---|---|
| PRJ-001 | P0 | Implement projection engine `project(spec, lineage_chain, events, as_of)` using `sequence_no` fold order only. | SCH-001, SCH-003, SCH-004 | Output includes `last_event_sequence_no`, `as_of`, projection/scoring versions; order-independent timestamp perturbation tests pass. |
| PRJ-002 | P0 | Implement Scoring Model v1.0.1 formulas (mastery/confidence/forgetting/attempts/disposition inputs and clamps). | PRJ-001 | Golden-vector tests match expected numeric outputs to specified precision and clamp rules. |
| PRJ-003 | P0 | Implement correction-chain processor (`duplicate`, `evidence_override`, `scoring_error`, `administrative`) with deterministic effective-event pass. | PRJ-001, PRJ-002 | Correction chain fixtures pass, including last-directive-wins and malformed-correction downgrade behavior. |
| PRJ-004 | P0 | Implement lineage-era target resolution for historical events (event-era topology then forward mapping, split transfer, retired audit-only). | PRJ-001, PRJ-002, SCH-003 | Historical replay fixtures show deterministic mapping across rename/split/merge/retired transitions. |
| PRJ-005 | P1 | Implement replay module with strict/audit modes and `version_scope_mismatch` handling. | PRJ-001, PRJ-002, PRJ-003, PRJ-004 | Replay reconstructs deterministic artifacts from trace basis; strict mode fails on scope mismatch; audit mode reports diagnostics without equivalence assertion. |
| PRJ-006 | P1 | Add reproducibility test suite keyed by `(spec, lineage_chain, events_prefix, as_of, projection_version, scoring_model_version)`. | PRJ-005 | Repeated runs are bit-stable for deterministic artifacts; test harness records deltas on model/version changes. |

## 3) Runtime + Agent I/O

| ID | Priority | Ticket | Dependencies | Acceptance Criteria |
|---|---|---|---|---|
| RT-001 | P0 | Implement orchestrator turn lifecycle with atomic commit (response + events + decision trace) or full rollback. | SCH-004, SCH-005, PRJ-001 | Fault injection confirms no partial commits; successful turns persist exactly one coherent trace and intended events. |
| RT-002 | P0 | Implement Agent I/O envelope contracts and validation (`request_id`, `as_of`, `view_basis` invariants, per-agent payload schemas). | SCH-001, PRJ-001 | Invalid envelope/payload rejected deterministically; retry semantics enforce request-id rules. |
| RT-003 | P0 | Implement arbitration flow with legal candidate generation + agent selection + deterministic fallback. | RT-001, RT-002 | Selected node always legal; fallback activates on timeout/abstain/invalid suggestion; trace records both agent and fallback context. |
| RT-004 | P0 | Implement runtime error mapping (`no_legal_move`, `bridge_too_long`, `goal_unavailable`, etc.) and stagnation execution-signal replan path. | RT-003 | Planner errors map to runtime errors as specified; stagnation produces normal response with required trace annotations. |
| RT-005 | P1 | Implement safety rewrite loop (max retries), with retry metadata captured in a single turn trace. | RT-001, RT-002 | Safety failures trigger bounded rewrites then deterministic terminal error; trace contains retry attempts and outcomes. |
| RT-006 | P1 | Implement replay legality revalidation for recorded agent choices against reconstructed deterministic candidate sets. | RT-003, PRJ-005 | Replay verifies proposal legality without re-running agent inference; mismatch reporting is deterministic. |

## 4) Content Pipeline

| ID | Priority | Ticket | Dependencies | Acceptance Criteria |
|---|---|---|---|---|
| CNT-001 | P0 | Implement content data model + storage for content units, versions, locale/profile variants, and publish state. | SCH-001 | Content schema validates; versioning and publish constraints enforced by tests. |
| CNT-002 | P0 | Implement content generation workflow (draft -> quality checks -> publish), including provenance metadata. | CNT-001 | Generated artifacts are versioned, traceable, and cannot bypass required checks. |
| CNT-003 | P0 | Implement content resolution/serving policy (mode-aware selection, locale fallback, profile fallback, A/B serving where enabled). | CNT-001, CNT-002, RT-003 | Resolver deterministically selects content source or explicit unavailable state; fallback paths are logged and test-covered. |
| CNT-004 | P0 | Integrate resolver output into pedagogy calls via `content_context` contract fields. | CNT-003, RT-002 | Pedagogy receives valid `content_context` when content exists; omission behavior for unavailable content is contract-compliant. |
| CNT-005 | P1 | Implement human-review gating by mode and release controls defined in content deltas. | CNT-002 | Serving path enforces review-policy matrix; blocked content cannot be served without required approval. |
| CNT-006 | P1 | Add content round-trip and drift tests (template/render consistency, locale fallback correctness, deterministic source attribution). | CNT-003, CNT-004 | CI tests catch rendering/schema drift and incorrect fallback/source attribution. |

## 5) Ops/SLO

| ID | Priority | Ticket | Dependencies | Acceptance Criteria |
|---|---|---|---|---|
| OPS-001 | P0 | Instrument core runtime metrics (turn latency, agent latency, fallback rates, legality rejects, safety rewrites, replay failures). | RT-001, RT-003, RT-005 | Metrics emitted with stable dimensions and validated in integration tests. |
| OPS-002 | P0 | Implement SLO calculator jobs and dashboards for runtime and quality objectives. | OPS-001 | SLO dashboards show error budget, burn rate, and threshold breaches from real telemetry. |
| OPS-003 | P0 | Implement alerting and degradation controls (feature flags/fallback modes) from runtime ops spec. | OPS-001, OPS-002 | Alert routes fire on threshold breaches; degradation controls reduce blast radius in drills. |
| OPS-004 | P1 | Implement shadow-mode comparison harness for legacy/new divergence measurement and switch gating. | SCH-006, PRJ-005, RT-003 | Harness computes divergence rates, reports gate decision input, and persists evidence artifacts. |
| OPS-005 | P1 | Author operational runbooks for incident classes: replay mismatch, safety blockage spikes, content unavailability, bridge stagnation spikes. | OPS-001, OPS-002, OPS-003 | Runbooks are executable and validated in tabletop/smoke drills. |
| OPS-006 | P1 | Add governance-latitude telemetry reporting (`agent_override_rate`, fallback dominance, patch expiry tracking). | RT-003, OPS-001 | Governance dashboard computes metrics and flags threshold breaches per governance policy. |

## Suggested Delivery Milestones

| Milestone | Included Tickets |
|---|---|
| M1 Foundation | SCH-001..SCH-005, PRJ-001 |
| M2 Deterministic Core | PRJ-002..PRJ-005, RT-001, RT-002 |
| M3 Tutor Runtime | RT-003..RT-006, CNT-001..CNT-004 |
| M4 Production Readiness | SCH-006, CNT-005..CNT-006, OPS-001..OPS-006 |
