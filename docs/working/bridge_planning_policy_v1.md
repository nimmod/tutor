# Bridge Planning Policy Specification

Version: 1.0.1
Status: Locked for implementation
Last updated: 2026-02-19
Locked at: 2026-02-19
Depends on:
- canonical_schema_v0.1.1.md
- multi_agent_runtime_v0.2.md
- multi_agent_runtime_v0.2.1_delta.md
- scoring_model_v1.md

## 1. Purpose

Define bridge planning when a learner requests or is routed toward a blocked goal node.

Bridge planning goals:
- preserve learner intent (`goal_node`) when legal
- enforce prerequisite sequencing from the curriculum graph
- minimize cognitive load and path length
- produce reproducible deterministic planning artifacts and trace-verifiable agent selections

This policy governs planning only. Execution remains orchestrator-owned.

Planning model:
- Deterministic layer produces legal candidate sets and guardrail checks.
- `bridge_planner` agent may choose among legal candidates using pedagogical judgment.
- Deterministic objective policy is the required fallback when agent choice is unavailable or invalid.

## 2. Request and Response Contract

```yaml
BridgePlanRequest:
  learner_id: string
  curriculum_id: string
  curriculum_version: int
  as_of: timestamp
  goal_node: node_id
  learner_view_basis:
    last_event_sequence_no: int
    projection_version: string
    scoring_model_version: string
  learner_view_nodes:               # from LearnerView
    <node_id>:
      mastery: float
      confidence: float
      forgetting_risk: float
      interest: float
      disposition: enum

BridgePlanResponse:
  policy_version: "1.0.1"
  goal_node: node_id
  bridge_path: [node_id, ...]       # ordered, includes goal_node as final element
  estimated_events: int
  rationale: string
  planning_metadata:
    candidate_count: int
    max_path_len_applied: int
    agent_selection_count: int
    fallback_selection_count: int
    step_decisions:
      - step_index: int
        selected_node: node_id
        selection_source: agent | deterministic_fallback
        selected_score: float
        selected_terms:
          mastery_gap: float
          distance_to_goal: float
          load: float
          low_confidence: float
          forgetting_bonus: float
          interest_bonus: float
        agent_selection:
          proposed_node: optional node_id
          accepted: boolean
          rejection_reason: optional string
          rationale: optional string
        deterministic_ranked_candidates:
          - node_id: string
            score: float
```

Failure response:

```yaml
BridgePlanPlanningError:
  code: no_legal_move | bridge_too_long | invalid_goal_missing | invalid_goal_retired_or_unavailable
  message: string
  retryable: boolean

BridgeExecutionSignal:
  code: stagnation
  message: string
  retryable: boolean
```

## 3. Preconditions and Hard Constraints

- `goal_node` must exist in current `CurriculumSpec`.
- `goal_node` must be `knowledge` or `skill`.
- Bridge planning uses only `requires` edges for legality.
- `BridgePlanRequest.as_of` must equal the orchestrator turn `as_of` and must match `DecisionTrace.view_basis.as_of` for the same turn.
- `requires` thresholds:
  - use edge `mastery_threshold` when present
  - otherwise use default `0.70`
- Bridge path nodes must be `knowledge` or `skill`.
- `bridge_path` must be legal in current curriculum version.
- If deterministic fallback is used, path must be deterministic for identical inputs.

## 4. Definitions

- `blocked(goal)`: at least one prerequisite path to `goal_node` contains unmet parent threshold.
- `unmet node`: node with mastery below the threshold required by at least one blocked descendant path to goal.
- `actionable unmet node`: unmet node whose own prerequisites are currently met (or planned-met in simulation).
- `planned-met`: simulated mastery state set to required threshold once a node is included in the planned bridge sequence.
  - required threshold is taken over all descendants of the selected node within the prerequisite ancestor subgraph of `goal_node`.

## 5. Candidate Generation and Selection Boundary

