# Canonical Schema Handoff

Last updated: 2026-02-18
Status: Draft for implementation
Owner: Content system rewrite

## 1. Purpose
This document hands off the canonical schema direction for the new content system.

The goal is to replace the current builder-centric flow with a model-centric flow where:
- curriculum structure is explicit and dependency-aware
- learner progress is first-class
- multi-agent orchestration is supported
- text ingest/export is supported for external authoring

## 2. Scope
In scope:
- canonical package structure
- node and edge model
- learner progress representation
- agent decision trace representation
- deterministic validation boundaries
- ingest/export contract

Out of scope:
- final UI behavior
- prompt templates for each agent
- scoring algorithm details

## 3. Design Principles
- Graph is a constraint and memory substrate, not the sole decision engine.
- Multi-agent orchestration proposes actions; graph guardrails validate actions.
- Learner progress must be reconstructable from immutable events.
- Text round-trip must be stable: import -> normalize -> export -> import.
- Schema versioning is mandatory.

## 4. Canonical Package Model
Top-level document: `LearningGraphPackage v1`

Required top-level keys:
- `spec_version`
- `curriculum`
- `learner_state`
- `events`
- `decision_traces`

### 4.1 `curriculum`
Represents shared subject structure.

Required fields:
- `subject_id`
- `subject_name`
- `nodes`
- `edges`
- `metadata`

### 4.2 `learner_state`
Represents current snapshot for one learner in one subject.

Required fields:
- `learner_id`
- `subject_id`
- `state_by_node`
- `updated_at`

### 4.3 `events`
Append-only event stream for progress updates and replay.

### 4.4 `decision_traces`
Append-only record of multi-agent recommendations, guardrail checks, and final action.

## 5. Node Model
Each node has:
- `id`
- `kind`: `knowledge` | `skill` | `exercise`
- `label`
- optional metadata (`description`, `difficulty`, `estimated_minutes`)

Interpretation:
- `knowledge`: conceptual understanding targets
- `skill`: reusable capabilities
- `exercise`: concrete tasks that assess or practice knowledge/skills

## 6. Edge Model
Each edge has:
- `id`
- `relation`
- `source_id`
- `target_id`
- optional `strength`, `mastery_threshold`, `notes`

Allowed `relation` values:
- `requires_knowledge`
- `requires_skill`
- `supports`
- `assessed_by`
- `practices`

## 7. Learner Progress Model
`state_by_node[node_id]` should track, at minimum:
- `mastery` (0..1)
- `confidence` (0..1)
- `status`
- `attempts_count`

Recommended additional fields:
- `interest_signal` (0..1)
- `forgetting_risk` (0..1)
- `last_seen_at`
- `last_mastered_at`

Allowed `status` values:
- `locked`
- `ready`
- `bridge_required`
- `in_progress`
- `mastered`
- `maintenance`

## 8. Event Model
Each `LearningEvent` includes:
- identity: `event_id`, `timestamp`, `learner_id`, `subject_id`, `node_id`
- type: `event_type`
- outcome and evidence (`outcome`, `scores`)
- computed effect (`delta`)

Allowed `event_type` values:
- `practice`
- `assessment`
- `reflection`
- `hint_used`
- `skip`
- `bridge_completed`

## 9. Multi-Agent Decision Trace Model
Each `DecisionTrace` includes:
- candidate nodes considered
- per-agent recommendation with confidence and rationale
- graph validation outcome (`allowed`, `missing_prereqs`)
- final chosen node
- optional bridge plan

Expected agent roles:
- `navigator`
- `curriculum`
- `prereq`
- `pedagogy`
- `assessor`

## 10. Deterministic Validation Rules
These rules are hard constraints.

Graph integrity:
- `requires_knowledge` and `requires_skill` subgraph must be acyclic.
- `source_id` and `target_id` must reference existing nodes.

Type semantics:
- `requires_knowledge` source node must be `knowledge`.
- `requires_skill` source node must be `skill`.
- `assessed_by` must be `skill -> exercise`.
- `practices` must be `exercise -> skill` or `exercise -> knowledge`.

Progress semantics:
- `mastery`, `confidence`, `interest_signal`, `forgetting_risk` must be clamped to 0..1.
- `attempts_count` must be non-negative.

Decision semantics:
- if `graph_validation.allowed=false`, `final_choice` must include a `bridge_plan`.

## 11. Agentic + Graph Boundary
Deterministic layer responsibilities:
- validate legal moves
- compute missing prerequisites
- enforce threshold gates

Agentic layer responsibilities:
- propose next options
- optimize for learner interest, fatigue, and long-term retention
- generate bridge paths when curiosity jump conflicts with prerequisites

Execution rule:
- final action is only accepted if deterministic guardrail validation passes

## 12. Ingest/Export Contract
### Ingest
Input formats:
- canonical JSON
- editable YAML (recommended authoring format)

Ingest pipeline:
1. parse
2. schema validation
3. semantic validation
4. normalization
5. persistence

### Export
Output formats:
- canonical JSON
- YAML (human-editable)
- optional Markdown summary

Round-trip requirement:
- import -> normalize -> export -> import must preserve graph semantics and stable IDs

## 13. Persistence Guidance
Use separate persistence concerns:
- curriculum spec snapshots
- learner state snapshots
- immutable events
- immutable decision traces

Recommended pattern:
- store full canonical documents for versioned auditability
- store derived indexes for runtime query speed

## 14. Migration Guidance
Migration phases:
1. freeze legacy builder feature set
2. build import adapter from existing subject/build artifacts into canonical package
3. run migration in review mode (no silent overwrite)
4. validate migrated packages with semantic checks
5. switch runtime reads to canonical package

Do not:
- delete legacy tables before migration verification
- allow runtime to depend on partially migrated subjects

## 15. Testing Requirements
Required tests:
- schema conformance tests
- semantic rule tests
- DAG/cycle tests
- round-trip tests across JSON and YAML
- migration fixture tests
- runtime guardrail tests for illegal transitions

## 16. Open Decisions
Open decisions to lock before implementation:
- canonical YAML authoring shape
- policy for allowed cycles in non-prereq relations (`supports`, `practices`)
- mastery threshold defaults per edge relation
- decision trace retention policy
- event schema for raw learner evidence payload size limits

## 17. Implementation Checklist
- add versioned schema files under `/schema/`
- add parser + semantic validator module
- add normalization module
- add import/export API endpoints
- add migration adapter
- add test fixtures and contract tests
- add feature flag for legacy builder decommission path

