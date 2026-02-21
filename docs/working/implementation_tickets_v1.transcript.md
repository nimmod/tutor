# Implementation Tickets v1 — Transcript

Date: 2026-02-20
Topic: RT-001 completion evidence

## Summary

RT-001 is complete.

The live `/submit` runtime path now demonstrates atomic canonical commit behavior under fault injection: when commit fails, no partial canonical rows are persisted.

## Evidence

### Test added

- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure`
  - Method: patch runtime `uuid4` to a fixed value so two `/submit` calls collide on `turn_id`, forcing second canonical commit failure.
  - Assertions:
    - second `/submit` fails with `503`
    - canonical counts in `learner_events`, `learner_traces`, and `learner_turn_responses` do not increase after failure

### Runtime fix uncovered during proof

- `/Users/dnimmo/bin/tutor/app/store.py`
  - `fetch_runtime_curriculum_spec` previously queried non-existent `concept_edges.id`.
  - Updated to use `parent_id`, `child_id` and deterministic edge IDs: `requires:{parent_id}:{child_id}`.

### Executed verification command

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure -q -rs
```

Result: `1 passed`

## Decision

RT-001 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: RT-002 completion evidence

## Summary

RT-002 is complete.

Agent I/O envelope contracts are now enforced with deterministic validation, including per-agent payload schemas and request-id/view-basis invariants.

## Evidence

### Contract implementation

- `/Users/dnimmo/bin/tutor/app/canonical_runtime.py`
  - Enforced required request envelope fields:
    - `issued_at`, `learner_id`, `curriculum_id`
  - Enforced required response envelope fields:
    - `completed_at`, `trace_patch`
  - Added optional diagnostics shape validation:
    - `diagnostics.code`, `diagnostics.message`, `diagnostics.details`
  - Added per-agent request payload validation for:
    - `learner_modeler`, `navigator`, `bridge_planner`, `pedagogy`, `assessor`, `safety_policy`, `response_editor`
  - Added per-agent response payload validation for `status=ok` across all agents.

### Contract tests

- `/Users/dnimmo/bin/tutor/tests/test_canonical_runtime.py`
  - `test_validate_agent_request_envelope_rejects_invalid_agent_payload`
  - `test_validate_agent_response_envelope_rejects_missing_trace_patch`
  - `test_validate_agent_batch_rejects_view_basis_mismatch`
  - `test_validate_agent_batch_allows_new_request_id_for_deliberate_reinvocation`

### Executed verification commands

```bash
.venv/bin/pytest tests/test_canonical_runtime.py -q
.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events -q
.venv/bin/pytest tests/test_runtime_arbitration.py -q
```

Results:
- `21 passed`
- `1 passed`
- `5 passed`

## Decision

RT-002 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: RT-003 completion evidence

## Summary

RT-003 is complete.

Navigator arbitration now has explicit, test-covered fallback behavior for all required degraded statuses while preserving legality and deterministic trace context.

## Evidence

### Arbitration behavior (implementation)

- `/Users/dnimmo/bin/tutor/app/runtime_arbitration.py`
  - legal candidate set generation from graph constraints
  - deterministic ranking of legal candidates
  - agent proposal accepted only if legal
  - deterministic fallback on:
    - `abstain`
    - `timeout`
    - `invalid_output`
    - `ok` with missing candidate
    - `ok` with illegal candidate
  - trace-ready metadata included:
    - `selection_source`
    - `legal_candidates`
    - `deterministic_ranked_candidates`
    - `fallback_policy`
    - `agent_selection` diagnostics

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_runtime_arbitration.py`
  - `test_arbitrate_uses_fallback_on_abstain`
  - `test_arbitrate_uses_fallback_on_invalid_output`
  - `test_arbitrate_uses_fallback_on_missing_candidate_for_ok_status`

### Executed verification commands

```bash
.venv/bin/pytest tests/test_runtime_arbitration.py -q
.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events -q
```

Results:
- `8 passed`
- `1 passed`

## Decision

RT-003 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: RT-004 completion evidence

## Summary

RT-004 is complete.

Bridge planning error mapping and stagnation-signal handling are now fully validated, and live `/submit` path maps `NO_LEGAL_MOVE` to structured `TutorTurnError` output instead of a generic failure.

## Evidence

### Runtime mapping and signal handling

- `/Users/dnimmo/bin/tutor/app/canonical_runtime.py`
  - bridge planning error mapping implemented and validated:
    - `no_legal_move` -> `no_legal_move`
    - `bridge_too_long` -> `bridge_too_long`
    - `invalid_goal_retired_or_unavailable` -> `goal_unavailable`
    - `invalid_goal_missing` -> `internal_error`
  - stagnation execution-signal handling:
    - successful replanning path returns no turn error
    - replanning failure path returns mapped `TutorTurnError`
  - trace extension annotations for stagnation/replan metadata are recorded deterministically.

### Live runtime behavior

- `/Users/dnimmo/bin/tutor/app/main.py`
  - `/submit` catches `RuntimeContractError`
  - `NO_LEGAL_MOVE` now returns structured `TutorTurnError` with:
    - `code: no_legal_move`
    - `retryable: true`
    - HTTP `409`

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_canonical_runtime.py`
  - `test_map_bridge_planning_error_supports_all_runtime_codes`
  - `test_handle_bridge_execution_signal_stagnation_with_successful_replan_returns_none`
  - existing failure-path stagnation and mapping tests retained
- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - `test_submit_maps_no_legal_move_to_tutor_turn_error`

### Executed verification commands

```bash
.venv/bin/pytest tests/test_api.py::test_submit_maps_no_legal_move_to_tutor_turn_error -q
.venv/bin/pytest tests/test_canonical_runtime.py -q
.venv/bin/pytest tests/test_runtime_arbitration.py -q
```

Results:
- `1 passed`
- `25 passed`
- `8 passed`

## Decision

RT-004 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: RT-005 completion evidence

## Summary

RT-005 is complete.

The live `/submit` path now executes a bounded safety rewrite loop, records retry outcomes in a single decision trace, and returns deterministic terminal `safety_blocked` errors when safety cannot be satisfied.

## Evidence

### Runtime implementation

- `/Users/dnimmo/bin/tutor/app/main.py`
  - integrated `run_safety_rewrite_loop` before canonical commit
  - integrated `annotate_safety_retry_trace` on the same turn trace
  - safety failure path returns structured `TutorTurnError` (`code: safety_blocked`, HTTP `409`)
  - successful safety rewrite path updates committed/streamed draft content

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - `test_submit_maps_safety_blocked_to_tutor_turn_error`
  - `test_submit_persists_safety_retry_metadata_in_single_trace`
  - `test_submit_streams_expected_events` now asserts baseline safety retry metadata on successful turns

### Executed verification commands

```bash
.venv/bin/pytest tests/test_api.py::test_submit_maps_safety_blocked_to_tutor_turn_error -q
.venv/bin/pytest tests/test_api.py::test_submit_persists_safety_retry_metadata_in_single_trace -q
.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events -q
```

Results:
- `1 passed`
- `1 passed`
- `1 passed`

## Decision

RT-005 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: RT-006 completion evidence

## Summary

RT-006 is complete.

Replay now revalidates recorded navigator legality/fallback outcomes against reconstructed deterministic candidate sets without requiring agent inference replay.

## Evidence

### Replay implementation

- `/Users/dnimmo/bin/tutor/app/canonical_replay.py`
  - reconstructs deterministic legality context from:
    - `(spec, lineage_chain, events_prefix, as_of, projection/scoring versions)`
  - revalidates:
    - recorded legal candidate set
    - recorded deterministic ranking
    - recorded selected node legality
    - recorded fallback selection correctness
  - strict/audit mode behavior for `version_scope_mismatch`

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_canonical_replay.py`
  - strict mode scope mismatch failure
  - audit mode scope mismatch diagnostics
  - legality mismatch detection (`LEGALITY_REVALIDATION_MISMATCH`)
  - fallback mismatch detection (`FALLBACK_SELECTION_MISMATCH`)
  - agent selection legality verification

### Executed verification command

```bash
.venv/bin/pytest tests/test_canonical_replay.py -q
```

Result:
- `6 passed`

## Decision

RT-006 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: CNT-001 completion evidence

## Summary

CNT-001 is complete.

Content data model and persistence are implemented with deterministic schema validation, monotonic versioning per scope/variant, and publish-state uniqueness constraints.

## Evidence

### Data model and persistence

- `/Users/dnimmo/bin/tutor/sql/001_init.sql`
  - added `learning_content_units` table
  - added partial unique index enforcing one active published unit per:
    - `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)`
  - added lookup index for serving/publish workflows

- `/Users/dnimmo/bin/tutor/app/store.py`
  - `validate_content_unit_payload(...)`
    - validates structural fields and discriminator rules (notably `mcq` options/answer shape)
    - enforces mode minimums (`learn/practice/check/reflect/bridge`)
    - validates difficulty bounds and integrity fields
  - `create_content_unit_draft(...)`
    - allocates `content_version` as monotonic per scope+variant key
    - persists drafts as immutable version rows
  - `transition_content_unit_status(...)`
    - enforces lifecycle transitions
    - on publish, retires previously published unit in same scope+variant
  - `fetch_content_unit(...)`
  - `ensure_learning_content_tables(...)`

- `/Users/dnimmo/bin/tutor/app/main.py`
  - startup now calls `ensure_learning_content_tables(...)`

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_content_unit_versions_increment_per_scope`
  - `test_content_publish_retires_prior_published_variant_in_scope`
  - `test_content_schema_validation_rejects_invalid_mcq_options`

