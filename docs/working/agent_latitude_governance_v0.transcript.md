# Review Transcript: agent_latitude_governance_v0

Document under review: `agent_latitude_governance_v0.md`
Reviewer: Claude (automated spec review)
Date: 2026-02-20

## Overall Assessment

The document serves a valuable purpose — without it, the system could silently converge to deterministic-only behavior, making the agent architecture ceremonial. The principle (Section 2) and the admission gate (Section 4) are the strongest parts. The metrics (Section 5) are a reasonable starting point but have data availability gaps and no quality dimension. The decision surface inventory (Section 3) has a notable omission. Several mechanisms lack operational precision.

---

## Item-by-Item Feedback

### Section 2 — Principle: Approve with clarification

The deterministic/agent ownership split is clean and well-motivated.

**Clarification — "replay/trace integrity" under deterministic layer.**
The CSC patch (now applied) clarified that replay = deterministic artifacts + trace-verified agent judgments. The governance doc's metric source rule (Section 5, lines 69-71) correctly reflects this. However, the Section 2 statement that the deterministic layer owns "replay/trace integrity" could be misread as the deterministic layer guaranteeing identical agent outputs on replay, which contradicts the updated replay semantics. Consider rewording to "replay artifact integrity" or "trace structure and deterministic artifact integrity" to make the boundary unambiguous.

### Section 3 — Required Agent Decision Surfaces: Request changes

**Request A — `assessor` is missing from the decision surface inventory.**
The runtime spec defines 8 agents. Section 3 lists 3 required decision surfaces: navigator, bridge_planner, pedagogy. The omissions of `safety_policy` (hard gate), `response_editor` (formatter), `learner_modeler` (deterministic projection), and `orchestrator` (deterministic arbitration) are defensible — these agents don't have meaningful judgment latitude by design.

`assessor` is the exception. The assessor "interprets learner response into evidence" (runtime Section 3). Evidence interpretation involves genuine judgment: partial credit assignment, inferring understanding from ambiguous responses, weighing duration and hint usage. If assessor decisions are always deterministic, this should be stated explicitly with rationale. If they involve judgment, assessor should be a required decision surface with the same protections as the other three. As written, the doc is silent on assessor, which leaves it unprotected from deterministic collapse.

**Request B — define a mechanism for detecting narrowed surfaces.**
Line 48 says "if any surface is removed or narrowed, an architecture review is required." This is a good principle but has no triggering mechanism. The Section 5 metrics detect narrowing after the fact (7-day lag). There is no proactive gate — a spec change that removes an agent decision surface or constrains it to a single deterministic path wouldn't automatically trigger the review unless someone notices during the Section 6 spec-change process. Consider requiring that the Section 6 checklist explicitly includes a "does this change narrow any Section 3 surface?" question, so the gate is structural rather than relying on vigilance.

### Section 4 — Deterministic Rule Admission Gate: Approve with concerns

The three permitted categories (safety, legality, replay_integrity) and the temporary_policy_patch exception path are well-designed.

**Concern A — temporary patches can persist indefinitely.**
The exception path requires an expiry date and auto-review, but there is no maximum renewal count or escalation path. A temporary patch could be renewed indefinitely, becoming de facto permanent while bypassing the admission gate. Consider adding: after N renewals (e.g., 2), the patch must either be promoted to a permanent rule (which must pass the admission gate) or be removed. This prevents the exception path from becoming a standing loophole.

**Concern B — CSC patch rules don't clearly classify under the gate.**
The recently applied CSC patch added several new deterministic rules:
- `as_of` consistency within a turn
- bridge trace nesting structure
- stagnation trace annotations

Which admission gate category do these fall under? `as_of` consistency is arguably `replay_integrity`. Bridge trace nesting is structural/organizational. Stagnation annotations are operational. The admission gate has no category for structural or organizational rules that don't affect safety, legality, or replay. Either these rules should be retroactively classified, or the gate needs an additional permitted category (e.g., `trace_structure` or `operational_consistency`) to avoid the gate being silently bypassed for rules that don't fit the existing three categories.

### Section 5 — Latitude Health Metrics: Approve with requests

The metric source rule (added by CSC patch) is correct and well-placed.

**Request A — `agent_override_rate` lacks a defined trace data source.**
`bridge_agent_selection_rate` maps directly to the `selection_source` field in bridge planning traces. `pedagogy_variation_rate` presumably maps to some trace field recording pedagogical strategy class. But `agent_override_rate` ("share of turns where selected action differs from deterministic fallback") has no corresponding trace field defined in the runtime spec for navigator or pedagogy.

