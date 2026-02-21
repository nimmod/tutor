# Multi-Agent Tutor Runtime Specification

Version: 0.2.0
Status: Locked for implementation
Last updated: 2026-02-20
Locked at: 2026-02-20
Depends on: canonical_schema_v0.1.1.md

## 1. Purpose

Define the runtime multi-agent layer between learner and curriculum content.

Runtime responsibilities:
- choose one legal next action per turn
- preserve learner agency while honoring dependency-aware sequencing
- emit append-only events and decision trace metadata
- keep responses low cognitive load for the default learner profile

Schema responsibilities remain in canonical schema.

## 2. Non-Negotiable Constraints

- Graph legality is mandatory: no node/action outside deterministic validation.
- Turn commits are atomic: response + events + trace commit together, or none commit.
- Replay reproduces deterministic artifacts from view basis and projection versions, then revalidates trace-recorded agent selections for legality.
- Timeline remains append-only and immutable.

## 3. Agent Set

- `orchestrator`: owns turn lifecycle, arbitration, retries, commit.
- `learner_modeler`: projects learner view.
- `navigator`: proposes legal next-node options.
- `bridge_planner`: proposes prerequisite bridge path for blocked intent.
- `pedagogy`: drafts instruction/check interaction for selected mode.
- `assessor`: interprets learner response into evidence.
- `safety_policy`: hard gate for safety/compliance rules.
- `response_editor`: enforces cognitive-load output constraints.

## 4. Turn I/O Contract

```yaml
TutorTurnRequest:
  learner_id: string
  curriculum_id: string
  learner_input: string            # may be empty
  as_of: timestamp
  learner_profile:
    readability_profile: default_13
  ui_context:
    session_id: string
    current_mode: optional

TutorTurnResponse:
  mode: learn | practice | check | reflect | bridge
  selected_node: node_id
  learner_message:                # ordered; order is semantic
    - string
    - string
  explicit_next_action: string    # must match one options item
  options:
    - string
    - string
  events_to_append:               # event intents only; no sequence_no
    - event_intent
  decision_trace: DecisionTrace
```

Empty-input rule:
- If `learner_input` is empty or whitespace-only, tutor initiates.
- `navigator` selects best entry node.
- Default mode is `learn`.
- No `attempt` event is emitted until learner produces assessable evidence.

## 5. Orchestration and Arbitration

Execution order:
1. `learner_modeler` builds view.
2. `navigator` proposes 1-3 candidate nodes.
3. If blocked by prerequisites, `bridge_planner` proposes legal bridge.
4. `pedagogy` drafts response for selected node + mode.
5. `assessor` proposes evidence mapping for this turn.
6. `safety_policy` validates output.
7. `response_editor` applies cognitive-load constraints.
8. `orchestrator` commits response, events, and trace atomically.

Tie-break priority (strict):
1. safety pass
2. graph legality pass
3. prerequisite confidence
4. learner curiosity/intent
5. progression efficiency

If still unresolved, choose the safest legal bridge step.

## 6. Mode to Event Mapping

| Mode | Primary event type | Optional secondary |
|---|---|---|
| `learn` | none | `hint` |
| `practice` | `attempt` | `hint` |
| `check` | `attempt` | `reflection` |
| `reflect` | `reflection` | none |
| `bridge` | `bridge` | `attempt` |

Normative mapping notes:
- `learn` mode may emit no event.
- `correction` is not emitted by normal tutor turns.

## 7. events_to_append Contract

- Payload contains event intents only.
- Persistence layer assigns `sequence_no`.
- Cardinality per turn: `0..2`.
- Allowed types in runtime turn path: `attempt | hint | skip | bridge | reflection`.
- `correction` is out-of-band (admin/system workflow).

Consistency check with mode mapping:
- `bridge` can emit `bridge + attempt` (2).
- `check` can emit `attempt + reflection` (2).
- `learn` emits `hint` or none (0..1).