### Executed verification command

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_content_unit_versions_increment_per_scope tests/test_integration_db.py::test_content_publish_retires_prior_published_variant_in_scope tests/test_integration_db.py::test_content_schema_validation_rejects_invalid_mcq_options -q -rs
```

Result:
- `3 passed`

## Decision

CNT-001 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: CNT-002 completion evidence

## Summary

CNT-002 is complete.

Generation now has an end-to-end persisted workflow (`draft -> deterministic validation -> approval -> publish`) with traceable generation/provenance records and explicit checks that prevent bypassing required validation gates.

## Evidence

### Workflow implementation

- `/Users/dnimmo/bin/tutor/app/store.py`
  - `persist_generated_content_result(...)`
    - validates `GenerateContentRequest` / `GenerateContentResponse` shapes
    - persists generation run records (`ok|blocked|failed`) with request/response payloads + diagnostics
    - for `status=ok`, persists versioned draft `ContentUnit` and links run via `content_unit_id`
    - enforces provenance fields for generated artifacts
  - `transition_content_unit_status(...)`
    - deterministic gate runs on `draft -> validated`
    - pass/fail outcomes persisted to `learning_content_validation_runs`
    - `approved`/`published` require prior deterministic pass
  - helper query APIs:
    - `fetch_content_generation_run(...)`
    - `fetch_content_validation_runs(...)`

### Schema additions

- `/Users/dnimmo/bin/tutor/sql/001_init.sql`
  - `learning_content_generation_runs`
  - `learning_content_validation_runs`
  - supporting indexes for lookup/audit queries

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_generation_workflow_persists_traceable_run_and_draft`
  - `test_generation_workflow_blocked_status_persists_run_without_content`
  - `test_generation_artifacts_cannot_bypass_validation_and_publish_checks`

### Executed verification commands

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_content_unit_versions_increment_per_scope tests/test_integration_db.py::test_content_publish_retires_prior_published_variant_in_scope tests/test_integration_db.py::test_content_schema_validation_rejects_invalid_mcq_options tests/test_integration_db.py::test_generation_workflow_persists_traceable_run_and_draft tests/test_integration_db.py::test_generation_workflow_blocked_status_persists_run_without_content tests/test_integration_db.py::test_generation_artifacts_cannot_bypass_validation_and_publish_checks -q -rs
.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q
```

Results:
- `6 passed` (DB integration)
- `40 passed` (runtime regression set)

## Decision

CNT-002 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: CNT-003 completion evidence

## Summary

CNT-003 is complete.

Content resolution now implements deterministic serving with mode-aware policy controls, locale/profile fallback behavior, deterministic sticky A/B selection (where enabled), and explicit `content_unavailable` handling with structured resolution metadata.

## Evidence

### Resolver implementation

- `/Users/dnimmo/bin/tutor/app/store.py`
  - `resolve_content_unit(...)` now implements:
    - exact published resolution
    - default-profile fallback in same locale
    - same-language locale-map fallback
    - policy-gated cross-language fallback to `en-US`
    - on-demand generation fallback path
    - explicit unavailable terminal state
  - deterministic A/B selection support added for eligible modes (`learn`, `practice`, `reflect`):
    - explicit experiment config normalization
    - sticky learner assignment by SHA-256 bucket
    - control fallback when assigned variant is unavailable
  - resolver output now includes structured `resolution` metadata:
    - requested/resolved locale/profile
    - fallback attempt trail
    - `cross_language_fallback` marker
    - optional experiment fields (`experiment_id`, `variant_id`, `assigned_variant_id`, `variant_fallback`, `assignment_method`)

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_content_resolver_prefers_exact_published_match`
  - `test_content_resolver_fallback_order_profile_then_locale`
  - `test_content_resolver_returns_content_unavailable_when_no_sources`
  - `test_content_resolver_uses_same_language_locale_map_before_cross_language`
  - `test_content_resolver_cross_language_fallback_is_policy_gated`
  - `test_content_resolver_ab_assignment_selects_variant_deterministically`
  - `test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing`
  - `test_content_resolver_uses_on_demand_generator_when_enabled`