The bridge policy defines `selection_source` per step and `deterministic_ranked_candidates` for comparator analysis. The runtime spec has no equivalent for navigator proposals. Without a defined trace field, `agent_override_rate` is not computable from the current trace contract. Either:
- define the required trace fields in the runtime spec (navigator must record both its selection and the deterministic fallback selection), or
- scope `agent_override_rate` to bridge decisions only and add separate navigator/pedagogy metrics when their trace contracts are specified.

**Request B — add a minimum volume filter to `fallback_dominance_streak`.**
The metric is defined as "consecutive days where fallback-selected decisions exceed 95%." Days with low traffic (weekends, holidays, low-activity learners) could trivially trigger this — if 19 of 20 weekend decisions are fallback, that's 95% and counts toward the streak. A 7-day threshold could fire from normal usage patterns. Consider requiring a minimum daily decision count (e.g., 50) for a day to count toward the streak.

**Note — metrics measure divergence but not quality.**
All four metrics measure how often agents deviate from deterministic fallback. They do not measure whether agent deviations improve learner outcomes. An agent that picks randomly from set A would show healthy override rates but degrade learning. This is acknowledged as a v0 limitation, but the doc should explicitly state that latitude metrics are necessary-but-not-sufficient, and that outcome quality metrics (bridge completion rate, mastery progression, drop-off) from the runtime spec's product metrics are the complementary signal. Without this note, healthy latitude metrics could create false confidence.

### Section 6 — Spec Change Requirements: Approve with note

The four required sections (agent decision surface, deterministic boundary, fallback behavior, latitude impact) are a good checklist.

**Note — existing specs are not retroactively compliant.**
The requirement applies to "every new runtime/policy spec." The existing specs (canonical schema, runtime, bridge policy, scoring model) predate this governance doc and don't all include these four sections. The bridge policy is the closest (it defines agent selection boundary, deterministic fallback, and trace fields), but it doesn't have an explicit "latitude impact" section. Should there be a one-time compliance audit of existing specs, or is the requirement purely forward-looking? If forward-looking, state that explicitly so it's clear the existing specs are grandfathered.

### Section 7 — Review Cadence: Approve with clarification

**Clarification — define "major" for pre-lock review.**
"Pre-lock for new major policy docs" — what qualifies as major? The bridge planning policy is clearly major. A scoring model delta is clearly minor. A new runtime delta adding error codes is ambiguous. Without a definition, the pre-lock latitude review could be skipped for documents that someone judges as not major enough, defeating the purpose. Consider a simple rule: any spec that defines or modifies an agent decision surface (Section 3) or introduces new deterministic rules (Section 4 gate) is major for purposes of this review.

### Section 8 — Non-Goals: Approve

Clean and appropriately scoped. No issues.

---

## Structural Gaps

### Gap 1 — No definition of "healthy latitude"

The document uses metrics as proxies for latitude health but never defines what healthy latitude means in terms of learner outcomes. A principled framing might be: "healthy latitude means agent decision surfaces are genuine judgment points where agent reasoning can materially improve learner outcomes compared to deterministic fallback alone." Without this, the metrics are measuring activity (do agents disagree?) rather than value (does agent disagreement help?). Even if outcome measurement is deferred, stating the goal explicitly would anchor the metrics in purpose.

### Gap 2 — No guidance for consistently underperforming agents

The document protects agents from being replaced by deterministic logic. It does not address the inverse: what happens when an agent consistently makes worse decisions than deterministic fallback? The latitude metrics would show healthy rates (high override), but product metrics (from runtime spec Section 13) would show degraded outcomes. The governance doc should at least reference the product metrics as the complementary quality signal, and note that poor agent performance is addressed through agent improvement, not through collapsing the decision surface.

### Gap 3 — No self-governance policy

The document governs other specs but has no versioning or lock policy for itself. It is v0.1.0 "draft for implementation" with no lock file. For a governance document, this is arguably correct (governance should be easier to evolve than schema), but it should be stated explicitly — e.g., "this document is intentionally not locked and may be revised through normal review process" — so its unlocked status reads as deliberate rather than oversight.

---

## Summary of Actions

| # | Type | Section | Action |
|---|---|---|---|
| 1 | Clarification | 2 | Reword "replay/trace integrity" to avoid ambiguity with updated replay semantics |
| 2 | Request | 3 | Address `assessor` — either add as decision surface or state why it's excluded |
| 3 | Request | 3 | Add structural gate for detecting narrowed surfaces (Section 6 checklist integration) |
| 4 | Concern | 4 | Add maximum renewal count for temporary policy patches |
| 5 | Concern | 4 | Classify CSC patch rules under admission gate categories (or add a category) |
| 6 | Request | 5 | Define trace data source for `agent_override_rate` (navigator/pedagogy trace fields) |
| 7 | Request | 5 | Add minimum volume filter to `fallback_dominance_streak` |
| 8 | Note | 5 | Explicitly state latitude metrics are necessary-but-not-sufficient; reference product metrics |
| 9 | Note | 6 | Clarify whether existing specs are grandfathered or require retroactive compliance |
| 10 | Clarification | 7 | Define "major" for pre-lock latitude review trigger |
| 11 | Gap | New | Define "healthy latitude" in terms of learner outcome value, not just divergence |
| 12 | Gap | New | Add guidance for consistently underperforming agents |
| 13 | Gap | New | State self-governance/lock policy explicitly |

