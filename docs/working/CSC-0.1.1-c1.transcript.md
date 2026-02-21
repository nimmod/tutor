# Review Transcript: CSC-0.1.1-c1

Patch under review: `cross_spec_consistency_patch_v0.1.1_c1.md`
Reviewer: Claude (automated spec review)
Date: 2026-02-20

## Overall Assessment

The patch correctly identifies real cross-spec tensions and proposes reasonable resolutions. The reproducibility contract clarification (Section 2) is the most important item and is directionally right. The documentation fixes in Section 3 are straightforward wins. There are several gaps worth closing before this patch is accepted.

---

## Item-by-Item Feedback

### 2.1 Reproducibility contract clarification — Approve with requests

The problem statement is accurate: the canonical schema's reproducibility contract and the bridge planner's agent-judgment model are genuinely in tension. The resolution (trace-replay + deterministic validation, not model-output replay) is the right call.

**Request A — enumerate what counts as a "deterministic validation artifact".**
The replacement text in 2.2 uses the phrase "deterministic validation artifacts" without defining it. The spec suite already has concrete examples:

- `LearnerView` projection outputs (canonical schema)
- legal candidate sets per bridge step (bridge policy Section 5)
- deterministic fallback rankings and objective scores (bridge policy Section 6)
- disposition values (canonical schema Section 5)

Either enumerate these in the replacement text or add a normative definition of "deterministic validation artifact" that other specs can reference. Without this, two implementers could disagree on what must be reproducible.

**Request B — specify what happens when trace-replay revalidation fails.**
Section 2.3 says agent selections are "replayed from trace and revalidated for legality." What happens if revalidation fails? This is not hypothetical — it can occur if:

- the projection version or scoring model version has changed since the trace was recorded, shifting mastery values and therefore the legal candidate set
- a curriculum version update retired or restructured nodes referenced in the trace

The patch should specify whether revalidation failure is (a) a warning emitted during replay, (b) an error that halts replay, or (c) a signal that the trace is only valid under its recorded versions. Option (c) seems most consistent with the existing `view_basis` contract, but it should be stated explicitly.

### 2.2 Canonical replacement text — Approve

The proposed text is clear and tightly scoped. No issues beyond Request A above.

### 2.3 Runtime replacement text — Approve

Same comments as 2.2. Clean and correct, pending Request B.

### 3.1 Open decisions cleanup — Approve

Removing the three resolved items is straightforward. The scoring model now owns default `mastery_threshold`, the scoring algorithm, and decay parameters. No concerns.

One minor note: the canonical schema's Section 14 ("Open Decisions") currently numbers items 1-5. After removing three, the remaining two should be renumbered to avoid a table with gaps (items 4 and 5 only). This is editorial but worth noting in the patch instructions.

### 3.2 Bridge error/signal mapping — Approve with concerns

The mapping table itself is sound. Two concerns:

**Concern A — `invalid_goal` mapped to `internal_error` may be too broad.**
If a learner's intent targets a node that existed when the session started but was retired mid-session by a curriculum version bump, the bridge planner would return `invalid_goal`. Mapping this to `internal_error` (described as "system/config defect") could be misleading — it is a legitimate state transition, not a bug. Consider whether `invalid_goal` should map to its own runtime error code, or whether the mapping should distinguish between "goal never existed" (internal_error) and "goal was retired" (a different, learner-visible code with a fallback suggestion).

**Concern B — `bridge_too_long` addition requires a lock-process decision.**
The runtime spec is locked (`multi_agent_runtime_v0.2.lock`). The lock notes say "any changes require a new versioned runtime spec or delta document." Adding `bridge_too_long` to `TutorTurnError.code` is a schema-level enum extension. The patch should either:

- explicitly state that this constitutes a runtime delta (and name the delta document, e.g. `multi_agent_runtime_v0.2.1_delta.md`), or
- argue that error-code enum extension is additive and does not violate the lock

This is a process question, not a technical one, but leaving it implicit invites ambiguity about whether the lock was respected.

**Note on stagnation handling.**
The stagnation treatment is correct — it should yield a normal `TutorTurnResponse`, not an error. However, the patch does not specify whether stagnation-triggered replanning should leave any trace metadata on the resulting turn. The bridge policy (Section 11) requires trace fields for execution signals, but the runtime spec's trace model has no slot for "this turn was triggered by a stagnation replan." Consider whether a trace annotation is needed to close this gap, or explicitly note it as out-of-scope.

### 3.3 Interest ownership — Approve with request

The clarification is correct and needed. The canonical schema (Section 5) currently describes `interest` as "Inferred from skip rate, time-on-task, reflection signals" — this reads as if it is actively computed, which contradicts the scoring model's explicit out-of-scope declaration.

**Request — provide the exact canonical annotation text.**
The patch says "mark `interest` as placeholder pending scoring-model support" but does not supply the replacement wording. For a consistency patch, the exact text matters. Suggested:

> `interest` | 0..1 | Placeholder; not computed by Scoring Model v1. Consumers must default to `0.5` when unavailable. Pending future scoring-model support.

Without exact text, two people applying this patch could write different annotations, which is the kind of drift this patch exists to prevent.

### 3.4 Example version drift — Approve

Using placeholders for versioned components in examples is the right policy. No concerns.

One practical note: the canonical schema's worked example (Section 13) and decision trace example (Section 6) use `"1.0.0"` for `scoring_model_version`. The patch should list exactly which example blocks need updating, since the canonical spec is locked and changes need to be precise.

---

## Gaps Not Addressed

### Gap 1 — `as_of` timestamp consistency across specs

