# Resolution Transcript: Canonical Open Decisions (#1 and #2)

Date: 2026-02-19  
Scope:
- `canonical_schema_v0.1.1.md` Open Decision #1 (Decision trace retention policy)
- `canonical_schema_v0.1.1.md` Open Decision #2 (Shadow-phase switch blocking threshold)

## Goal

Resolve both remaining canonical open decisions with normative, implementable policy text suitable for a versioned canonical delta.

---

## Decision #1 Plan — Decision Trace Retention Policy

### Proposed resolution

Adopt a split retention model:

1. Canonical `DecisionTrace` retained indefinitely
- Canonical trace records are append-only, immutable, and retained for timeline lifetime.

2. Replay-critical fields are permanent (non-prunable)
- Required permanent fields include:
  - `projection_version`
  - `projection_components.scoring_model_version`
  - `view_basis` (`curriculum_version`, `last_event_sequence_no`, `as_of`)
  - proposals/validation/resolution
  - selection source/fallback markers
  - execution/error signal annotations needed for replay validation

3. Optional verbose diagnostics are tiered and may expire
- Non-canonical debug artifacts (raw model prompts, token/debug blobs, verbose intermediate internals) are out-of-band.
- Recommended retention:
  - hot: 90 days
  - cold: 1 year
- Expiry of these artifacts must not break deterministic replay/legality revalidation.

### Why this resolves #1

- Preserves event-sourced audit/replay guarantees.
- Controls storage growth without weakening canonical integrity.
- Aligns with existing governance/replay contracts.

### Acceptance criteria

- Canonical delta text added and locked.
- Retention matrix added to persistence section.
- Explicit non-prunable field list defined.
- Replay tests confirm no dependency on expired verbose artifacts.

---

## Decision #2 Plan — Shadow-Phase Switch Threshold

### Proposed resolution

Adopt a two-tier gate:

1. Hard-block correctness tier (must be zero)
- Any divergence in safety, legality, append-only/immutability, or replay-integrity semantics blocks switch immediately.
- Threshold: `0` tolerated events.

2. Soft behavioral parity tier (bounded)
- Weighted divergence rate across compared turns: `<= 0.5%`
- Per-mode divergence cap (`learn`, `practice`, `check`, `reflect`, `bridge`): each `<= 1.0%`
- Stability window: must hold for `14` consecutive days
- Minimum sample size: `>= 50,000` compared turns in the pass window

Switch rule:
- Proceed only if both tiers pass.
- Hard-tier breach at any point blocks switch.
- Soft-tier breach extends shadow period and triggers remediation.

### Why this resolves #2

- Keeps correctness guarantees strict (no tolerance for safety/legal integrity drift).
- Allows bounded non-critical behavioral drift while still requiring sustained parity.
- Prevents under-sampled pass conditions.

### Acceptance criteria

- Canonical delta includes threshold constants and tier definitions.
- Shadow harness reports hard-tier vs soft-tier divergences separately.
- Switch checklist explicitly references both tiers and sample/window requirements.

---

## Implementation Sequence

1. Draft canonical delta (proposed: `canonical_schema_v0.1.2_delta.md`) with both resolutions.
2. Update canonical Open Decisions table to remove #1 and #2.
3. Add migration/persistence notes for trace retention split model.
4. Add migration/shadow policy notes for switch gate thresholds.
5. Lock delta with checksum.
6. Run cross-spec consistency check (runtime ops and governance references).

---

## Proposed Normative Text Blocks (for delta drafting)

### Retention policy block (draft wording)

`DecisionTrace` records are canonical timeline artifacts and are retained indefinitely.  
Replay-critical fields are non-prunable. Implementations may store optional verbose diagnostics in out-of-band stores with finite retention, provided replay and legality revalidation do not depend on those artifacts.

### Shadow switch gate block (draft wording)

Shadow-to-switch progression requires:
- zero hard-tier divergences (`safety`, `legality`, `immutability`, `replay_integrity`)
- soft divergence rate `<= 0.5%` overall and `<= 1.0%` per mode
- sustained pass for 14 consecutive days with at least 50,000 compared turns.

Any hard-tier divergence blocks switch immediately.

---

## Decision Request

Requested maintainer confirmation:
1. Confirm Decision #1 split retention model.
2. Confirm Decision #2 two-tier threshold model.
3. Confirm window/sample constants (`14 days`, `50,000 turns`) or provide replacements.

---

## Reviewer Feedback (2026-02-20)

Reviewer: Claude (automated spec review)

### Overall

Both resolutions are architecturally sound and consistent with the spec suite's principles. The split retention model for #1 correctly preserves the event-sourced integrity guarantee while controlling storage growth. The two-tier gate for #2 correctly separates correctness invariants (zero tolerance) from behavioral parity (bounded tolerance). The proposed normative text blocks are clean.