## 8. Safety and Retry Model

- `safety_policy` is a hard gate.
- On failure, orchestrator requests rewrite from `pedagogy` and `response_editor`.
- Retry limit: 2 rewrites (3 total attempts including initial).
- If all fail, return `TutorTurnError(code=safety_blocked)`.

Trace requirement:
- Safety retries are stored on the same turn trace, not split traces.

```yaml
safety_retry:
  attempts: int                  # 0..2 rewrite attempts
  failure_reasons: [string]
  final_pass: boolean
```

## 9. Error Model

```yaml
TutorTurnError:
  code: no_legal_move | bridge_too_long | goal_unavailable | safety_blocked | agent_timeout | internal_error
  message: string
  safe_fallback_message: string
  retryable: boolean
```

Bridge planner mapping:
- `invalid_goal_missing` -> `TutorTurnError(code=internal_error)`
- `invalid_goal_retired_or_unavailable` -> `TutorTurnError(code=goal_unavailable)`
- `no_legal_move` -> `TutorTurnError(code=no_legal_move)`
- `bridge_too_long` -> `TutorTurnError(code=bridge_too_long)`

Execution signal handling:
- `stagnation` is an execution signal, not a default turn error.
- On `stagnation`, orchestrator replans or shifts mode and should return a normal `TutorTurnResponse`.
- If replanning fails, return the mapped planning error as above.
- Stagnation handling must be annotated on the same turn trace with:
  - `execution_signal: stagnation`
  - `replan_triggered: true`

Failure behavior:
- No partial commit on error.
- No events or trace are persisted if turn fails atomically.

## 10. Session Semantics

- `session_id` is a UI grouping key only in v0.
- Session is not an authoritative learning-state store.
- Authoritative state remains timeline + projection.

## 11. Cognitive-Load Policy (v0)

Single hardcoded profile in v0:
- `default_13`

Output constraints:
- max 2 short paragraphs
- max 1 new concept per turn
- always include explicit next action
- prefer concise bullets/checklist wording
- blocked state explained in one sentence + bridge path

## 12. Reproducibility and Trace Basis

Each trace must include:
- `curriculum_version`
- `last_event_sequence_no`
- `as_of`
- `projection_version`
- `projection_components.scoring_model_version`

Replay contract:
- same deterministic inputs and versions produce the same deterministic artifacts (projection outputs, legal candidate sets, deterministic fallback rankings, and deterministic event-intent validation outcomes).
- agent selections are replayed from recorded trace and revalidated against those artifacts; they are not required to be re-generated identically by inference.
- within one turn, `as_of` must match across `TutorTurnRequest.as_of`, projection input, bridge-planning input (if invoked), and `DecisionTrace.view_basis.as_of`.

Replay revalidation failure behavior:
- if replay context cannot reconstruct recorded basis/version scope, emit `version_scope_mismatch`.
- strict mode: halt replay with error.
- audit mode: emit warning and continue diagnostics without asserting equivalence.

## 13. Invariants vs Product Metrics

Invariants (must always hold):
- selected node is legal
- atomic commit integrity
- deterministic replay reproducibility from view basis plus legality revalidation of trace-recorded agent decisions

Product metrics (optimize over time):
- bridge completion rate
- learner drop-off per N turns
- median response length/readability compliance

## 14. Implementation Checklist

- [ ] Runtime request/response schema
- [ ] Orchestrator with strict tie-break order
- [ ] Mode-to-event mapper
- [ ] Event intent validator (`0..2`, allowed types)
- [ ] Safety retry loop and trace metadata
- [ ] TutorTurnError handling and atomic rollback
- [ ] Bridge planner planning-error to runtime-error mapping
- [ ] Stagnation replan handling and trace annotations
- [ ] Cognitive-load formatter for `default_13`
- [ ] Replay tests pinned to view basis
- [ ] No-partial-commit integration tests
