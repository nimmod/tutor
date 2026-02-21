# Canonical Schema for the Learning Graph System

**Version:** 0.1.1
**Status:** Locked for implementation
**Last updated:** 2026-02-20
**Locked at:** 2026-02-20

---

## Core Idea

A curriculum is a directed graph of things worth knowing and being able to do. A learner moves through that graph over time. Agents propose where the learner should go next. The graph constrains what is legal. Everything that happens is recorded as an immutable event, and every other view of the learner's state is derived from those events.

Three rules govern the system:

1. **Events are truth.** All learner state is a projection of the event stream. There is no independently mutable state.
2. **Agents propose, the graph constrains.** No action is executed unless it passes deterministic validation against the curriculum graph.
3. **Round-trip stability.** Import → normalize → export → import preserves semantics and identity.

---

## 1. Document Model

There is no single bundled package. The system has four independent document types with explicit references between them.

```
CurriculumSpec          one per subject, versioned
  ↑ references
LearnerTimeline         one per (learner, curriculum)
  ├── events[]          append-only, immutable
  └── traces[]          append-only, immutable

LearnerView             derived (materialized projection of a timeline)
```

### 1.1 CurriculumSpec

```yaml
spec_version: "0.1.1"
curriculum_id: "calc-101"
curriculum_version: 3          # monotonic integer
name: "Single-Variable Calculus"
nodes: [...]
edges: [...]
lineage:                       # required for curriculum_version > 1
  from_curriculum_version: 2
  mappings: [...]
metadata:
  authors: [...]
  created_at: ...
  description: ...
```

A `CurriculumSpec` is immutable once published. Edits produce a new `curriculum_version`. Learner timelines reference a curriculum by `curriculum_id` and track their current version separately (see §1.2).

### 1.2 LearnerTimeline

```yaml
learner_id: "u-4829"
curriculum_id: "calc-101"
current_curriculum_version: 3
events: [...]
traces: [...]
```

There is one `LearnerTimeline` per `(learner, curriculum)` — not per curriculum version. As the curriculum evolves, the timeline continues with an unbroken `sequence_no` sequence. The `current_curriculum_version` field tracks which version the learner is presently working against; historical events may reference earlier versions, reinterpreted through lineage mappings (§8).

This is the authoritative record for one learner in one curriculum. Everything else — mastery scores, status, recommendations — is computed from this.

Events and traces are append-only and immutable. Once committed, an entry's fields are frozen. No updates, deletes, or soft-deletes are permitted. If an event was recorded in error, a `correction` event is appended referencing the original.

### 1.3 LearnerView (derived, never authored)

```yaml
learner_id: "u-4829"
curriculum_id: "calc-101"
curriculum_version: 3
projected_at: "2026-02-18T14:32:00Z"
last_event_sequence_no: 47
as_of: "2026-02-18T14:32:00Z"
projection_version: "1.0.0"
projection_components:
  scoring_model_version: "<current_scoring_model_version>"
nodes:
  "limits-intuition":
    mastery: 0.82
    confidence: 0.75
    attempts: 6
    interest: 0.9
    forgetting_risk: 0.15
    last_seen_at: "2026-02-17T09:00:00Z"
    disposition: achieved        # computed, see §5
```

A `LearnerView` is a pure function: `project(spec, lineage_chain, events, as_of) → LearnerView` (see §5 for full signature). It is cached for performance but never the source of truth. If the projection logic changes, all views can be recomputed from events.

`projection_version` identifies the version of the projection contract. `projection_components.scoring_model_version` identifies the scoring sub-component used. Both are required so that cached views can be invalidated when either changes. `last_event_sequence_no` records the highest processed sequence number, enabling incremental recomputation. `as_of` records the reference timestamp used for time-dependent computations; it may differ from `projected_at` (which records when the computation ran) in batch recomputation or backfill scenarios. Two views with identical `last_event_sequence_no` but different `as_of` values may produce different decay-related fields; this is correct behavior, not a consistency error.

---

## 2. Node Model

A node represents one atomic thing a learner can understand, do, or attempt.

