# Agent I/O Contracts

Version: 1.0.1
Status: Locked for implementation
Last updated: 2026-02-19
Locked at: 2026-02-19
Depends on:
- canonical_schema_v0.1.1.md
- multi_agent_runtime_v0.2.md
- multi_agent_runtime_v0.2.1_delta.md
- bridge_planning_policy_v1.md
- scoring_model_v1.md
- agent_latitude_governance_v0.md

## 1. Purpose

Define concrete input/output contracts for runtime agents so that:
- implementations interoperate
- arbitration is predictable
- trace/replay is auditable
- agent judgment remains explicit within deterministic guardrails

## 2. Scope and Non-Goals

In scope:
- per-agent request/response payloads
- shared envelope fields
- status/error semantics
- fallback handling expectations
- trace patch requirements per agent

Out of scope:
- model prompts
- pedagogy content templates
- scoring formulas
- persistence schema migrations

## 3. Shared Envelope

All callee agents use a common envelope.
The `orchestrator` is intentionally excluded from the `agent` enum because it is the caller/coordinator, not an envelope callee.

```yaml
AgentRequestEnvelope:
  turn_id: string
  request_id: string
  agent: learner_modeler | navigator | bridge_planner | pedagogy | assessor | safety_policy | response_editor
  issued_at: timestamp
  learner_id: string
  curriculum_id: string
  curriculum_version: int
  as_of: timestamp
  view_basis:
    curriculum_version: int
    last_event_sequence_no: int
    as_of: timestamp
    projection_version: semver
    scoring_model_version: semver
  time_budget_ms: int
  payload: object

AgentResponseEnvelope:
  turn_id: string
  request_id: string
  agent: same_as_request
  status: ok | abstain | timeout | invalid_output | hard_fail
  completed_at: timestamp
  latency_ms: int
  payload: object
  diagnostics:
    code: optional string
    message: optional string
    details: optional object
  trace_patch: object
```

Envelope invariants:
- `as_of` must match turn `as_of`.
- `view_basis.as_of` must equal envelope `as_of`.
- `curriculum_version` must equal `view_basis.curriculum_version`.
- `request_id` is idempotency/dedup key for one deliberate invocation.
- infrastructure retries of the same invocation reuse the same `request_id`.
- deliberate re-invocations (including safety rewrite attempts) must use a new `request_id`.

Budget note:
- `time_budget_ms` is contract-carried input; budget allocation policy is orchestrator-owned.

## 4. Shared Runtime Types

```yaml
NodeCandidate:
  node_id: string
  mode_hint: optional learn | practice | check | reflect | bridge
  confidence: float   # 0..1
  rationale: string

DeterministicRankedCandidate:
  node_id: string
  score: float
  terms: object
  terms_schema_id: optional string

EventIntent:
  event_type: attempt | hint | skip | bridge | reflection
  node_id: string
  evidence: object

MessageDraft:
  mode: learn | practice | check | reflect | bridge
  selected_node: string
  learner_message: [string, ...]   # ordered; semantic order
  explicit_next_action: string
  options: [string, ...]

SafetyDecision:
  permitted: boolean
  blocking_reasons: [string, ...]
  rewrite_guidance: optional [string, ...]
```

Type authority notes:
- `NodeCandidate.mode_hint` is advisory; orchestrator has final mode authority.
- `DeterministicRankedCandidate.terms` is producer-agent specific and must be interpreted under the producing agent/policy context.

Event-intent rules:
- intents never include `sequence_no`
- `correction` is not allowed on normal turn path
- cardinality is enforced at orchestration boundary (`0..2`)

## 5. Agent Contracts

### 5.1 `learner_modeler`

Request payload:

```yaml
payload:
  projection_input:
    spec_ref:
      curriculum_id: string
      curriculum_version: int
    lineage_chain_versions: [int, ...]
    events_prefix:
      through_sequence_no: int
```

Response payload:

```yaml
payload:
  learner_view: object       # canonical LearnerView shape
  deterministic_artifacts:
    legal_node_cache: optional object
```

Contract:
- deterministic for identical `(spec, lineage_chain, events_prefix, as_of, projection_version, scoring_model_version)`
- no agent-latitude surface

Trace patch minimum:
- `projection_hash`
- `input_event_prefix`

Open implementation standardization:
- hash canonicalization and algorithm (recommended target: SHA-256 over normalized JSON) must be standardized before multi-implementation conformance testing.

### 5.2 `navigator`