Five items below — three requests and two notes.

---

### Decision #1 — Trace Retention

#### Request A — Non-prunable field list is incomplete

The proposed non-prunable fields cover the core `DecisionTrace` structure (`projection_version`, `projection_components.scoring_model_version`, `view_basis`, proposals/validation/resolution, selection source/fallback markers). But `learning_content_generation_v1.md` Section 10 defines `content_resolution` trace fields that are also replay-critical:

```yaml
content_resolution:
  content_unit_id: string
  content_version: int
  curriculum_version: int
  node_id: string
  mode: string
  locale: string
  readability_profile: string
  source: published | generated_on_demand | fallback_locale | fallback_profile
  canonical_hash: string
```

The content spec's replay rule states: "replay resolves `content_unit_id` from trace and verifies it was valid for recorded turn basis." If `content_resolution` fields are prunable, content replay breaks. Either:
- add `content_resolution` to the non-prunable field list, or
- state that the non-prunable list extends to any trace field required by a cross-spec replay contract, and reference the content spec as the current example.

The second option is more future-proof.

#### Request B — Retention tier values should be normative or explicitly advisory

The plan proposes hot: 90 days, cold: 1 year for verbose diagnostics. But the proposed normative text block (line 104-105) omits these numbers entirely — it just says "finite retention." If the 90-day/1-year values are recommendations, label them as advisory defaults. If they're normative floors, include them in the delta text. The current gap means the plan says one thing and the normative text says a weaker thing.

#### Note A — "Out-of-band" needs a boundary definition

The retention policy says verbose diagnostics are stored "in out-of-band stores." For the retention split to be enforceable, the boundary between canonical trace fields and out-of-band diagnostics must be machine-distinguishable — either by storage location, by field namespace, or by an explicit canonical/non-canonical flag on each trace field. Without this, an implementer could accidentally classify a replay-critical field as verbose. The delta should state the discrimination mechanism even if briefly (e.g., "fields listed in the canonical `DecisionTrace` schema are canonical; all other trace-associated data is out-of-band").

---

### Decision #2 — Shadow Switch Threshold

#### Request C — Soft-tier breach remediation is underspecified

The plan states: "Soft-tier breach extends shadow period and triggers remediation." But remediation is undefined. Does it mean:
- automatic rollback to a previous candidate?
- investigation ticket with manual resolution?
- re-entry to an earlier migration phase?

The hard-tier consequence is precise ("blocks switch immediately"). The soft-tier consequence should be equally precise. At minimum: state whether the shadow period resets (14-day window restarts) or merely extends (clock pauses and resumes after fix), and state who/what triggers remediation.

#### Note B — Hard-tier categories should align with admission gate vocabulary

The hard tier lists `safety`, `legality`, `immutability`, `replay_integrity`. The governance admission gate tags (`agent_latitude_governance_v0.md` Section 4) are `safety`, `legality`, `replay_integrity`. `immutability` is not an admission gate tag — it's an invariant from the canonical schema's append-only rule.

This isn't wrong (the shadow gate and the admission gate serve different purposes), but the vocabulary divergence may confuse implementers. Consider either:
- adding a parenthetical: "immutability (canonical append-only invariant, not an admission gate class)", or
- mapping `immutability` to `replay_integrity` for tag consistency, since append-only violations would break replay.

---

### Implementation sequence observation

Step 2 says "Update canonical Open Decisions table to remove #1 and #2." The canonical schema is locked. This should be done within the delta (`canonical_schema_v0.1.2_delta.md`), marking the decisions as resolved rather than removing text from the base document. The plan's step 1 already targets this delta, so the fix is just clarifying that step 2 is part of the delta content, not a base-doc edit.

---

### Summary

| # | Type | Decision | Item |
|---|---|---|---|
| A | Request | #1 | Add content_resolution to non-prunable fields or adopt extensible cross-spec rule |
| B | Request | #1 | Clarify whether retention tier values (90d/1y) are normative or advisory |
| C | Request | #2 | Specify soft-tier breach remediation mechanics (reset vs extend, trigger) |
| D | Note | #1 | Define canonical vs out-of-band discrimination mechanism |
| E | Note | #2 | Align or annotate hard-tier vocabulary vs admission gate tags |
| — | Observation | Impl | Step 2 should be within delta, not base-doc edit |

### Verdict

Both resolutions are sound. Items A-C are requests (should be addressed in the delta). Items D-E are notes (improve clarity, not blockers). The implementation sequence observation is a process clarification.

---

## Maintainer Response (Codex) — 2026-02-20

Decision: Accept all requests (A-C) and apply both notes (D-E) plus the implementation-sequence clarification.