```yaml
id: "limits-intuition"
kind: knowledge | skill | exercise | milestone
label: "Intuition for Limits"
metadata:                      # all optional
  description: ...
  difficulty: 0..1
  estimated_minutes: 15
```

**Kinds and their meaning:**

| Kind | Represents | Can be prerequisite? | Can be assessed? |
|---|---|---|---|
| `knowledge` | A concept to understand | Yes | Via exercises |
| `skill` | A reusable capability | Yes | Via exercises |
| `exercise` | A concrete task | No | It *is* the assessment |
| `milestone` | Completion of a subgraph | No | Derived automatically |

`milestone` nodes have no independent content. A milestone's mastery is defined as the minimum mastery of its constituent nodes (specified via `comprises` edges). This keeps the node kind vocabulary small while allowing composite goals.

---

## 3. Edge Model

An edge is a typed, directed relationship between two nodes.

```yaml
id: "e-012"
relation: ...
source: "node-id"
target: "node-id"
metadata:                      # all optional
  mastery_threshold: 0.7       # minimum source mastery to unlock target
  notes: ...
```

### Relation algebra

The legal relations are defined by the kinds they connect. The relation *is* the pair of kinds plus the semantic direction.

| Relation | Source kind | Target kind | Meaning |
|---|---|---|---|
| `requires` | knowledge \| skill | knowledge \| skill | Target depends on source |
| `assessed_by` | knowledge \| skill | exercise | Exercise assesses the source |
| `practices` | exercise | knowledge \| skill | Exercise builds toward the target |
| `comprises` | milestone | knowledge \| skill | Milestone includes this node |
| `supports` | any | any | Soft pedagogical affinity (no constraint force) |

This table is the **complete** type-checking rule. An edge is valid if and only if its `(relation, source.kind, target.kind)` triple appears in this table. No additional prose rules are needed.

**Constraint rules by relation:**

- `requires` subgraph must be a DAG (acyclic).
- `comprises` subgraph must be a DAG.
- `supports` may contain cycles (it carries no constraint force).
- `practices` and `assessed_by` may contain cycles (an exercise can practice a skill that is assessed by another exercise).

**Semantic warning:**

If an exercise has an `assessed_by` relationship with a node but no `practices` or `supports` relationship with the same node, the validator emits a `PEDAGOGY_WEAK_LINK` warning. This suggests the curriculum author believes an exercise assesses something it has no pedagogical connection to. This is not an error — it is a signal for review.

---

## 4. Event Model

Events are the single source of truth for everything that happens to a learner.

```yaml
event_id: "evt-0047"
sequence_no: 47
timestamp: "2026-02-18T14:30:00Z"
learner_id: "u-4829"
curriculum_id: "calc-101"
curriculum_version_at_event: 3    # version in effect when event occurred
node_id: "limits-epsilon-delta"   # required for all types except correction
event_type: attempt | hint | skip | bridge | reflection | correction
evidence:
  score: 0.85
  duration_seconds: 240
  hints_used: 1
  raw: { ... }               # opaque payload, max 8KB
```

### Ordering

`sequence_no` is required on every event and is the sole ordering key for projection. It is assigned by the persistence layer at write time; clients may not supply an authoritative `sequence_no`. Sequence numbers are strictly increasing and unique within a timeline; gaps are permitted (abandoned writes or allocation retries may leave gaps, which are harmless to the projection fold). `timestamp` is retained as non-authoritative metadata for display and debugging.

`sequence_no` is scoped to a `LearnerTimeline` and never resets, including across curriculum version transitions mediated by lineage mappings.

### Event types

| Type | Meaning | Affects mastery? |
|---|---|---|
| `attempt` | Learner tried an exercise or practiced a skill | Yes |
| `hint` | Learner requested help | Yes (minor negative) |
| `skip` | Learner chose to skip | No (but signals disengagement) |
| `bridge` | Learner completed a remedial path | Yes |
| `reflection` | Learner self-assessed understanding | Optionally |
| `correction` | Corrects or nullifies a prior event | Defined by projection contract |

