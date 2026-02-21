# Canonical Schema Delta

Version: 0.1.1 (patch)  
Status: Draft for implementation  
Base: Canonical Schema 0.1.0 (2026-02-18)

## 1. Scope of this delta

This document defines the exact, normative changes from 0.1.0 to 0.1.1.
It does not restate unchanged sections.

Changes included:
- projection/version metadata on derived artifacts
- deterministic event ordering via server-assigned sequence numbers
- disposition simplification (`unreachable` removed)
- curriculum-level lineage artifact for cross-version identity
- semantic consistency warning for `assessed_by` without pedagogical linkage
- explicit append-only and immutability invariants for timelines

---

## 2. Normative schema changes

### 2.1 LearnerView additions

Add required fields to `LearnerView`:

```yaml
learner_id: "u-4829"
curriculum_id: "calc-101"
curriculum_version: 3
projected_at: "2026-02-18T14:32:00Z"
last_event_sequence_no: 47
projection_version: "1.0.0"
projection_components:
  scoring_model_version: "1.0.0"
nodes: {...}
```

Rules:
- `projection_version` is the version of the projection contract.
- `projection_components.scoring_model_version` is the scoring component version used during projection.
- `last_event_sequence_no` is the highest processed sequence number for the timeline.

### 2.2 DecisionTrace additions

Add required fields to `DecisionTrace`:

```yaml
trace_id: "tr-0012"
timestamp: "2026-02-18T14:31:00Z"
learner_id: "u-4829"
curriculum_id: "calc-101"
curriculum_version: 3
projection_version: "1.0.0"
projection_components:
  scoring_model_version: "1.0.0"
view_basis:
  curriculum_version: 3
  last_event_sequence_no: 47
```

Rules:
- Every trace must declare the projection/scoring versions used when producing proposals.
- `view_basis.last_event_sequence_no` must be present to make the decision reproducible against a specific timeline prefix.
- `view_basis.curriculum_version` must be present to make the decision reproducible against a specific curriculum snapshot.

### 2.3 Event ordering and identity

Add required field to every event:

```yaml
event_id: "evt-0047"
sequence_no: 47
timestamp: "2026-02-18T14:30:00Z"
...
```

Rules:
- `sequence_no` is required and is the only ordering key for projection.
- `sequence_no` is assigned by the persistence layer at write time.
- Clients may not supply authoritative `sequence_no`.
- `sequence_no` is scoped to a `LearnerTimeline` and never resets, including across curriculum version transitions mediated by lineage mappings.

### 2.4 Disposition enum change

Replace disposition enum:
- Old: `unreachable | blocked | available | in_progress | achieved | decaying`
- New: `blocked | available | in_progress | achieved | decaying`

Rule:
- `blocked` is purely derived from unmet `requires` constraints and thresholds.
- Agent planning state (for example bridge attempts/plans) is not part of disposition.

### 2.5 Curriculum lineage artifact

Add optional top-level block to `CurriculumSpec`:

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

Rules:
- `lineage` applies to transitions from `from_curriculum_version` to current `curriculum_version`.
- `lineage` is authored as an explicit migration artifact, not inferred from node metadata.
- `lineage` is optional for 0.1.1 but required when node continuity is needed for cross-version progress carry-forward.
- `retired` explicitly marks intentional removal of a node with no successor. This is distinct from missing lineage data.
- When `lineage` is present, unchanged identity may be implicit: if a prior-version node ID exists unchanged in the new version and has no explicit mapping entry, it is treated as `unchanged`.
- When `lineage` is present, each prior-version node must resolve by either:
  - explicit mapping (`unchanged`, `rename`, `split`, `merge`, `retired`), or
  - implicit `unchanged` identity by exact ID carry-forward.

### 2.6 Timeline correction event

Add optional event type:
- `correction`

Minimal shape:

```yaml
event_type: correction
evidence:
  correction_type: duplicate | evidence_override | scoring_error | administrative
  target_event_id: "evt-0042"
  reason: "duplicate write from client retry"
  raw: {...}
```