Planner computes a bridge plan by simulated prerequisite satisfaction with an explicit agent-selection boundary.

1. Build prerequisite ancestor subgraph of `goal_node` using `requires` edges.
2. Mark unmet nodes in that subgraph from learner mastery and edge thresholds.
3. Initialize simulated mastery `M_sim` from `LearnerView.mastery`.
4. Repeat until goal becomes unblocked in simulation or path length limit is reached:
- Build actionable set `A`:
  - nodes unmet under `M_sim`
  - all their required parents satisfy thresholds under `M_sim`
- If `A` is empty: return `BridgePlanPlanningError(code=no_legal_move)`.
- Score all nodes in `A` with objective in Section 6 and produce deterministic ranking.
- Selection boundary:
  - `bridge_planner` agent may select any node in `A`.
  - If agent selection is absent, times out, or selects node not in `A`, use deterministic fallback selection (Section 6.3).
- Append selected node to `bridge_path` if not already appended.
- Mark selected node planned-met:
  - `M_sim[selected] = max_required_threshold_over_goal_ancestor_descendants(selected, goal_node)`
  - if no explicit required descendant threshold, use `0.70`.
5. Once goal prerequisites are met in simulation, append `goal_node` if not already final.

If path length exceeds maximum before unblocking goal, return `BridgePlanPlanningError(code=bridge_too_long)`.

## 6. Default Selection Objective (Deterministic Fallback)

For each actionable candidate node `n`, compute:

- `g(n)` mastery gap term:
  - `g = max(0, T(n) - M_sim(n))`
  - `T(n)` is threshold required to unlock blocked descendants on route to goal
- `d(n)` distance term:
  - shortest `requires` edge distance from `n` to `goal_node`
  - normalized: `d_norm = clamp(d / D_max, 0, 1)`
- `l(n)` load term:
  - `l = clamp(estimated_minutes(n) / 20.0, 0, 1)`
  - default `estimated_minutes = 15` when missing
- `c(n)` low-confidence term:
  - `c = 1 - confidence(n)`
- `f(n)` forgetting bonus:
  - `f = forgetting_risk(n)`
- `i(n)` interest bonus:
  - `i = interest(n)`

Objective score (lower is better):

```
J(n) =
  0.38 * g(n) +
  0.22 * d_norm(n) +
  0.15 * l(n) +
  0.15 * c(n) -
  0.06 * f(n) -
  0.04 * i(n)
```

### 6.1 Rationale

- Prioritize prerequisite readiness and confidence before curiosity.
- Keep bridge short and cognitively manageable.
- Allow modest prioritization for decaying knowledge and learner interest.
- This objective is the required deterministic fallback policy and baseline comparator, not the only legal selection policy.

### 6.2 Determinism requirements

All terms must be numeric and clamped to `[0,1]` where applicable.
Missing values:
- `confidence`: default `0.5`
- `forgetting_risk`: default `0.0`
- `interest`: default `0.5`

### 6.3 Tie-breaks (strict, fallback only)

For equal `J` within epsilon `1e-9`, choose by:
1. lower `g(n)`
2. lower `d_norm(n)`
3. lower `l(n)`
4. lower `c(n)` (higher confidence)
5. lexicographically smaller `node_id`

### 6.4 Agent override constraints

Agent-selected candidate is valid only if:
- selected node belongs to current actionable set `A`.
- selecting it does not violate path bounds or hard constraints.

If valid, orchestrator accepts agent selection even when its objective score is not minimum.

If invalid, orchestrator must:
- reject agent selection,
- record rejection reason in trace metadata,
- choose deterministic fallback candidate.

## 7. Path Constraints and Bounds

- `bridge_path` max length (`MAX_BRIDGE_PATH_LEN`) = `6` nodes including goal.
- `D_max` is defined as `MAX_BRIDGE_PATH_LEN` (coupled by definition).
- Path must contain unique nodes except `goal_node` may appear only once at the end.
- If `goal_node` is already unblocked, no bridge path is needed:
  - return path `[goal_node]`
  - estimated events from Section 8 for goal only.