Events carry raw evidence but no computed effects. The projection function (§5) computes mastery deltas. This means the scoring algorithm can change without rewriting history.

### Correction events

Correction events amend the record without mutating history.

```yaml
event_type: correction
evidence:
  correction_type: duplicate | evidence_override | scoring_error | administrative
  target_event_id: "evt-0042"
  reason: "duplicate write from client retry"
  raw: {...}
```

- `correction_type` is required and machine-parseable.
- `target_event_id` must reference an existing event in the same timeline.
- `node_id` is optional on correction events. If provided, it must equal the target event's `node_id`.
- Handling of corrections during projection must be defined by the `projection_version` contract (e.g., `nullify_target` or `supersede_target_evidence`), so that replay is deterministic across implementations.

---

## 5. Projection Function

The `LearnerView` is defined by a projection function with this signature:

```
project(spec: CurriculumSpec, lineage_chain: CurriculumSpec[], events: LearnerEvent[], as_of: timestamp) → LearnerView
```

`as_of` is the reference timestamp for all time-dependent computations (decay curves, `forgetting_risk`, `decaying` disposition). It is required in the canonical projection contract. Convenience wrappers may allow omitted `as_of`, but must resolve it to a concrete timestamp before invoking the canonical projection.

**Reproducibility contract:** identical `(spec, lineage_chain, events, as_of, projection_version, scoring_model_version)` must produce identical projection outputs and deterministic validation artifacts.

Deterministic validation artifacts include:
- legal candidate sets derived from the graph and projected learner state
- deterministic fallback rankings/objective breakdowns where a policy defines them
- legality and disposition validation results

Agent proposals/selections are trace-recorded judgments. Replay reuses recorded judgments and verifies their legality against deterministic artifacts; replay does not require regenerating identical agent outputs by inference.

The projection is a left fold over the event stream, ordered by `sequence_no`. Each event carries `curriculum_version_at_event`, which may differ from the current spec version. The projection resolves historical node IDs to current nodes by walking the lineage chain — an ordered sequence of `CurriculumSpec` documents from the event's version to the current version. Each spec in the chain provides one hop via its `lineage` block.

To guarantee that the projection can resolve all historical events, each published `CurriculumSpec` must include a `lineage` block if any prior version exists. This ensures a complete chain from any historical version to the current version. Alternatively, an implementation may precompute a transitive lineage closure, but the per-version chain is the normative contract.

For each node, the projection maintains:

| Field | Type | Source |
|---|---|---|
| `mastery` | 0..1 | Computed from events by scoring algorithm |
| `confidence` | 0..1 | Computed from recency, consistency, and attempt count |
| `attempts` | int ≥ 0 | Count of `attempt` events |
| `interest` | 0..1 | Placeholder; not computed by Scoring Model v1. Consumers must default to `0.5` when unavailable. Pending future scoring-model support. |
| `forgetting_risk` | 0..1 | Computed from time since last mastery + decay curve |
| `last_seen_at` | timestamp | Max timestamp of any event on this node |
| `disposition` | enum | Derived from mastery + graph constraints (see below) |

The projection function is versioned. `projection_version` identifies the overall contract. `projection_components.scoring_model_version` identifies the scoring sub-component. Both are recorded on every `LearnerView` and `DecisionTrace` to enable reproducibility and cache invalidation.

The projection contract must define how `correction` events are handled (e.g., nullification vs. evidence supersession). This is a scoring-model concern, not a schema concern, but determinism requires that the behavior is specified per `projection_version`.

### Disposition

Disposition is **always derived**, never stored as ground truth. It answers: "what is the system's current stance toward this learner on this node?"

```
compute_disposition(node, learner_view, spec) → disposition
```

| Disposition | Condition |
|---|---|
| `blocked` | At least one `requires` parent has mastery below threshold |
| `available` | All `requires` parents meet threshold; learner has not yet engaged |
| `in_progress` | Learner has at least one event; mastery < threshold |
| `achieved` | Mastery ≥ threshold |
| `decaying` | Previously achieved; `forgetting_risk` exceeds decay threshold |

