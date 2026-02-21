# Governance Compliance Update Plan

Date: 2026-02-19  
Inputs reviewed:
- `/Users/dnimmo/bin/tutor/docs/working/governance_compliance_audit_v1.md`
- `/Users/dnimmo/bin/tutor/docs/working/agent_latitude_governance_v0.transcript.md`
- `/Users/dnimmo/bin/tutor/docs/working/agent_io_contracts_v1.transcript.md`
- `/Users/dnimmo/bin/tutor/docs/working/runtime_ops_slo_v1.transcript.md`
- `/Users/dnimmo/bin/tutor/docs/working/learning_content_generation_v1.transcript.md`
- `/Users/dnimmo/bin/tutor/docs/working/CSC-0.1.1-c1.transcript.md`

## 1) Objective

Close Section 6 governance gaps across runtime/policy specs and deltas by adding explicit, machine-reviewable compliance blocks:
1. Surface narrowing check (yes/no)
2. Agent decision surface
3. Deterministic boundary
4. Fallback behavior
5. Latitude impact
6. Admission gate tags for each deterministic rule

Checklist provenance note:
- Checks 1-5 are Section 6-style governance compliance fields.
- Admission gate tagging (check 6) is a Section 4 obligation.
- Surface narrowing confirmation is a Section 3 obligation included in the same block for operational completeness.

Scope exclusions (explicit):
- `canonical_schema_v0.1.1.md` is out of scope for this remediation wave (data-model contract; no runtime agent decision surface).
- `scoring_model_v1.md` is out of scope for this remediation wave (deterministic scoring formula spec; no agent judgment surface).

## 2) Process Constraints

- These specs are locked; update via versioned delta documents rather than silent in-place edits.
- Keep existing technical semantics unchanged unless a transcript item explicitly requires semantic correction.
- For each remediation delta, include a short “Governance Compliance” section rather than spreading statements across prose.
- Forward-looking rule: all new runtime/policy specs authored after this remediation must include Governance Compliance fields at initial authoring, not as retrofit.

## 3) Remediation Scope by File

### A. `multi_agent_runtime_v0.2.md`
Planned update vehicle: `multi_agent_runtime_v0.2.2_delta.md`

Add:
- Explicit surface narrowing check (`No`)
- Agent decision surface summary (navigator/bridge_planner/pedagogy judgment; assessor constrained)
- Deterministic boundary summary (legality, replay artifacts, atomic commit, as_of consistency)
- Fallback behavior summary (timeout/invalid/reject paths)
- Latitude impact statement (expected neutral for override-rate metrics; improved auditability)
- Admission gate table for deterministic additions from `0.2.1` and `0.2.2` deltas

### B. `bridge_planning_policy_v1.md`
Planned update vehicle: `bridge_planning_policy_v1.0.2_delta.md`

Add:
- Explicit surface narrowing check (`No`; agent selection within actionable set preserved)
- Agent decision surface statement at Section 5 boundary
- Deterministic boundary statement (candidate set generation, hard constraints, tie-break fallback)
- Fallback behavior statement (deterministic ranking and rejection handling)
- Latitude impact statement (bridge_agent_selection_rate/fallback_selection_count interpretability)
- Admission gate tags for path constraints, bounds, error mappings, stagnation signaling

### C. `agent_io_contracts_v1.md`
Planned update vehicle: `agent_io_contracts_v1.1.1_delta.md`

Add:
- Explicit surface narrowing check (`No`)
- Agent decision surface statement by contract group (open vs constrained)
- Deterministic boundary statement (envelope invariants, validator ownership, replay validation)
- Fallback behavior statement (orchestrator fallback matrix authority)
- Latitude impact statement (trace observability improvements for override metrics)
- Admission gate tags for deterministic envelope and validation constraints

### D. `runtime_ops_slo_v1.md`
Planned update vehicle: `runtime_ops_slo_v1.0.2_delta.md`