---

## Maintainer Response (2026-02-20)

This response records disposition for each feedback item and whether it is accepted for immediate patch, accepted with scope limits, or deferred.

| # | Reviewer item | Disposition | Maintainer response | Action |
|---|---|---|---|---|
| 1 | Reword "replay/trace integrity" (Section 2) | Accepted | Agreed. Current phrasing is ambiguous against CSC replay semantics. | Update wording to "deterministic artifact integrity and trace integrity." |
| 2 | Address missing `assessor` surface | Accepted (scoped) | `assessor` silence is a gap. For v0, assessor will be explicitly classified as constrained evidence interpretation (not a protected open surface) unless/until an assessor-judgment policy is specified. | Add explicit inclusion/exclusion note in Section 3 with rationale. |
| 3 | Add structural trigger for narrowed surfaces | Accepted | Agreed. "Architecture review required" needs a hard trigger, not only post-hoc metrics. | Add required Section 6 question: "Does this change narrow any Section 3 surface?" with mandatory answer. |
| 4 | Add renewal limit for temporary patches | Accepted | Agreed. Unlimited renewal turns exception into policy bypass. | Add max 2 renewals; after that patch must be promoted (and pass gate) or removed. |
| 5 | Classify CSC deterministic rules under gate | Accepted | Agreed. These must not bypass Section 4. No new category needed at this time. | Classify CSC rules under `replay_integrity` and document classification examples in Section 4. |
| 6 | Define trace source for `agent_override_rate` | Accepted (phased) | Agreed. Metric is under-specified outside bridge context. | Phase 1: scope `agent_override_rate` to decisions where deterministic comparator is trace-recorded. Phase 2: require runtime trace fields for navigator/pedagogy comparator. |
| 7 | Add minimum-volume filter for `fallback_dominance_streak` | Accepted | Agreed. Low-volume days can create false positives. | Add `MIN_DAILY_DECISIONS` gate (default 50) for streak eligibility. |
| 8 | State latitude metrics are necessary-not-sufficient | Accepted | Agreed. Divergence without outcome quality can be harmful. | Add explicit note linking latitude metrics with outcome metrics (bridge completion, mastery progression, drop-off). |
| 9 | Clarify grandfathering vs retroactive compliance | Accepted | Agreed. Requirement should be explicit to avoid ambiguity. | Mark Section 6 as forward-looking, with one-time baseline audit/backlog for existing specs. |
| 10 | Define "major" for pre-lock review | Accepted | Agreed. Trigger must be operationally precise. | Define "major" as any spec/delta that changes Section 3 decision surfaces or introduces new deterministic rules under Section 4. |
| 11 | Define "healthy latitude" | Accepted | Agreed. Current framing is activity-based, not value-based. | Add definition tying latitude to meaningful learner-outcome improvement potential vs fallback-only behavior. |
| 12 | Add policy for underperforming agents | Accepted | Agreed. Governance should prevent both deterministic collapse and unmanaged poor agent performance. | Add remediation rule: tune/replace agent behavior first; do not collapse protected decision surface absent safety/legality breach. |
| 13 | State self-governance/lock policy | Accepted | Agreed. Status should be deliberate and visible. | Add explicit self-governance note: document remains intentionally unlockable, versioned, and reviewed via normal spec process. |

### Notes on currently completed work

- Metric source rule requested in earlier review is already present in `agent_latitude_governance_v0.md` (Section 5).
- CSC replay semantics alignment has already been applied cross-spec; this response aligns governance text with that baseline.

### Implementation sequencing

1. Apply items 1, 3, 4, 5, 7, 8, 10, 11, 12, 13 directly in `agent_latitude_governance_v0.md`.
2. Apply item 2 (assessor classification) in governance and cross-reference runtime wording.
3. Apply item 6 and item 9 with explicit "phased/forward-looking" language and a backlog note.

### Execution Status

Applied on 2026-02-19:
- `agent_latitude_governance_v0.md` updated to v`0.1.1` with accepted feedback incorporated.
- governance file status set to `Locked for implementation`.
- lock file created: `agent_latitude_governance_v0.lock`.