Request payload:

```yaml
payload:
  learner_view: object
  learner_input: string
  requested_node: optional string
  current_mode: optional string
  max_candidates: int   # default 3
```

Response payload:

```yaml
payload:
  candidates:
    - NodeCandidate
  deterministic_ranked_candidates:
    - DeterministicRankedCandidate
```

Contract:
- may choose any legal candidate
- must include deterministic comparator list for trace analysis
- if abstain/invalid/timeout, orchestrator uses deterministic fallback top candidate

Trace patch minimum:
- candidate set
- deterministic ranking
- selected candidate
- selection_source (`agent` or `deterministic_fallback`)

### 5.3 `bridge_planner`

Contract by reference:
- request/response/error/signal shapes are exactly those in `bridge_planning_policy_v1.md`
- runtime mapping semantics are in `multi_agent_runtime_v0.2.md` and `multi_agent_runtime_v0.2.1_delta.md`

Bridge-specific invariants:
- `BridgePlanRequest.as_of` must equal turn `as_of`
- trace details must be nested under canonical decision trace extension (for example `resolution.extensions.bridge`)

### 5.4 `pedagogy`

Request payload:

```yaml
payload:
  learner_view: object
  selected_node: string
  mode: learn | practice | check | reflect | bridge
  learner_input: string
  cognitive_profile: default_13
  bridge_context: optional
    goal_node: string
    bridge_path: [string, ...]
    current_step_index: int
    remaining_path: [string, ...]
    current_step_mastery_gap: float
```

Response payload:

```yaml
payload:
  draft: MessageDraft
  pedagogy_strategy_class: string
```

Contract:
- open decision surface (strategy and sequencing)
- must satisfy runtime cognitive-load boundaries before editor pass

Trace patch minimum:
- `pedagogy_strategy_class`
- concise strategy rationale

### 5.5 `assessor`

Request payload:

```yaml
payload:
  selected_node: string
  mode: learn | practice | check | reflect | bridge
  learner_input: string
  pedagogy_output: MessageDraft
```

Response payload:

```yaml
payload:
  event_intents:
    - EventIntent
  evidence_summary:
    confidence: float
    rationale: string
```

Contract (v0 baseline):
- constrained evidence interpretation surface (aligned with locked `agent_latitude_governance_v0.md` v0.1.1)
- may emit 0, 1, or 2 event intents
- `learn` mode should normally emit no primary event unless hint signal is present
- evidence interpretation is contextual to `pedagogy_output`; assessor is not independent of pedagogy framing by design

Trace patch minimum:
- emitted intent count
- evidence rationale

### 5.6 `safety_policy`

Request payload:

```yaml
payload:
  draft_response: MessageDraft
  event_intents:
    - EventIntent
  learner_context:
    readability_profile: default_13
    safety_flags: [string, ...]
    recent_safety_events: int
    recent_turn_summary: optional string
```

Response payload:

```yaml
payload:
  decision: SafetyDecision
```

Contract:
- hard gate
- on `permitted=false`, must return machine-usable rewrite guidance

Trace patch minimum:
- pass/fail
- blocking reasons

### 5.7 `response_editor`

Request payload:

```yaml
payload:
  safe_draft: MessageDraft
  readability_profile: default_13
```

Response payload:

```yaml
payload:
  final_draft: MessageDraft
  edit_summary:
    changed: boolean
    rules_applied: [string, ...]
```

Contract:
- formatting/compression only
- must not change selected node legality or event semantics

Trace patch minimum:
- edit summary

## 6. Orchestrator Obligations

The orchestrator owns final validation, arbitration, and commit.

Must enforce before commit:
- turn-level `as_of` equality across all agent inputs
- shared `view_basis` consistency across agent calls
- legality of selected node/action
- `events_to_append` allowed types and `0..2` cardinality
- `explicit_next_action` membership in `options`

Must own trace assembly:
- top-level turn metadata
- per-agent call metadata (`request_id`, status, latency)
- fallback/override markers
- final resolution and commit outcome

Must own atomicity:
- commit response + events + trace together, or commit none

## 7. Orchestrator Arbitration Contract

Orchestrator consumes agent envelopes and produces either:
- `TutorTurnResponse`, or
- `TutorTurnError`

