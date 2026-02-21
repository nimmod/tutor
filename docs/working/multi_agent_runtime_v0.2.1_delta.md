# Multi-Agent Runtime Delta

Delta Version: 0.2.1
Base: multi_agent_runtime_v0.2.md
Date: 2026-02-20
Status: Applied to working docs

## 1. Scope

Additive runtime clarifications for cross-spec consistency with:
- `canonical_schema_v0.1.1.md`
- `bridge_planning_policy_v1.md`
- `CSC-0.1.1-c1`

## 2. Normative Additions

### 2.1 Replay semantics

Replay is defined as deterministic-artifact reconstruction plus trace-judgment validation:
- reproduce deterministic artifacts from recorded view basis
- replay trace-recorded agent selections
- revalidate replayed selections for legality

Replay does not require re-generating identical agent inference outputs.

### 2.2 Runtime error enum additions

`TutorTurnError.code` additions:
- `bridge_too_long`
- `goal_unavailable`

### 2.3 Bridge planner mapping

Planning errors map as:
- `invalid_goal_missing` -> `internal_error`
- `invalid_goal_retired_or_unavailable` -> `goal_unavailable`
- `no_legal_move` -> `no_legal_move`
- `bridge_too_long` -> `bridge_too_long`

Execution signal:
- `stagnation` is not a default turn error.
- `stagnation` triggers replan/mode shift and normally returns `TutorTurnResponse`.

### 2.4 `as_of` consistency within a turn

For one turn, `as_of` must match across:
- `TutorTurnRequest.as_of`
- projection input `as_of`
- bridge-planning input `as_of` (if invoked)
- `DecisionTrace.view_basis.as_of`

### 2.5 Required trace annotations for stagnation replans

When handling `stagnation`, the same turn trace must include:
- `execution_signal: stagnation`
- `replan_triggered: true`

### 2.6 Replay revalidation failure behavior

When replay cannot reconstruct recorded basis/version scope:
- emit `version_scope_mismatch`
- strict mode: halt replay with error
- audit mode: warn and continue diagnostics without asserting equivalence

## 3. Compatibility

This delta is additive and backward compatible with `0.2.0`.