Because disposition is computed, it never goes stale and never conflicts with the event stream. Disposition is purely derived from graph constraints and progress state. Agent planning state (such as bridge plan existence) is not an input to disposition. What to *do* about a blocked node is an agent concern, not a schema concern.

---

## 6. Decision Trace Model

When agents propose a next action, the full deliberation is recorded.

```yaml
trace_id: "tr-0012"
timestamp: "2026-02-18T14:31:00Z"
learner_id: "u-4829"
curriculum_id: "calc-101"
curriculum_version: 3
projection_version: "1.0.0"
projection_components:
  scoring_model_version: "<current_scoring_model_version>"
view_basis:
  curriculum_version: 3
  last_event_sequence_no: 47
  as_of: "2026-02-18T14:31:00Z"

# What agents proposed
proposals:
  - agent: navigator
    recommended_node: "integration-by-parts"
    confidence: 0.8
    rationale: "High interest signal, natural next step"
  - agent: prereq
    recommended_node: "integration-substitution"
    confidence: 0.9
    rationale: "integration-by-parts has unmet prerequisite"

# What the graph said
validation:
  target_node: "integration-by-parts"
  permitted: false
  blocking_prerequisites:
    - node: "integration-substitution"
      current_mastery: 0.3
      required_threshold: 0.7

# What was decided
resolution:
  chosen_node: "integration-substitution"
  strategy: bridge
  bridge_plan:
    goal_node: "integration-by-parts"
    bridge_path: ["integration-substitution", "integration-by-parts"]
    estimated_events: 4
    rationale: "Routing through prerequisite to honor learner's interest in by-parts"
```

Every trace records `projection_version`, `projection_components`, and `view_basis` (including `curriculum_version`, `last_event_sequence_no`, and `as_of`) so that the decision can be reproduced against a specific timeline prefix, curriculum snapshot, and reference time.

Within one decision turn, `as_of` must be identical across projection input, bridge-planning input (if bridge planning is invoked), and `DecisionTrace.view_basis.as_of`.

Implementation-specific trace details (for example bridge step-level rankings, selection sources, and fallback comparisons) must be nested as extension metadata under the canonical `DecisionTrace` object (for example under `resolution.extensions.bridge`), not emitted as a parallel trace type.

### Bridge plan schema

A bridge plan is a concrete object, not a string reference:

```yaml
goal_node: "node-id"          # where the learner wanted to go
bridge_path: ["node-id", ...]  # ordered sequence through prerequisites
estimated_events: int          # predicted number of events to complete bridge
rationale: string              # human-readable explanation
```

Bridge plans are **proposals**. They are recorded in the trace but do not modify the curriculum graph. The agent system is free to revise or abandon a bridge plan in subsequent traces.

---

## 7. Validation

Validation has two layers: structural and semantic. Both are deterministic and total. Validation produces two kinds of diagnostics: **errors**, which reject the document, and **warnings**, which flag concerns without rejecting. A document passes validation if and only if it produces zero errors. Warnings are always emitted deterministically — a given document always produces the same set of warnings.

### Structural validation (parseable and well-formed)
- All required fields present and correctly typed
- All `id` fields unique within their collection
- All edge `source`/`target` reference existing node IDs
- `spec_version` is valid semver
- All 0..1 fields are within range
- Event `raw` payload ≤ 8KB
- `Event.sequence_no` required (integer ≥ 1)
- `Event.curriculum_version_at_event` required (integer ≥ 1)
- `LearnerView.projection_version` required (semver string)
- `LearnerView.projection_components.scoring_model_version` required (semver string)
- `LearnerView.last_event_sequence_no` required (integer ≥ 0)
- `LearnerView.as_of` required (ISO 8601 timestamp)
- `DecisionTrace.projection_version` required (semver string)
- `DecisionTrace.projection_components.scoring_model_version` required (semver string)
- `DecisionTrace.curriculum_version` required (integer ≥ 1)
- `DecisionTrace.view_basis.curriculum_version` required (integer ≥ 1)
- `DecisionTrace.view_basis.curriculum_version` must equal `DecisionTrace.curriculum_version`
- `DecisionTrace.view_basis.last_event_sequence_no` required (integer ≥ 0)
- `DecisionTrace.view_basis.as_of` required (ISO 8601 timestamp)
- `event_id` unique within its owning `LearnerTimeline`
- `trace_id` unique within its owning `LearnerTimeline`
- For `event_type=correction`: `evidence.correction_type` required, must be one of `duplicate`, `evidence_override`, `scoring_error`, `administrative`; `evidence.target_event_id` required (string)
- Every event's `learner_id` and `curriculum_id` must match the owning `LearnerTimeline`
- Every trace's `learner_id` and `curriculum_id` must match the owning `LearnerTimeline`
- If `CurriculumSpec.curriculum_version` > 1, `CurriculumSpec.lineage` is required and must match the lineage schema