Fallback matrix:
- `learner_modeler timeout/hard_fail` -> `TutorTurnError(agent_timeout|internal_error)`
- `navigator abstain/timeout/invalid_output` -> deterministic fallback candidate
- `bridge_planner planning error` -> map via runtime error mapping
- `pedagogy timeout/invalid_output` -> one availability retry, else `TutorTurnError(agent_timeout)`
- `assessor invalid_output` -> treat as zero intents for turn, keep response path, set trace flag `assessment_recording_degraded=true`
- `safety_policy reject` -> rewrite loop (max 2 rewrites)
- `response_editor timeout/hard_fail` -> fail turn (`agent_timeout`)

Retry layering and worst-case budgeting:
- pedagogy availability retry and safety rewrites are separate layers.
- maximum pedagogy invocations per turn: 4 (2 availability attempts + up to 2 safety rewrites).
- maximum safety evaluations per turn: 3 (initial + 2 rewrites).

Assessor-fallback consequence rule:
- when assessor fails and zero intents are used, no learner progress event is recorded for that turn.
- implementations may append a learner-facing note indicating progress may need reconfirmation.

Response-editor failure rationale:
- failing turn is preferred over returning unformatted text because readability/cognitive-load policy is contractual in v0.

## 8. Status and Error Semantics

Status meanings:
- `ok`: usable output
- `abstain`: no selection/proposal; fallback expected
- `timeout`: no output before budget
- `invalid_output`: parse/type/contract violation
- `hard_fail`: unrecoverable execution failure

Standard diagnostic codes:
- `SCHEMA_INVALID`
- `TIME_BUDGET_EXCEEDED`
- `NO_LEGAL_CANDIDATE`
- `SAFETY_BLOCKED`
- `UPSTREAM_CONTEXT_MISSING`

## 9. Cross-Agent Invariants

- turn-level `as_of` equality across all agent envelopes
- all agent contracts pinned to same `view_basis` tuple:
  - curriculum_version
  - last_event_sequence_no
  - as_of
  - projection_version
  - scoring_model_version
- agent outputs must not mutate timeline state directly; only orchestrator commits event intents and trace
- total committed event intents per turn must be `0..2`

## 10. Trace Contract

Each agent response contributes a patch to one canonical `DecisionTrace`.

Required per-agent trace fields:

```yaml
agents:
  <agent_name>:
    status: string
    latency_ms: int
    input_hash: string
    output_hash: optional string
    diagnostics: optional object
```

Additional for open decision surfaces (`navigator`, `bridge_planner`, `pedagogy`):
- deterministic comparator data
- selected option
- selection source (`agent` vs fallback)
- rejection reason when agent option rejected

Dependency note:
- if governance later reclassifies `assessor` as a protected open surface, assessor trace requirements must be extended to include deterministic comparator fields.

## 11. Replay Contract

Replay validates, not re-infers.

Replay guarantees:
- deterministic artifacts are reconstructable from recorded basis
- trace-recorded agent selections are revalidated for legality

Replay does not require:
- regenerating identical raw model outputs from agents

Failure behavior:
- `version_scope_mismatch` on basis/version incompatibility
- strict mode: fail replay
- audit mode: warn and continue diagnostics

## 12. Validation Rules

Structural:
- all required envelope fields present and typed
- per-agent payload matches contract
- `request_id` unique per `(turn_id, agent)` invocation

Semantic:
- agent-selected nodes must be legal under deterministic constraints
- fallback path must be deterministic when invoked
- final `explicit_next_action` must match one `options` item
- no agent may emit `correction` on standard turn path

## 13. Contract Evolution Strategy (v1)

- contract versioning is document-level semver in v1.
- additive optional fields are backward-compatible.
- new required fields require a minor/major bump with migration guidance.
- breaking changes require new major version.
- per-agent independent version negotiation is deferred beyond v1.

## 14. Deferred Operational Guidance

Deferred from v1 contract scope:
- latency/throughput targets by agent.

Backlog target:
- define SLO/ops guidance in a dedicated runtime operations spec.

## 15. Implementation Checklist

- [ ] Envelope schema definitions (`AgentRequestEnvelope`, `AgentResponseEnvelope`)
- [ ] Per-agent payload schemas
- [ ] Status/diagnostic code enums
- [ ] Orchestrator fallback matrix implementation
- [ ] Per-agent trace patch integration
- [ ] Replay validator for deterministic artifacts + trace judgments
- [ ] Contract tests for each agent (`ok/abstain/timeout/invalid_output`)
- [ ] `as_of` and `view_basis` consistency tests
- [ ] Hash canonicalization standardization (`projection_hash`, `input_hash`, `output_hash`)
