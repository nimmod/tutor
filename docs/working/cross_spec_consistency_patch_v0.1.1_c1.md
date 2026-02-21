# Cross-Spec Consistency Patch

Patch ID: CSC-0.1.1-c1
Status: Applied to working docs
Date: 2026-02-20

## 1. Scope

This patch resolves cross-spec consistency issues across:
- `canonical_schema_v0.1.1.md`
- `multi_agent_runtime_v0.2.md`
- `bridge_planning_policy_v1.md`
- `scoring_model_v1.md`
- `agent_latitude_governance_v0.md`

This patch is architecture-preserving. It does not change the core model (agentic proposals constrained by deterministic legality).

## 2. Freeze Blocker Resolution

### 2.1 Reproducibility contract clarification

Problem:
- Existing text implies full pipeline output reproducibility for identical inputs.
- Bridge policy allows agent judgment to select among legal candidates.
- Full-output determinism and non-deterministic agent judgment are incompatible.

Resolution (normative):
- Replay is defined as **trace-replay plus deterministic validation**, not model-output replay.
- Deterministic reproducibility applies to deterministic validation artifacts only.

Normative definition: deterministic validation artifact
- `LearnerView` projection outputs from recorded basis.
- legal candidate sets (for example actionable bridge candidate set `A`).
- deterministic fallback rankings/objective terms.
- legality/disposition validation results.

Agent selections are trace-recorded judgments. They must be verifiable against deterministic artifacts but are not required to be re-generated identically by inference.

### 2.2 Canonical replacement text

In `canonical_schema_v0.1.1.md`, replace reproducibility language that implies full-agent-output determinism with:

> Identical `(spec, lineage_chain, events, as_of, projection_version, scoring_model_version)` must produce identical projection outputs and deterministic validation artifacts. Agent proposals/selections are trace-recorded judgments and are verified for legality against those artifacts.

### 2.3 Runtime replacement text

In `multi_agent_runtime_v0.2.md`, replace replay contract with:

> Replay guarantees deterministic reconstruction of projection state and deterministic validation artifacts. Agent selections are replayed from trace and revalidated for legality; they are not required to be re-generated identically by inference.

### 2.4 Replay revalidation failure behavior

When trace replay revalidation fails:
- Replay is executed against recorded `view_basis` and recorded version fields first.
- If current runtime/spec context differs from recorded basis, emit `version_scope_mismatch`.
- Strict mode: halt replay with error.
- Audit mode: emit warning and continue diagnostics without asserting equivalence.

## 3. Documentation and Contract Consistency Fixes

### 3.1 Canonical open decisions cleanup

In `canonical_schema_v0.1.1.md` section "Open Decisions":
- remove resolved items:
  - default `mastery_threshold`
  - scoring algorithm
  - decay curve parameters
- keep unresolved items:
  - decision trace retention policy
  - shadow-phase switch-block threshold
- renumber remaining items to contiguous sequence.

Reason:
- resolved items are now specified in `scoring_model_v1.md`.

### 3.2 Bridge planner to runtime error/signal mapping

Add explicit mapping contract:

Planning errors:
- `invalid_goal_missing` -> runtime `internal_error`
- `invalid_goal_retired_or_unavailable` -> runtime `goal_unavailable` (learner-facing, with fallback suggestion)
- `no_legal_move` -> runtime `no_legal_move`
- `bridge_too_long` -> runtime `bridge_too_long`

Execution signal:
- `stagnation` is **not** a runtime turn error by default.
- `stagnation` triggers replanning/mode switch and should ordinarily yield a normal `TutorTurnResponse`.

Required runtime patch process:
- runtime spec is locked; enum additions must be introduced via explicit runtime delta doc.
- expected delta target: `multi_agent_runtime_v0.2.1_delta.md` (or equivalent versioned runtime delta).

Required trace annotation on stagnation replan:
- `execution_signal: stagnation`
- `replan_triggered: true`

### 3.3 Interest ownership clarification

Current state must be explicit across specs:
- `interest` exists in schema surface.
- `scoring_model_v1` does not compute `interest`.
- consumers default to `interest=0.5` when unavailable.

Canonical exact replacement text:

> `interest` | 0..1 | Placeholder; not computed by Scoring Model v1. Consumers must default to `0.5` when unavailable. Pending future scoring-model support.

Scoring model note remains normative source.

### 3.4 Example version drift prevention

Prefer placeholders for moving versioned components in examples.

Required canonical updates:
- `LearnerView` example block in Section 1.3 (`scoring_model_version` literal)
- `DecisionTrace` example block in Section 6 (`scoring_model_version` literal)
- any additional hardcoded `scoring_model_version` example literals

### 3.5 `as_of` consistency within a turn

Add cross-spec rule:
- within one turn, `as_of` must be identical across:
  - projection input,
  - bridge-planning input,
  - `DecisionTrace.view_basis.as_of`.

### 3.6 Bridge trace nesting in canonical DecisionTrace

Clarify storage shape:
- bridge per-step details are nested as a bridge-specific extension block under canonical `DecisionTrace` (typically in resolution metadata), not stored as a parallel incompatible trace type.

### 3.7 Governance doc alignment

Update governance doc note:
- latitude metrics are computed from trace-recorded selections.
- governance does not assume deterministic re-generation of agent choices.

## 4. Required File-Level Changes

### 4.1 `canonical_schema_v0.1.1.md`
- update reproducibility wording (projection/replay contract)
- add deterministic validation artifact concept reference
- update open decisions and renumber remaining items
- apply exact `interest` placeholder text
- update specified example blocks to placeholder/non-drifting version references
- add `as_of` consistency rule reference
- clarify bridge trace nesting extension point in DecisionTrace guidance

### 4.2 `multi_agent_runtime_v0.2.md`
- update replay contract wording
- add bridge planner error/signal mapping subsection
- add runtime codes `bridge_too_long` and `goal_unavailable` through runtime delta process
- add stagnation replan trace annotation requirement
- include `as_of` consistency statement

### 4.3 Runtime delta doc (new)
- add `multi_agent_runtime_v0.2.1_delta.md` (or equivalent)
- record enum additions and mapping semantics as additive locked-runtime changes

### 4.4 `bridge_planning_policy_v1.md`
- keep planning/execution split (`BridgePlanPlanningError` vs `BridgeExecutionSignal`)
- add explicit reference to runtime mapping section/delta
- align trace fields with canonical nesting rule
- include `as_of` consistency statement

### 4.5 `scoring_model_v1.md`
- keep existing `interest` out-of-scope language as normative source

### 4.6 `agent_latitude_governance_v0.md`
- add replay-semantics note for metric interpretation (trace-recorded decisions).

## 5. Acceptance Criteria

Patch is accepted when:
1. No spec implies full-agent-output deterministic replay.
2. All specs agree replay = deterministic artifacts + trace-verified agent judgments.
3. Deterministic validation artifacts are explicitly defined.
4. Replay revalidation failure behavior is specified (strict vs audit mode).
5. Canonical open decisions no longer include resolved scoring items.
6. Runtime error enum and bridge mapping are consistent and versioned through lock-respecting delta process.
7. `interest` ownership/fallback behavior are consistent across schema/scoring/bridge/runtime.
8. Example version references cannot silently drift.
9. `as_of` is constrained consistently across projection/bridge/trace per turn.
10. Bridge per-step trace data has a defined nesting relation to canonical DecisionTrace.
11. Governance doc acknowledges trace-recorded (not re-generated) agent decisions.

## 6. Non-Goals

- No change to scoring formulas.
- No change to bridge objective weights.
- No change to orchestrator tie-break order.
- No change to canonical data model structure.