### Semantic validation (meaningful and consistent)
- Every `(relation, source.kind, target.kind)` triple appears in the relation algebra table (§3)
- `requires` subgraph is acyclic
- `comprises` subgraph is acyclic
- Every `milestone` node has at least one `comprises` edge
- Every `exercise` node has at least one `assessed_by` or `practices` edge
- Projection of event stream produces no out-of-range values
- `mastery_threshold` on edges, if present, is in 0..1
- Timeline event order must be strictly increasing by `sequence_no` with no duplicates (gaps are permitted)
- Projection fold order must use `sequence_no` only (`timestamp` is non-authoritative metadata)
- Existing event fields are immutable after commit
- Existing trace fields are immutable after commit
- Disposition computation must not inspect bridge-plan existence
- `assessed_by` without any `practices` or `supports` linkage from the same exercise to the same target emits warning `PEDAGOGY_WEAK_LINK` (not an error)
- `correction` events must reference an existing prior event in the same timeline
- `node_id` is required for all event types except `correction`, where it is optional
- If a `correction` event provides `node_id`, it must equal the `node_id` of the target event
- If lineage is provided for a version transition, intentional removals must use explicit `retired` mappings (not omission)
- If lineage is provided for a version transition, every prior-version node must resolve via explicit mapping or implicit unchanged-ID carry-forward
- Every `CurriculumSpec` with `CurriculumSpec.curriculum_version` > 1 must include a `lineage` block, ensuring a complete chain from any historical version to the current version
- `lineage.from_curriculum_version` must equal `curriculum_version - 1` (lineage hops must be adjacent; no version skipping)
- `Event.curriculum_version_at_event` must reference a `curriculum_version` that exists in the lineage chain reachable from the timeline's `current_curriculum_version`
- Historical events whose node resolves to `retired` via lineage contribute to audit trail only; the projection must not update current-node mastery from retired-node events
- No ordering constraint between `LearnerView.as_of` and `LearnerView.projected_at`; they represent different concepts (`as_of` is the decay reference moment, `projected_at` is when computation ran)
- No hard rejection against `as_of` vs event `timestamp` (timestamps are non-authoritative metadata); optional warning `AS_OF_BEFORE_EVENT_TIMESTAMP` if `as_of` is earlier than the maximum event timestamp in the projected prefix
- Within one decision turn, projection `as_of`, bridge-planning `as_of` (if present), and `DecisionTrace.view_basis.as_of` must match exactly

These two lists are the **complete** set of validation rules. If a rule is not listed here, it is not enforced.

---

## 8. Curriculum Lineage

When a curriculum evolves across versions, the `lineage` block on the new `CurriculumSpec` declares how nodes map from the prior version.

```yaml
lineage:
  from_curriculum_version: 2
  mappings:
    - type: unchanged
      from: "limit-intuition"
      to: ["limit-intuition"]
    - type: rename
      from: "fn-behavior"
      to: ["function-local-behavior"]
    - type: split
      from: "limit-formal"
      to: ["epsilon-delta-core", "epsilon-delta-bounds"]
    - type: merge
      from: ["algebraic-limits", "graph-limits"]
      to: "limits-foundations"
    - type: retired
      from: "legacy-limit-drill"
      to: []
```

### Mapping types