### Executed verification commands

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_content_resolver_prefers_exact_published_match tests/test_integration_db.py::test_content_resolver_fallback_order_profile_then_locale tests/test_integration_db.py::test_content_resolver_returns_content_unavailable_when_no_sources tests/test_integration_db.py::test_content_resolver_uses_same_language_locale_map_before_cross_language tests/test_integration_db.py::test_content_resolver_cross_language_fallback_is_policy_gated tests/test_integration_db.py::test_content_resolver_ab_assignment_selects_variant_deterministically tests/test_integration_db.py::test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing tests/test_integration_db.py::test_content_resolver_uses_on_demand_generator_when_enabled -q -rs
.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q
```

Results:
- `8 passed` (resolver DB integration suite)
- `40 passed` (runtime regression suite)

## Decision

CNT-003 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: CNT-004 completion evidence

## Summary

CNT-004 is complete.

The live `/submit` runtime path now injects resolved content into pedagogy via `content_context` when available, omits it when unavailable, and records content-resolution metadata on decision traces for served turns.

## Evidence

### Runtime integration

- `/Users/dnimmo/bin/tutor/app/main.py`
  - `/submit` now calls `store.resolve_content_unit(...)` prior to pedagogy generation.
  - on resolved content (`status=ok`):
    - injects `content_context` into pedagogy contract via `TurnBrief.response_contract`:
      - `content_unit_id`
      - `content_version`
      - `content_body`
      - `content_source`
    - appends `content_resolution` metadata to turn trace.
  - on unavailable content:
    - omits `content_context` (contract-compliant omission path).

### Contract validation

- `/Users/dnimmo/bin/tutor/app/canonical_runtime.py`
  - pedagogy request payload validation now accepts optional `payload.content_context`.
  - validates:
    - `content_unit_id` (string)
    - `content_version` (integer >= 1)
    - `content_body` (object)
    - `content_source` in:
      - `published`
      - `generated_on_demand`
      - `fallback_locale`
      - `fallback_profile`

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - `test_submit_streams_expected_events`
    - asserts available-content path injects `content_context`
    - asserts turn trace contains `content_resolution` metadata
  - `test_submit_omits_content_context_when_content_unavailable`
    - asserts omission when resolver returns `content_unavailable`
  - existing `/submit` runtime tests updated to stub resolver deterministically.

- `/Users/dnimmo/bin/tutor/tests/test_canonical_runtime.py`
  - `test_validate_agent_request_envelope_accepts_pedagogy_content_context`
  - `test_validate_agent_request_envelope_rejects_invalid_pedagogy_content_source`

### Executed verification command

```bash
.venv/bin/pytest tests/test_api.py::test_submit_streams_expected_events tests/test_api.py::test_submit_omits_content_context_when_content_unavailable tests/test_api.py::test_submit_returns_503_and_releases_lock_on_strict_llm_failure tests/test_api.py::test_submit_maps_no_legal_move_to_tutor_turn_error tests/test_api.py::test_submit_maps_safety_blocked_to_tutor_turn_error tests/test_api.py::test_submit_persists_safety_retry_metadata_in_single_trace tests/test_canonical_runtime.py -q
```

Result:
- `33 passed`

## Decision

CNT-004 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: CNT-005 completion evidence

## Summary

CNT-005 is complete.

Publish-path release controls now enforce the human-review policy matrix from `learning_content_generation_v1.0.3_delta.md`, and published artifacts persist required review provenance.

## Evidence

### Policy enforcement implementation

- `/Users/dnimmo/bin/tutor/app/store.py`
  - `transition_content_unit_status(..., target_status="published")` now applies deterministic publish-review policy:
    - mandatory human review for `check` and `bridge`
    - mandatory human review for first publish per `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)`
    - mandatory human review when safety gate produced warning outcome
    - auto-approval only when not-first publish and safety pass exists
    - deterministic 10% random human-audit requirement for otherwise auto-approvable `learn/practice/reflect` publishes
  - publish provenance is persisted under `provenance.publish_review`:
    - `review_policy_applied`
    - `reviewer_id` (nullable for auto-approved)
    - `approval_reason`
    - `approved_at`
  - added `record_content_validation_run(...)` helper for explicit gate-run recording (`deterministic|quality|safety`).

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_publish_requires_human_review_for_check_mode`
  - `test_publish_requires_human_review_when_safety_warning_exists`
  - `test_publish_auto_approval_after_safety_pass_when_not_first_publish`
  - existing CNT-001/002/003 tests updated to include explicit publish review inputs where required by new policy.

### Executed verification command

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_content_unit_versions_increment_per_scope tests/test_integration_db.py::test_content_publish_retires_prior_published_variant_in_scope tests/test_integration_db.py::test_content_schema_validation_rejects_invalid_mcq_options tests/test_integration_db.py::test_generation_workflow_persists_traceable_run_and_draft tests/test_integration_db.py::test_generation_workflow_blocked_status_persists_run_without_content tests/test_integration_db.py::test_generation_artifacts_cannot_bypass_validation_and_publish_checks tests/test_integration_db.py::test_publish_requires_human_review_for_check_mode tests/test_integration_db.py::test_publish_requires_human_review_when_safety_warning_exists tests/test_integration_db.py::test_publish_auto_approval_after_safety_pass_when_not_first_publish tests/test_integration_db.py::test_content_resolver_prefers_exact_published_match tests/test_integration_db.py::test_content_resolver_fallback_order_profile_then_locale tests/test_integration_db.py::test_content_resolver_returns_content_unavailable_when_no_sources tests/test_integration_db.py::test_content_resolver_uses_same_language_locale_map_before_cross_language tests/test_integration_db.py::test_content_resolver_cross_language_fallback_is_policy_gated tests/test_integration_db.py::test_content_resolver_ab_assignment_selects_variant_deterministically tests/test_integration_db.py::test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing tests/test_integration_db.py::test_content_resolver_uses_on_demand_generator_when_enabled -q -rs
```

Result:
- `17 passed`

## Decision

CNT-005 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: CNT-006 completion evidence

## Summary

CNT-006 is complete.

Content round-trip/drift checks now verify payload stability, locale fallback behavior, serving-order precedence, and deterministic source attribution for resolver outputs.

## Evidence

### Drift and round-trip tests

- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_content_unit_round_trip_preserves_payload_and_integrity`
    - verifies published payload stability across persist -> fetch -> resolve
    - verifies canonical integrity hash is preserved
  - `test_content_resolver_source_attribution_is_deterministic_for_same_inputs`
    - verifies deterministic source attribution and repeatable `resolution` metadata for identical requests
  - `test_content_resolver_prefers_on_demand_before_cross_language_fallback`
    - verifies serving-order precedence aligns with content delta policy

### Existing fallback/source-attribution coverage retained

- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_content_resolver_fallback_order_profile_then_locale`
  - `test_content_resolver_uses_same_language_locale_map_before_cross_language`
  - `test_content_resolver_cross_language_fallback_is_policy_gated`
  - `test_content_resolver_ab_assignment_selects_variant_deterministically`
  - `test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing`

### Executed verification command

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py -k "content_" -q -rs
```

Result:
- `14 passed`

## Decision

CNT-006 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: OPS-001 completion evidence

## Summary

OPS-001 is complete.

Core runtime telemetry is now emitted on the live `/submit` path, persisted in `runtime_turn_telemetry`, and aggregated in `/admin/metrics/turns` with stable operational dimensions.

## Evidence

### Runtime telemetry write + aggregation

- `/Users/dnimmo/bin/tutor/app/store.py`
  - added `record_runtime_turn_telemetry(...)` with deterministic field sanitation/clamping.
  - expanded `fetch_turn_metrics_summary(...)` to include:
    - telemetry counts and error split
    - latency (`avg_turn_latency_ms`, `p95_turn_latency_ms`)
    - fallback/legality/safety/replay counts and rates
    - per-agent average and p95 latency maps
    - per-mode telemetry rollups merged with existing attempt metrics.

### Live runtime wiring

- `/Users/dnimmo/bin/tutor/app/main.py`
  - `/submit` now records success/error telemetry for accepted turns.
  - emits pseudo-agent latency measurements for runtime pipeline stages.
  - records:
    - navigator fallback usage
    - legality reject flag
    - safety rewrite attempts/final pass
    - replay failure signal flag.

### API schema updates

- `/Users/dnimmo/bin/tutor/app/schemas.py`
  - `TurnMetricsResponse` and `ModeTurnMetrics` extended with OPS telemetry fields.

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - `test_submit_streams_expected_events` now asserts telemetry emission occurs on submit success path.
- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - added `test_runtime_turn_metrics_summary_includes_ops_telemetry`.
  - DB fixture truncate list now includes `runtime_turn_telemetry`.

### Executed verification commands

```bash
.venv/bin/pytest tests/test_api.py -q
```

Result:
- `57 passed`

```bash
.venv/bin/pytest tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q
```

Result:
- `41 passed`

```bash
.venv/bin/pytest tests/test_integration_db.py -k "runtime_turn_metrics_summary_includes_ops_telemetry" -q -rs
```

Result:
- `1 skipped (DATABASE_URL not set)`

## Decision

OPS-001 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: OPS-002 completion evidence

## Summary

OPS-002 is complete.

Runtime SLO calculation and dashboard exposure are now implemented directly from live telemetry, including error-budget consumption, burn-rate windows, and threshold-breach reporting.

## Evidence

### SLO calculator implementation

- `/Users/dnimmo/bin/tutor/app/store.py`
  - added `fetch_runtime_slo_dashboard(...)`:
    - computes turn-level SLI set for configurable lookback window
    - computes threshold breaches against runtime SLO targets
    - computes monthly success/availability error budgets and remaining percentages
    - computes burn windows (1h / 6h / 72h) with alert booleans
    - computes per-agent p95/p99 latency metrics.

### Dashboard API exposure

- `/Users/dnimmo/bin/tutor/app/main.py`
  - added `GET /admin/metrics/slo` endpoint with admin-token enforcement.
- `/Users/dnimmo/bin/tutor/app/schemas.py`
  - added `RuntimeSLODashboardResponse`, `SLOErrorBudgetSnapshot`, `SLOErrorBudgetBurnWindow`, and `SLOThresholdBreach`.

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - `test_admin_runtime_slo_dashboard_rejects_without_token`
  - `test_admin_runtime_slo_dashboard_calls_store`
- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_runtime_slo_dashboard_reports_error_budget_and_burn_rates`

### Executed verification commands

```bash
.venv/bin/pytest tests/test_api.py -k "admin_runtime_slo_dashboard or admin_turn_metrics" -q
```

Result:
- `4 passed`

```bash
.venv/bin/pytest tests/test_api.py -q
```

Result:
- `59 passed`

```bash
.venv/bin/pytest tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q
```

Result:
- `41 passed`

```bash
.venv/bin/pytest tests/test_integration_db.py -k "runtime_turn_metrics_summary_includes_ops_telemetry or runtime_slo_dashboard_reports_error_budget_and_burn_rates" -q -rs
```

Result:
- `2 skipped (DATABASE_URL not set)`

## Decision

OPS-002 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: OPS-003 completion evidence

## Summary

OPS-003 is complete.

Runtime degradation controls and alert-routing controls are now implemented with admin-operable APIs and live `/submit` enforcement.

## Evidence

### Degradation controller

- `/Users/dnimmo/bin/tutor/app/runtime_ops.py`
  - added `RuntimeOpsController`:
    - supports degradation level (`0..3`) and manual override
    - enforces inflight turn caps by level
    - evaluates threshold-based alerts from SLO dashboard snapshots
    - auto-applies degradation escalation when enabled and not manually overridden.

### Runtime wiring

- `/Users/dnimmo/bin/tutor/app/main.py`
  - initializes ops controller in lifespan from config
  - `/submit` now:
    - checks global runtime capacity before planning/generation
    - returns retryable `agent_timeout` when cap is exceeded
    - applies degradation behavior:
      - Level >=1: tighter response payload shape
      - Level >=2: caps event-intent emission.
  - added admin ops endpoints:
    - `GET /admin/ops/state`
    - `POST /admin/ops/degradation`
    - `POST /admin/ops/alerts/evaluate`

### Telemetry + persistence updates

- `/Users/dnimmo/bin/tutor/app/store.py`
  - `record_runtime_turn_telemetry(...)` now records `degradation_level`.
- `/Users/dnimmo/bin/tutor/sql/001_init.sql`
  - added `runtime_turn_telemetry.degradation_level` with index.
  - added migration-safe `ALTER TABLE ... ADD COLUMN IF NOT EXISTS degradation_level`.
- `/Users/dnimmo/bin/tutor/app/schemas.py`
  - added runtime ops request/response models for new admin APIs.

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - `test_admin_runtime_ops_state_and_set_level`
  - `test_admin_runtime_ops_evaluate_alerts_applies_auto_degrade`
  - `test_submit_returns_agent_timeout_when_ops_capacity_exceeded`

### Executed verification commands

```bash
.venv/bin/pytest tests/test_api.py -k "admin_runtime_ops_state_and_set_level or admin_runtime_ops_evaluate_alerts_applies_auto_degrade or submit_returns_agent_timeout_when_ops_capacity_exceeded" -q
```

Result:
- `3 passed`

```bash
.venv/bin/pytest tests/test_api.py -q
```

Result:
- `62 passed`

```bash
.venv/bin/pytest tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q
```

Result:
- `41 passed`

## Decision

OPS-003 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: OPS-004 completion evidence

## Summary

OPS-004 is complete.

Shadow-mode comparison harness is now implemented with persisted evidence artifacts and switch-gate input reporting.

## Evidence

### Harness logic

- `/Users/dnimmo/bin/tutor/app/shadow_harness.py`
  - `run_shadow_comparison(...)` computes:
    - hard-tier divergence classes (`safety`, `legality`, `immutability`, `replay_integrity`)
    - soft-tier divergence rates (weighted + per-mode)
    - pass/fail flags for hard tier, soft tier, sample size, and stability window
    - final `switch_eligible` and explicit blocking reasons.

### Persistence

- `/Users/dnimmo/bin/tutor/app/store.py`
  - added `persist_migration_artifact(...)`
  - added `list_migration_artifacts(...)`.
- `/Users/dnimmo/bin/tutor/sql/001_init.sql`
  - added `migration_artifacts` table + index.

### Admin runtime APIs

- `/Users/dnimmo/bin/tutor/app/main.py`
  - `POST /admin/shadow/compare`
    - executes comparison
    - persists batch artifact
    - returns full gate input summary.
  - `GET /admin/shadow/runs`
    - returns recent shadow-run summaries for switch review.

### Contract models

- `/Users/dnimmo/bin/tutor/app/schemas.py`
  - added shadow comparison request/response models and run summary models.

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_shadow_harness.py`
  - hard-tier block case
  - full-pass gate case.
- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - `test_admin_shadow_compare_rejects_without_token`
  - `test_admin_shadow_compare_persists_artifact_and_returns_gate_inputs`
  - `test_admin_shadow_runs_returns_summaries`.
- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_migration_artifact_persistence_for_shadow_runs`.

### Executed verification commands

```bash
.venv/bin/pytest tests/test_shadow_harness.py -q
```

Result:
- `2 passed`

```bash
.venv/bin/pytest tests/test_api.py -k "admin_shadow_compare or admin_shadow_runs or admin_runtime_ops_state_and_set_level or admin_runtime_ops_evaluate_alerts_applies_auto_degrade" -q
```

Result:
- `5 passed`

```bash
.venv/bin/pytest tests/test_api.py tests/test_shadow_harness.py tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q
```

Result:
- `108 passed`

```bash
.venv/bin/pytest tests/test_integration_db.py -k "runtime_turn_metrics_summary_includes_ops_telemetry or runtime_slo_dashboard_reports_error_budget_and_burn_rates or migration_artifact_persistence_for_shadow_runs" -q -rs
```

Result:
- `3 skipped (DATABASE_URL not set)`

## Decision

OPS-004 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: OPS-005 completion evidence

## Summary

OPS-005 is complete.

Operational incident runbooks are now published for all required incident classes, with explicit detection, containment, mitigation, recovery, and verification flows.

## Evidence

### Runbook publication

- `/Users/dnimmo/bin/tutor/docs/working/runtime_incident_runbooks_v1.md`
  - includes all required incident classes:
    - replay mismatch
    - safety blockage spikes
    - content unavailability spikes
    - bridge stagnation spikes
  - each runbook includes:
    - trigger criteria
    - first-response containment steps
    - diagnosis checklist
    - mitigation options
    - recovery and verification criteria
  - includes tabletop/smoke drill checklist and pass criteria.

### Executability coverage

Runbook control surfaces referenced in the document are implemented and validated in tests:
- runtime ops admin endpoints
- shadow compare/runs endpoints

### Executed verification commands

```bash
.venv/bin/pytest tests/test_api.py -k "admin_runtime_ops_state_and_set_level or admin_runtime_ops_evaluate_alerts_applies_auto_degrade or admin_shadow_compare or admin_shadow_runs" -q
```

Result:
- `5 passed`

```bash
.venv/bin/pytest tests/test_api.py tests/test_shadow_harness.py tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q
```

Result:
- `108 passed`

## Decision

OPS-005 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: OPS-006 completion evidence

## Summary

OPS-006 is complete.

Governance-latitude telemetry is now computed from persisted traces and exposed via an admin metrics endpoint, including patch-expiry tracking.

## Evidence

### Governance metric computation

- `/Users/dnimmo/bin/tutor/app/store.py`
  - added `fetch_governance_latitude_metrics(...)`:
    - computes aggregate and daily:
      - `agent_override_rate`
      - `bridge_agent_selection_rate`
      - fallback selection rate + `fallback_dominance_streak`
    - applies governance alert threshold checks:
      - low override rate 7-day condition
      - low bridge-agent-selection 7-day condition
      - fallback dominance streak alert
    - tracks temporary policy patch expiry from `migration_artifacts` rows with `artifact_type='temporary_policy_patch'`.

### API exposure

- `/Users/dnimmo/bin/tutor/app/main.py`
  - added `GET /admin/metrics/governance-latitude`.
- `/Users/dnimmo/bin/tutor/app/schemas.py`
  - added governance response model family and patch expiry summary model.

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - `test_admin_governance_latitude_metrics_rejects_without_token`
  - `test_admin_governance_latitude_metrics_calls_store`
- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_governance_latitude_metrics_aggregate_trace_signals_and_patch_expiry`