Add:
- Explicit surface narrowing check (`No`)
- Agent decision surface statement (ops spec does not alter decision rights; only operational controls)
- Deterministic boundary statement (degradation must not bypass legality/safety/replay invariants)
- Fallback behavior statement (degradation levels and deterministic fallback usage)
- Latitude impact statement (degradation-window annotation/exclusion rule)
- Admission gate tags for deterministic ops rules (timeouts, page thresholds, degradation triggers)

### E. `learning_content_generation_v1.md`
Planned update vehicle: `learning_content_generation_v1.0.2_delta.md`

Add (per transcript framing corrections):
- Agent decision surface statement (generation non-deterministic, serving deterministic by `content_unit_id`, pedagogy remains open surface)
- Separate surface narrowing check (`No`, as a Section 3 governance check)
- Deterministic boundary statement (validation and serving contract)
- Fallback behavior statement (serving fallback chain and content_unavailable)
- Latitude impact statement:
  - no expected impact on `agent_override_rate`, `bridge_agent_selection_rate`, `fallback_dominance_streak`
  - possible mild increase in `pedagogy_variation_rate` due to richer content context
- Admission gate tags for deterministic gates and replay-serving constraints

### F. `multi_agent_runtime_v0.2.1_delta.md`
Planned update vehicle: amend with `0.2.2` runtime delta (do not mutate applied delta text)

Add in new runtime delta:
- Governance compliance block covering replay/`as_of`/error mapping deterministic rules and tags

### G. `agent_io_contracts_v1.1.0_delta.md`
Planned update vehicle: `agent_io_contracts_v1.1.1_delta.md`

Add:
- Governance compliance block for `content_context` deterministic constraints and fallback semantics
- Admission gate tags for new deterministic contract rules

## 4) Admission Gate Tagging Baseline

Use only currently-governed tags:
- `safety`
- `legality`
- `replay_integrity`
- `temporary_policy_patch` (with expiry and rollback condition)

Tagging guidance:
- Structural replay/trace consistency rules -> `replay_integrity`
- Graph constraint/legality checks -> `legality`
- Runtime/user safety filters -> `safety`

## 5) Execution Order

1. Create runtime + bridge deltas (`multi_agent_runtime_v0.2.2_delta.md`, `bridge_planning_policy_v1.0.2_delta.md`)
2. Create agent I/O delta (`agent_io_contracts_v1.1.1_delta.md`)
3. Create ops and content deltas (`runtime_ops_slo_v1.0.2_delta.md`, `learning_content_generation_v1.0.2_delta.md`)
4. Update compliance audit to `v1.1` and re-score
5. Lock each new delta with matching `.lock` files

## 6) Acceptance Criteria

- Every remediated spec/delta has an explicit Governance Compliance section with all six required fields.
- No deterministic rule added without an admission gate tag + rationale.
- Replay and fallback semantics remain unchanged from currently locked behavior.
- Post-remediation audit reports `Full pass` for all in-scope docs.

`Full pass` definition:
- every required check is scored `P`
- no `~` and no `M` remain for any in-scope remediation target

## 7) Coherence Guards

- Staleness rule: whenever a semantic change lands in a governed spec family, its governance compliance block must be updated in the same patch.
- Re-audit baseline pinning: run final audit against pinned file hashes for all in-scope targets, and freeze remediation scope while final scoring is generated.
- Delta readability mitigation: publish a non-normative “effective current state” rollup index after remediation deltas land.

## 8) Execution Status

Executed on 2026-02-19:
- created `multi_agent_runtime_v0.2.2_delta.md` + lock
- created `bridge_planning_policy_v1.0.2_delta.md` + lock
- created `agent_io_contracts_v1.1.1_delta.md` + lock
- created `runtime_ops_slo_v1.0.2_delta.md` + lock
- created `learning_content_generation_v1.0.2_delta.md` + lock
- created re-audit `governance_compliance_audit_v1.1.md` with full-pass scoring and pinned baseline hashes
- created non-normative rollup index: `effective_state_rollup_v1.md`
- created tag-vocabulary follow-up tracker: `governance_tag_vocabulary_followup_v1.md`
- recorded current-cycle tag decision: keep existing admission tags; defer `quality_constraint` evaluation to next governance delta cycle