| Type | From | To | Meaning |
|---|---|---|---|
| `unchanged` | single node ID | same node ID | Node carried forward without change |
| `rename` | single node ID | single new node ID | Identity preserved, ID changed |
| `split` | single node ID | multiple new node IDs | One node became several |
| `merge` | multiple node IDs | single new node ID | Several nodes became one |
| `retired` | single node ID | empty | Node intentionally removed with no successor |

### Completeness rules

- `lineage` is required on any `CurriculumSpec` with `curriculum_version` > 1. This ensures a complete chain from any historical version to the current version, which the projection function depends on to resolve historical node IDs.
- `lineage.from_curriculum_version` must equal `curriculum_version - 1`. Lineage hops are strictly adjacent; version skipping is not permitted. This guarantees that chain-walking is deterministic and that no intermediate mappings are lost.
- When `lineage` is present, it must be complete: every node in the prior version must resolve via either an explicit mapping or implicit unchanged-ID carry-forward (the node ID exists in both versions with no mapping entry).
- `retired` explicitly marks intentional removal. Omitting a node that no longer exists is invalid when lineage is provided.

### Interaction with timelines

`sequence_no` on a `LearnerTimeline` never resets across curriculum version transitions. The lineage map tells the system how to reinterpret old events against the new curriculum topology; the ordering spine remains unbroken.

---

## 9. Ingest / Export

### Authoring format: YAML

YAML is the recommended authoring format for curriculum specs. The canonical internal format is JSON. The system supports both for ingest.

### Pipeline

```
input (YAML or JSON)
  → parse
  → structural validation
  → semantic validation
  → normalize (stable key ordering, ID canonicalization)
  → persist
```

### Export

```
curriculum spec → YAML or JSON
learner timeline → JSON (YAML optional)
learner view → JSON (read-only, not importable)
```

### Round-trip contract

For any valid `CurriculumSpec` `C`:

```
parse(export(normalize(parse(C)))) ≡ normalize(parse(C))
```

IDs, edge orderings, and all semantic content are preserved. Whitespace and key ordering are normalized but not guaranteed identical to the original input.

---

## 10. Versioning

`spec_version` follows semver:

- **Patch:** new optional metadata fields, documentation changes
- **Minor:** new node kinds, new edge relations, new event types, removal of values from derived enums (old documents remain valid but consumers may need updates)
- **Major:** removed fields, changed semantics, changed validation rules (old documents may not be valid)

For strict typed consumers (e.g., generated clients with exhaustive enum matching), treat any enum value removal as a minor version bump even if the enum is on a derived artifact.

The system must be able to read any document whose major version matches. Migration adapters handle major version transitions.

---

## 11. Persistence

Four storage concerns, separated by lifecycle:

| Store | Mutability | Cardinality | Retention |
|---|---|---|---|
| Curriculum specs | Immutable (append new versions) | Per subject | Indefinite |
| Learner timelines | Append-only (events and traces) | Per (learner, curriculum) | Indefinite |
| Learner views | Recomputable cache | Per (learner, curriculum) | Ephemeral |
| Migration artifacts | Write-once | Per migration batch | Until verified |

Learner views are never backed up. They are recomputed from timelines on demand or on a schedule.

### Append-only invariants

For `LearnerTimeline`:
- Events are append-only. Traces are append-only.
- No updates, deletes, or soft-deletes of committed entries.
- Integrity keys are write-once:
  - Events: `event_id`, `sequence_no`, full payload
  - Traces: `trace_id`, full payload

Recommended enforcement:
- Server-side `sequence_no` allocator per timeline
- Unique constraints on `(timeline, sequence_no)` and `(timeline, event_id)`
- Immutable-row guard (trigger or application-level write-once check)

---

## 12. Migration from Legacy

### Phases

1. **Freeze** the legacy builder. No new features.
2. **Adapt**: build an adapter that reads existing build artifacts and emits `CurriculumSpec` documents. Run the adapter; validate output with the full pipeline (§9).
3. **Shadow**: run both legacy and new system in parallel. Compare outputs. Log divergences.
4. **Switch**: point runtime reads at the new system. Legacy becomes read-only archive.
5. **Retire**: decommission legacy tables after a soak period with no rollback triggers.