## 8. Estimated Events Formula

Estimated events are computed per non-goal bridge node and summed, then goal step added.

For node `n`:
- `gap = max(0, T(n) - mastery(n))`
- `per_event_gain = max(0.05, 0.35 * (0.75 - mastery(n)))`
- `events_n = clamp_int(ceil(gap / per_event_gain), 1, 5)` if `gap > 0`, else `1`

Total estimate:
- `estimated_events = clamp_int(sum(events_n over bridge non-goal nodes) + 1, 1, 12)`
- final `+1` is goal verification step.

## 9. Mode Interaction and Progression

Bridge planning integrates with runtime modes as follows:

- Entry condition:
  - learner intent targets blocked node, or orchestrator routes to bridge.
  - mode set to `bridge`.

- Micro-step sequencing is owned by runtime mode policy (see runtime spec).
- Bridge planning only defines completion criteria, stagnation criteria, and replanning signals.

- Step completion criterion:
  - primary completion: node mastery meets threshold `T(n)` and confidence `>= 0.55`.
  - low-confidence completion path:
    - if mastery `>= T(n)` but confidence `< 0.55`, allow up to `2` additional scored checks for confidence recovery.
    - after recovery checks, if confidence is still `< 0.55` but `>= 0.45` and mastery remains `>= T(n)` with non-decreasing trend, allow provisional completion and set trace flag `low_confidence_completion=true`.

- Stagnation criterion:
  - after 3 scored events on same bridge node, mastery gain `< 0.03`.
  - orchestrator emits `BridgeExecutionSignal(code=stagnation)` for replanning or escalation.

- Exit condition:
  - all planned bridge nodes complete and goal node unblocked.
  - orchestrator may switch mode from `bridge` to `learn/practice/check` for goal instruction.

## 10. Planning Failures and Execution Signals

Planner fails with explicit planning error code when:
- `invalid_goal_missing`: goal node missing or wrong kind.
- `invalid_goal_retired_or_unavailable`: goal resolves to retired or unavailable lineage target.
- `no_legal_move`: actionable set empty before goal unblocked.
- `bridge_too_long`: unblocking requires path longer than max.

Execution-time signal:
- `stagnation`: emitted by orchestrator when execution feedback indicates no meaningful progress on current bridge node.

Escalation guidance (runtime):
- on `no_legal_move` or `bridge_too_long`, propose alternate legal goals nearest learner intent.
- on `stagnation`, reduce load and replan from current mastery snapshot.
- runtime mapping is defined in `multi_agent_runtime_v0.2.md` and versioned in `multi_agent_runtime_v0.2.1_delta.md`.

## 11. Decision Trace Requirements

Every bridge decision trace must include:
- `policy_version` (`1.0.1`)
- `goal_node`
- `bridge_path`
- `estimated_events`
- `candidate_count`
- `agent_selection_count`
- `fallback_selection_count`
- objective breakdown for selected nodes
- applied limits (`MAX_BRIDGE_PATH_LEN`, `D_max`)
- planning error code/reason when planning fails
- execution signal code/reason when execution halts bridge progress

Safety rewrite retries belong to turn-level trace metadata (runtime spec) and are not separate bridge traces.
Bridge metadata is stored as a canonical `DecisionTrace` extension block (for example `resolution.extensions.bridge`), not as a separate incompatible trace document.

Additional required trace fields:
- actionable candidate set per step
- deterministic ranked candidates per step (with objective scores)
- `selection_source` per step (`agent` or `deterministic_fallback`)
- when `selection_source=agent`, agent rationale and fallback comparator score
- when agent selection rejected, explicit rejection reason
- when low-confidence completion path is used, `low_confidence_completion=true`

## 12. Hybrid Planning Pseudocode