Rules:
- Corrections append new facts; they never mutate or delete prior events.
- `correction_type` is required and is machine-parseable.
- `target_event_id` must reference an existing event in the same timeline.
- Handling of `correction` during projection must be defined by the `projection_version` contract (for example `nullify_target` or `supersede_target_evidence`) so replay is deterministic across implementations.

---

## 3. Validation rule deltas

### 3.1 Structural validation additions

Add:
- `LearnerView.projection_version` required (semver string).
- `LearnerView.projection_components.scoring_model_version` required (semver string).
- `LearnerView.last_event_sequence_no` required (integer >= 0).
- `DecisionTrace.projection_version` required (semver string).
- `DecisionTrace.projection_components.scoring_model_version` required (semver string).
- `DecisionTrace.curriculum_version` required (integer >= 1).
- `DecisionTrace.view_basis.curriculum_version` required (integer >= 1).
- `DecisionTrace.view_basis.last_event_sequence_no` required (integer >= 0).
- `Event.sequence_no` required (integer >= 1).
- For `event_type=correction`, `evidence.correction_type` is required and must be one of: `duplicate`, `evidence_override`, `scoring_error`, `administrative`.
- If present, `CurriculumSpec.lineage` must match the lineage schema.

### 3.2 Semantic validation additions

Add:
- Timeline event order must be strictly increasing by `sequence_no` with no duplicates.
- Projection fold order must use `sequence_no` only (timestamp is non-authoritative metadata).
- Existing event fields are immutable after commit.
- Existing trace fields are immutable after commit.
- Disposition computation must not inspect bridge-plan existence.
- `assessed_by` without any `practices` or `supports` linkage from the same exercise to the same target emits a warning (`PEDAGOGY_WEAK_LINK`), not an error.
- `correction` events must reference an existing prior event in the same timeline.
- If lineage is provided for a version transition, intentional removals must be represented via `retired` mappings.
- If lineage is provided for a version transition, every prior-version node must resolve via explicit mapping or implicit unchanged-ID carry-forward.

### 3.3 Complete disposition definition (0.1.1)

`compute_disposition(node, learner_view, spec) -> disposition`

- `blocked`: at least one required parent is below threshold
- `available`: all required parents meet threshold and no learner engagement yet
- `in_progress`: at least one event exists and mastery below threshold
- `achieved`: mastery >= threshold
- `decaying`: previously achieved and forgetting risk above decay threshold

---

## 4. Persistence invariants (normative)

For `LearnerTimeline`:
- Events are append-only.
- Traces are append-only.
- No updates/deletes/soft-deletes of committed entries.
- Integrity keys are write-once:
  - events: `event_id`, `sequence_no`, full payload
  - traces: `trace_id`, full payload

Recommended enforcement:
- server-side `sequence_no` allocator per timeline
- unique constraints on `(timeline, sequence_no)` and `(timeline, event_id)`
- immutable-row guard (trigger or application-level write-once check)

---

## 5. Backward compatibility notes

- Most changes are additive or clarifying.
- Removal of `unreachable` from a derived enum may be breaking for consumers that treat disposition as a closed enum (for example exhaustive switch logic).
- 0.1.1 consumers must not rely on `unreachable`; historical or recomputed occurrences should be normalized to `blocked`.
- If strict consumer-semver is enforced for typed clients, publish this change as a minor version bump.
- Historical events without `sequence_no` require one-time backfill per timeline before 0.1.1 projection logic is enabled.

---

## 6. Implementation checklist delta

- [ ] Add fields to LearnerView and DecisionTrace schemas
- [ ] Add `sequence_no` to event schema and write path
- [ ] Update disposition enum and projection function
- [ ] Add `lineage` schema block for CurriculumSpec
- [ ] Add `correction` event type and semantic validator rule
- [ ] Add `correction_type` enum support and validation
- [ ] Add append-only/immutability checks in persistence layer
- [ ] Add validator warning code `PEDAGOGY_WEAK_LINK`
- [ ] Add migration/backfill for legacy events without `sequence_no`
- [ ] Add replay reproducibility tests keyed by `last_event_sequence_no`