### Rollback

At every phase boundary, the system can revert to the previous phase. The shadow phase (3) is specifically designed so that the legacy system remains authoritative until the switch. If divergence rates in phase 3 exceed a defined threshold, the switch is blocked.

### Backfill

Historical events without `sequence_no` require a one-time backfill per timeline before 0.1.1 projection logic is enabled. Backfill assigns sequence numbers based on `timestamp` ordering; ties are broken by `event_id` lexicographic order. Backfilled timelines must pass the same validation rules as new timelines.

---

## 13. Worked Example

A small curriculum for the concept of limits:

```yaml
spec_version: "0.1.1"
curriculum_id: "calc-101-limits"
curriculum_version: 1
name: "Limits"

nodes:
  - id: fn-behavior
    kind: knowledge
    label: "Function behavior near a point"

  - id: limit-intuition
    kind: knowledge
    label: "Intuitive definition of a limit"

  - id: limit-formal
    kind: knowledge
    label: "Epsilon-delta definition"

  - id: compute-limits
    kind: skill
    label: "Compute limits algebraically"

  - id: ex-limit-graphs
    kind: exercise
    label: "Estimate limits from graphs"

  - id: ex-epsilon-delta
    kind: exercise
    label: "Epsilon-delta proof exercises"

  - id: limits-milestone
    kind: milestone
    label: "Limits unit complete"

edges:
  - { id: e1, relation: requires,    source: fn-behavior,     target: limit-intuition }
  - { id: e2, relation: requires,    source: limit-intuition,  target: limit-formal, metadata: { mastery_threshold: 0.6 } }
  - { id: e3, relation: requires,    source: limit-intuition,  target: compute-limits }
  - { id: e4, relation: assessed_by, source: compute-limits,   target: ex-limit-graphs }
  - { id: e5, relation: assessed_by, source: limit-formal,     target: ex-epsilon-delta }
  - { id: e6, relation: practices,   source: ex-limit-graphs,  target: limit-intuition }
  - { id: e7, relation: comprises,   source: limits-milestone,  target: fn-behavior }
  - { id: e8, relation: comprises,   source: limits-milestone,  target: limit-intuition }
  - { id: e9, relation: comprises,   source: limits-milestone,  target: limit-formal }
  - { id: e10, relation: comprises,  source: limits-milestone,  target: compute-limits }
```

Reading the graph: to reach `limit-formal`, a learner must first achieve `limit-intuition` (at mastery ≥ 0.6), which itself requires `fn-behavior`. The skill `compute-limits` is assessed by the exercise `ex-limit-graphs`, which also practices `limit-intuition`. The milestone is complete when all four non-exercise nodes are achieved.

---

## 14. Open Decisions

Ordered by implementation priority:

| # | Decision | Blocks |
|---|---|---|
| 1 | Decision trace retention policy | Storage |
| 2 | Threshold for blocking legacy-to-new switch in shadow phase | Migration |

---

## 15. Implementation Checklist

- [ ] Schema files under `/schema/` (JSON Schema for structural validation)
- [ ] Relation algebra table as code (single source of truth for edge validity)
- [ ] Projection function module with pluggable scoring algorithm
- [ ] Projection versioning support (`projection_version`, `scoring_model_version`)
- [ ] Structural + semantic validator
- [ ] Normalization module
- [ ] Import/export endpoints (JSON + YAML)
- [ ] Round-trip test suite
- [ ] DAG/cycle validation tests
- [ ] `sequence_no` allocator and write-path integration
- [ ] Append-only / immutability enforcement in persistence layer
- [ ] `correction` event type with `correction_type` enum validation
- [ ] `PEDAGOGY_WEAK_LINK` warning in semantic validator
- [ ] Lineage schema block and completeness validation
- [ ] Migration adapter from legacy build artifacts
- [ ] `sequence_no` backfill for historical events
- [ ] Shadow-mode comparison harness
- [ ] Replay reproducibility tests keyed by `last_event_sequence_no`
- [ ] Feature flag for legacy builder freeze