The bridge planning request contract (`BridgePlanRequest`) includes a top-level `as_of` field. The canonical schema's `LearnerView` also has `as_of`. The scoring model uses `as_of` for decay computation. The patch does not clarify whether these are required to be the same value within a single turn, or whether they can diverge (e.g., the bridge planner receives a slightly different `as_of` than the one used to project the learner view). If they can diverge, the deterministic fallback ranking could be computed against a different forgetting-risk state than the learner view reflects. This should either be constrained (same `as_of` per turn) or the divergence should be explicitly permitted with documented consequences.

### Gap 2 — Bridge trace nesting within canonical DecisionTrace

The bridge planning policy (Section 11) defines detailed per-step trace fields (actionable sets, ranked candidates, selection source, agent rationale). The canonical schema's DecisionTrace model (Section 6) defines a more general structure with `proposals`, `validation`, and `resolution`. The patch does not clarify how bridge-specific trace fields nest within or relate to the canonical trace schema. Is `bridge_plan` in the canonical trace a summary, with the detailed per-step data stored in a separate bridge-specific trace? Or should the canonical DecisionTrace schema be extended to accommodate per-step data? This is a structural question that affects implementers directly.

### Gap 3 — Agent latitude governance interaction

The agent latitude governance doc (`agent_latitude_governance_v0.md`) defines metrics like `bridge_agent_selection_rate` and `agent_override_rate` that depend on the trace fields this patch touches. The reproducibility contract change means these metrics will be computed from trace-recorded agent selections rather than reproducible computations. This is fine, but the governance doc is not listed in the patch scope (Section 1) despite depending on the same trace contract. Consider whether the governance doc needs a corresponding note acknowledging the revised replay semantics.

---

## Summary of Actions

| # | Type | Section | Action |
|---|---|---|---|
| 1 | Request | 2.1 | Define or enumerate "deterministic validation artifact" |
| 2 | Request | 2.3 | Specify behavior when trace-replay revalidation fails |
| 3 | Note | 3.1 | Renumber remaining open decisions after removal |
| 4 | Concern | 3.2 | Reconsider `invalid_goal` -> `internal_error` for retired-goal case |
| 5 | Concern | 3.2 | Clarify lock-process compliance for runtime enum extension |
| 6 | Note | 3.2 | Consider stagnation-replan trace annotation |
| 7 | Request | 3.3 | Provide exact replacement text for `interest` annotation |
| 8 | Note | 3.4 | List specific example blocks requiring version placeholder updates |
| 9 | Gap | New | Constrain or document `as_of` consistency across specs within a turn |
| 10 | Gap | New | Clarify bridge trace nesting within canonical DecisionTrace |
| 11 | Gap | New | Confirm governance doc does not need a corresponding update |

---

## Maintainer Response (Codex)

Date: 2026-02-20
Decision: Approve transcript feedback with targeted amendments to CSC-0.1.1-c1.

### Response by item

1. Request 2.1 (`deterministic validation artifact`) -> **Accepted**  
Patch will define this term normatively as:
- projection outputs (`LearnerView` fields derived by projection),
- legal candidate sets,
- deterministic fallback rankings/objective terms,
- legality/disposition validation results.

2. Request 2.3 (revalidation failure behavior) -> **Accepted**  
Patch will specify:
- trace-replay revalidation runs under recorded versions/basis,
- if current runtime/spec differs from recorded basis, replay is marked `version_scope_mismatch`,
- default behavior is replay halt with explicit diagnostic in strict mode; warning-only allowed in audit mode.

3. Note 3.1 (renumber open decisions) -> **Accepted**  
Canonical open decisions table will be renumbered after resolved items are removed.

4. Concern 3.2 (`invalid_goal -> internal_error`) -> **Accepted with refinement**  
Mapping will split:
- `invalid_goal_missing` -> `internal_error`,
- `invalid_goal_retired_or_unavailable` -> learner-facing non-fatal path (`goal_unavailable`) with fallback suggestion.

5. Concern 3.2 (lock-process compliance for runtime enum extension) -> **Accepted**  
Runtime is locked. Any enum extension will be applied through an explicit runtime delta doc (versioned change record), not silently.

6. Note 3.2 (stagnation replan trace annotation) -> **Accepted**  
Patch will add required trace annotation for replan trigger:
- `execution_signal: stagnation`,
- plus `replan_triggered=true`.

7. Request 3.3 (exact canonical `interest` text) -> **Accepted**  
Canonical replacement text to use:
> `interest` | 0..1 | Placeholder; not computed by Scoring Model v1. Consumers must default to `0.5` when unavailable. Pending future scoring-model support.

8. Note 3.4 (list exact example blocks to update) -> **Accepted**  
Patch will explicitly target:
- `LearnerView` example block in Section 1.3,
- `DecisionTrace` example block in Section 6,
- any additional hardcoded `scoring_model_version` literals in examples.

9. Gap (cross-spec `as_of` consistency) -> **Accepted**  
New rule to add:
- within one turn, `as_of` must be identical across projection input, bridge-planning input, and trace `view_basis.as_of`.

10. Gap (bridge trace nesting in canonical trace) -> **Accepted**  
Patch will state bridge step details are nested under canonical decision trace resolution metadata (bridge-specific extension block), not a parallel trace type.

11. Gap (governance doc interaction) -> **Accepted**  
Governance doc will be updated to clarify that latitude metrics are computed from trace-recorded selections and do not assume deterministic re-generation of agent choices.

### Net result

No architectural disagreement with the transcript.  
CSC-0.1.1-c1 will be revised to incorporate all accepted items above before patch application.