```text
function plan_bridge(req):
  validate_goal(req.goal_node)
  if goal_unblocked(req.goal_node):
    return plan([goal_node])

  M_sim = copy(learner_mastery)
  path = []

  while not goal_unblocked_under(M_sim) and len(path) < MAX_BRIDGE_PATH_LEN - 1:
    A = actionable_unmet_nodes_under(M_sim)
    if A is empty:
      return planning_error(no_legal_move)

    scored = deterministic_rank(A, J, tie_breaks)
    proposed = agent_select_or_none(A, scored, context)
    if proposed in A:
      n_star = proposed
      selection_source = agent
    else:
      n_star = scored[0].node
      selection_source = deterministic_fallback

    if n_star not in path:
      path.append(n_star)
    M_sim[n_star] = required_threshold_for_descendants(n_star)

  if not goal_unblocked_under(M_sim):
    return planning_error(bridge_too_long)

  path.append(goal_node)
  estimate = estimate_events(path)
  return plan(path, estimate, metadata)
```

## 13. Required Tests

- Deterministic fallback: identical inputs with no valid agent selection yield identical bridge path and metadata.
- Legality: every produced path is graph-legal under `requires` constraints.
- Tie-break reproducibility on equal objective scores.
- Agent selection validity: accepted selections are always in actionable set `A`.
- Agent fallback behavior: timeout/invalid selection triggers deterministic fallback path.
- Agent override behavior: a valid agent-selected node in `A` may be accepted even when not top-ranked by deterministic objective.
- Trace completeness: each step records both selected node terms and deterministic ranked candidates for comparator analysis.
- Split prerequisites: multi-branch blocked goals resolve to legal actionable sequence.
- Length bound enforcement (`MAX_BRIDGE_PATH_LEN`).
- Planning error tests for `invalid_goal_missing`, `invalid_goal_retired_or_unavailable`, `no_legal_move`, `bridge_too_long`.
- Execution signal tests for `stagnation`.
- Stagnation trigger test (3 scored events, gain < 0.03).
- Low-confidence completion test (`mastery>=T`, confidence recovery fails, provisional completion at `>=0.45`).
- Estimated event bounds (`1..12`) and monotonicity with mastery gap.

## 14. Constants Table

| Constant | Value | Purpose |
|---|---:|---|
| `DEFAULT_MASTERY_THRESHOLD` | `0.70` | threshold when edge metadata is absent |
| `MAX_BRIDGE_PATH_LEN` | `6` | maximum bridge nodes including goal |
| `D_max` | `MAX_BRIDGE_PATH_LEN` | distance normalization scale (coupled by definition) |
| `CONFIDENCE_STEP_COMPLETE` | `0.55` | minimum confidence to complete bridge step |
| `CONFIDENCE_STEP_COMPLETE_PROVISIONAL` | `0.45` | provisional completion floor after recovery checks |
| `CONFIDENCE_RECOVERY_CHECKS` | `2` | extra scored checks allowed for confidence recovery |
| `STAGNATION_EVENTS` | `3` | scored events before stagnation check |
| `STAGNATION_GAIN_MIN` | `0.03` | minimum mastery gain over stagnation window |
| `EVENT_EST_GAIN_FLOOR` | `0.05` | lower bound on per-event gain for estimate |
| `EVENT_EST_TOTAL_MAX` | `12` | max estimated events for a bridge plan |
| `W_MASTERY_GAP` | `0.38` | objective weight for mastery gap |
| `W_DISTANCE` | `0.22` | objective weight for distance to goal |
| `W_LOAD` | `0.15` | objective weight for load |
| `W_LOW_CONFIDENCE` | `0.15` | objective weight for low confidence |
| `W_FORGETTING_BONUS` | `0.06` | objective weight bonus for forgetting risk |
| `W_INTEREST_BONUS` | `0.04` | objective weight bonus for learner interest |