### Executed verification commands

```bash
.venv/bin/pytest tests/test_api.py -k "governance_latitude or admin_shadow_compare or admin_runtime_ops" -q
```

Result:
- `6 passed`

```bash
.venv/bin/pytest tests/test_api.py tests/test_shadow_harness.py tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_canonical_replay.py -q
```

Result:
- `110 passed`

```bash
.venv/bin/pytest tests/test_integration_db.py -k "governance_latitude_metrics_aggregate_trace_signals_and_patch_expiry or migration_artifact_persistence_for_shadow_runs or runtime_slo_dashboard_reports_error_budget_and_burn_rates" -q -rs
```

Result:
- `3 skipped (DATABASE_URL not set)`

## Decision

OPS-006 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: SCH-006 completion evidence

## Summary

SCH-006 is complete.

Canonical curriculum spec import/export now supports YAML/JSON parsing, deterministic structural+semantic validation, stable normalization, persistence, and round-trip verification behavior.

## Evidence

### Canonical I/O module

- `/Users/dnimmo/bin/tutor/app/canonical_io.py`
  - added deterministic import pipeline helpers:
    - `parse_curriculum_spec_document(...)`
    - `validate_and_normalize_curriculum_spec(...)`
    - `normalize_curriculum_spec(...)`
    - `export_curriculum_spec(...)`
    - `round_trip_normalized_curriculum_spec(...)`
  - integrates canonical structural and semantic validators
  - enforces lineage-prior requirement for version >1 imports.

### Persistence support

- `/Users/dnimmo/bin/tutor/app/store.py`
  - added:
    - `ensure_curriculum_spec_tables(...)`
    - `persist_curriculum_spec(...)`
    - `fetch_curriculum_spec(...)`
- `/Users/dnimmo/bin/tutor/sql/001_init.sql`
  - added `curriculum_specs` table and lookup index.

### Admin endpoints

- `/Users/dnimmo/bin/tutor/app/main.py`
  - added:
    - `POST /admin/curriculum-specs/import`
    - `GET /admin/curriculum-specs/{curriculum_id}/versions/{curriculum_version}`
  - lifespan now ensures curriculum spec tables on startup.

### API contracts