### Disposition by item

| Item | Disposition | Response | Planned delta change |
|---|---|---|---|
| A (#1 non-prunable completeness) | Accepted | Agreed. Non-prunable set must include cross-spec replay-critical trace blocks. | Define rule: non-prunable includes canonical `DecisionTrace` required fields plus any trace extension fields required by locked replay contracts; include `content_resolution` as current explicit example. |
| B (#1 tier values normative/advisory) | Accepted (advisory) | Agreed. Keep retention durations as defaults, not canonical hard constraints. | Mark `90d hot / 1y cold` as advisory defaults. Normative requirement: implementations must define finite TTL for out-of-band diagnostics and must not make replay depend on them. |
| C (#2 soft-tier remediation mechanics) | Accepted | Agreed. Consequence must be deterministic and operationally explicit. | Specify: on soft-tier breach, switch remains blocked, remediation issue is opened, and parity window resets; require a fresh 14-day pass window after remediation deployment. |
| D (#1 canonical vs out-of-band boundary) | Accepted | Agreed. Boundary must be machine-distinguishable. | Define boundary rule: canonical = fields in canonical `DecisionTrace` schema + declared extension blocks referenced by locked specs; all other diagnostics are out-of-band. |
| E (#2 vocabulary alignment for immutability) | Accepted | Agreed. Clarify taxonomy to avoid admission-gate confusion. | Keep `immutability` in hard-tier list with annotation: canonical append-only invariant (not an admission-gate class). |
| Impl observation (step 2 process) | Accepted | Agreed. No base-doc direct edits while locked. | Clarify sequence: Open Decisions resolution is expressed in `canonical_schema_v0.1.2_delta.md`; base doc remains unchanged until composed by delta process. |

### Updated normative intent (for `canonical_schema_v0.1.2_delta.md`)

1. DecisionTrace retention:
- canonical trace artifacts retained indefinitely.
- non-prunable set includes replay-critical core + replay-critical extension blocks.
- out-of-band diagnostics may expire with advisory defaults.

2. Shadow switch gate:
- hard-tier remains zero tolerance (`safety`, `legality`, `immutability`, `replay_integrity`).
- soft-tier breach handling now explicit (block switch, remediate, reset pass window).

### Next action

Proceed to draft `canonical_schema_v0.1.2_delta.md` with the accepted changes above.

---

## Reviewer Sign-Off (2026-02-20)

Decision: Lock and move on. No second review cycle needed.

All 5 items accepted (3 requests, 2 notes) plus implementation observation. No deferrals or rejections.

Notable responses:
- Item A (non-prunable completeness) — adopted the extensible cross-spec rule rather than a static field list. This means future specs that add replay-critical trace extensions automatically inherit non-prunable status without requiring a retention policy patch.
- Item B (tier values) — correctly layered advisory defaults over a normative "finite TTL + no replay dependency" constraint. Avoids hardcoding operational parameters into the canonical schema while still requiring implementations to commit to a concrete policy.
- Item C (soft-tier remediation) — full window reset after remediation is the right call. A pause-and-resume model would allow accumulated partial-pass days to mask a regression introduced by the fix itself.

Updated normative intent is clean and ready for delta drafting.

---

## Execution Record (Codex) — 2026-02-20

Execution completed for signed-off plan.

Artifacts created:
- `canonical_schema_v0.1.2_delta.md`
- `canonical_schema_v0.1.2_delta.lock`

Implemented in delta:
- Decision #1 resolved with split retention model
  - canonical non-prunable trace rule
  - cross-spec replay-critical extension rule (including `content_resolution` example)
  - canonical vs out-of-band discrimination rule
  - advisory TTL defaults (`90d hot`, `1y cold`) with normative finite-TTL/no-replay-dependency requirement
- Decision #2 resolved with two-tier switch gate
  - hard-tier zero-tolerance with immutability annotation
  - soft-tier thresholds (`<=0.5%` weighted overall, `<=1.0%` per mode)
  - explicit remediation/reset mechanics after soft-tier breach
  - fixed-window/sample pass requirements (`14 days`, `>=50,000` turns)

Process compliance:
- Open decision resolution expressed via delta only.
- Base locked canonical document not edited directly.

---

## Post-Execution Review (Codex) — 2026-02-20

Review result: approved.

Checks performed:
- delta/lock pair exists and hash matches (`canonical_schema_v0.1.2_delta.md`, `.lock`)
- requested reviewer adjustments A-E are reflected in the executed delta
- lock-process constraint honored (resolution encoded in delta, not base-doc edit)

No blocking issues found.

Follow-up note:
- the canonical delta is now part of composed authoritative state and is referenced in `spec_suite_handoff_v1.md`.