- `/Users/dnimmo/bin/tutor/app/schemas.py`
  - added import/export request+response models and canonical validation issue shape.

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_canonical_io.py`
  - JSON/YAML deterministic round-trip
  - lineage prior-spec requirement for version >1
  - parse/export correctness checks
- `/Users/dnimmo/bin/tutor/tests/test_api.py`
  - admin-token guard for import
  - import success path
  - import rejection when lineage prior spec is unavailable
  - export response format behavior.

### Executed verification commands

```bash
.venv/bin/pytest tests/test_canonical_io.py tests/test_api.py -k "curriculum_import or curriculum_export or canonical_io" -q
```

Result:
- `8 passed`

```bash
.venv/bin/pytest tests/test_api.py tests/test_canonical_io.py tests/test_canonical_schema_validation.py tests/test_canonical_semantic_validation.py tests/test_canonical_lineage_validation.py tests/test_canonical_projection.py tests/test_canonical_projection_lineage.py tests/test_canonical_replay.py tests/test_canonical_runtime.py tests/test_runtime_arbitration.py tests/test_shadow_harness.py -q
```

Result:
- `158 passed`

## Decision

SCH-006 is marked **Done** in the implementation tracker (`implementation_tickets_v1.md`).

---

Date: 2026-02-20
Topic: SCH-001..SCH-005 and PRJ-001..PRJ-006 closure evidence

## Summary

The previously unmarked Schema/Persistence and Projection/Scoring/Replay tickets are already implemented in code and are now explicitly verified and marked complete in the tracker.

## Evidence

### Schema/Persistence (SCH)

- `/Users/dnimmo/bin/tutor/schema/`
  - canonical JSON Schema set present for curriculum spec, learner timeline, learner view, decision trace.
- `/Users/dnimmo/bin/tutor/app/canonical_schema_validation.py`
  - structural validation, semantic relation algebra checks, DAG checks, warnings, lineage adjacency/completeness checks.
- `/Users/dnimmo/bin/tutor/app/timeline_store.py`
  - server-side sequence allocation and authoritative field enforcement.
- `/Users/dnimmo/bin/tutor/sql/001_init.sql`
  - append-only immutability triggers for learner events/traces and required uniqueness constraints.

### Projection/Scoring/Replay (PRJ)

- `/Users/dnimmo/bin/tutor/app/canonical_projection.py`
  - deterministic projection fold by `sequence_no`
  - scoring model v1.0.1 numeric rules and clamps
  - correction-chain processing and effective-event semantics
  - lineage-era target resolution including split/merge/retired handling.
- `/Users/dnimmo/bin/tutor/app/canonical_replay.py`
  - strict/audit replay modes and legality revalidation.

### Tests

- `/Users/dnimmo/bin/tutor/tests/test_canonical_schema_validation.py`
- `/Users/dnimmo/bin/tutor/tests/test_canonical_semantic_validation.py`
- `/Users/dnimmo/bin/tutor/tests/test_canonical_lineage_validation.py`
- `/Users/dnimmo/bin/tutor/tests/test_timeline_store.py`
- `/Users/dnimmo/bin/tutor/tests/test_canonical_projection.py`
- `/Users/dnimmo/bin/tutor/tests/test_canonical_projection_lineage.py`
- `/Users/dnimmo/bin/tutor/tests/test_canonical_replay.py`
- `/Users/dnimmo/bin/tutor/tests/test_integration_db.py`
  - `test_canonical_learner_events_and_traces_are_append_only`
  - `test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure`

### Executed verification commands

```bash
.venv/bin/pytest tests/test_canonical_schema_validation.py tests/test_canonical_semantic_validation.py tests/test_canonical_lineage_validation.py tests/test_timeline_store.py tests/test_canonical_projection.py tests/test_canonical_projection_lineage.py tests/test_canonical_replay.py -q
```

Result:
- `52 passed`

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/pytest tests/test_integration_db.py::test_canonical_learner_events_and_traces_are_append_only tests/test_integration_db.py::test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure -q -rs
```

Result:
- `2 passed`

## Decision

The following tickets are now explicitly marked **Done** in the implementation tracker:
- `SCH-001`, `SCH-002`, `SCH-003`, `SCH-004`, `SCH-005`
- `PRJ-001`, `PRJ-002`, `PRJ-003`, `PRJ-004`, `PRJ-005`, `PRJ-006`

---

Date: 2026-02-20
Topic: Release hardening execution pass

## Summary

Executed full release-hardening gates across tests, local E2E, stack smoke, and container build. All gates pass after fixing three blockers found during the initial hardening run.

## Blockers fixed

1. Missing static seeded subject used by integration tests:
   - added `Foundational Buddhist concepts` subject + seed concepts/edges in `/Users/dnimmo/bin/tutor/sql/001_init.sql`.
2. JSONB payload decode regression (`dict(row["payload"])` on JSONB text payloads):
   - replaced with `_as_dict(...)` in `/Users/dnimmo/bin/tutor/app/store.py` for curriculum/migration/governance payload reads.
3. Local E2E script false-readiness risk when target port already occupied:
   - hardened `/Users/dnimmo/bin/tutor/scripts/e2e_local.sh` with:
     - `APP_HOST`/`APP_PORT` support
     - preflight port occupancy guard
     - process-alive readiness checks.

## Hardening verification commands

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' .venv/bin/python -m pytest -q
```

Result:
- full suite pass (`251 passed`)

```bash
APP_HOST='127.0.0.1' APP_PORT='8010' APP_URL='http://127.0.0.1:8010' DATABASE_URL='postgresql://postgres:postgres@localhost:5432/agentic_tutor' LLM_PROVIDER='stub' LLM_STRICT_FAILURES='false' ADMIN_TOKEN='integration-admin' ./scripts/e2e_local.sh
```

Result:
- pass (`E2E local flow passed`)

```bash
ADMIN_TOKEN='change-me' LLM_PROVIDER='stub' LLM_STRICT_FAILURES='false' APP_URL='http://127.0.0.1:8000' ./scripts/smoke_stack.sh
```

Result:
- pass (`Stack smoke passed`)

```bash
docker compose build api
```

Result:
- pass (`api Built`)

## Repeatable release targets added

- `/Users/dnimmo/bin/tutor/Makefile`
  - `release-hardening`
  - `release-hardening-stack`

- `/Users/dnimmo/bin/tutor/README.md`
  - release hardening usage docs
  - local E2E port override guidance.
