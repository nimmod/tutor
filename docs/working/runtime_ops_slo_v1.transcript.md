# Review Transcript: runtime_ops_slo_v1

Document under review: `runtime_ops_slo_v1.md`
Reviewer: Claude (automated spec review)
Date: 2026-02-20

## Overall Assessment

This document fills the operational gap that was explicitly deferred from the agent I/O contracts spec (item #18). It covers the right surface area: SLIs/SLOs, agent budgets, degradation levels, error budgets, release gates, and incident playbooks. The structure follows standard SRE practice and the targets are reasonable for a multi-agent LLM-backed runtime.

The main issues are: an ambiguity in the budget allocation model that will produce divergent implementations, several degradation actions that are too imprecise to execute, and a few SLI definitions that need tighter boundary statements.

---

## Item-by-Item Feedback

### Section 3 — SLI Definitions: Approve with request

**Request — make the availability vs success distinction explicit.**
`turn_availability` counts only `internal_error` and `agent_timeout` as failures. `turn_success_rate` counts any non-`TutorTurnResponse` outcome as failure. This means turns that fail with `no_legal_move`, `bridge_too_long`, `goal_unavailable`, or `safety_blocked` count against success but not availability — they represent correct system behavior for requests that can't produce a learner response.

This distinction is the right design, but it's implicit. An engineer configuring alerts could reasonably argue that `safety_blocked` (which may indicate a model behavior problem) should count against availability. State the rationale explicitly: availability measures "system is functioning correctly," success measures "system produced a usable learner outcome." Legitimate refusals (safety, legality) are correct functioning, not availability failures.

### Section 4 — SLO Targets: Approve with note

**Note — turn p95 is tight for bridge mode.**
Adding individual agent p95s for a bridge turn (the most latency-intensive path): modeler(200) + navigator(250) + bridge_planner(600) + pedagogy(2200) + assessor(450) + safety(350) + editor(300) = 4350ms. This exceeds the 3500ms turn p95 target. The turn p95 is across all modes, and most turns skip bridge_planner, so the cross-mode distribution absorbs this. But bridge-mode turns may structurally breach the turn p95 at steady state. Consider either:
- adding a mode-specific latency SLO (bridge turns allowed higher p95), or
- noting that bridge mode is expected to contribute disproportionately to tail latency and is tracked but not separately alerted.

### Section 4.3 — Correctness and Replay SLOs: Approve with note

**Note — replay page threshold vs SLO gap is intentional but unstated.**
The replay validation SLO is >= 99.9%, but the page threshold (Section 9) fires at < 99.0% on a single nightly run. The SLO can be breached (say, 99.5% pass rate) without paging. This is reasonable — the SLO is tracked over rolling 28 days, and paging fires on acute drops. But the gap should be stated: "replay SLO is monitored continuously; paging fires only on acute single-run drops to catch regressions quickly without over-alerting on noise."

### Section 5 — Time Budget Allocation: Request changes

**Request — resolve the reservation vs mode-weight ambiguity.**
The text says: "reserve 15% of turn budget for safety + response editor + commit overhead" then "allocate remaining budget across upstream agents by mode." But the mode weights already include safety (10%) and editor (5%), summing to 15%, and the total weights sum to 100% of the full budget, not 85%.

Two readings are possible:
1. The 15% reservation is a guaranteed floor. The mode weights allocate the full budget. Safety + editor get at least 15% even if mode weights would suggest less.
2. The 15% is set aside first. The mode weights apply only to the remaining 85%, meaning safety + editor get 15% + (15% of 85%) = 27.75%.

These produce very different budgets. If the intended model is (1), remove the "remaining" language and state: "mode weights allocate the full turn budget; safety + editor share is guaranteed a 15% floor regardless of mode." If (2), adjust the mode weights to sum to 100% of the 85% remainder and exclude safety/editor from them.

**Request — define "critically degraded mode."**
The constraint "never allocate below 100ms to deterministic/control agents unless turn-level budget is critically degraded mode" references an undefined state. What triggers critically degraded mode? Is it degradation Level 3 from Section 8? A turn budget below some absolute floor? This exception needs a concrete trigger condition, otherwise an implementer won't know when the 100ms floor can be breached.

### Section 6 — Throughput and Capacity: Approve

Targets are reasonable. The 30% headroom requirement and autoscale triggers are well-specified.

### Section 7 — Error Budget: Approve

Standard SRE burn-rate model. The three-tier alert speed and the change-freeze on budget exhaustion are good escalation practice.

### Section 8 — Degradation and Backpressure: Approve with requests

The three-level structure and the "never degrade" invariants list are well-designed.

**Request A — clarify Level 1 "shorten pedagogy response target length."**
The cognitive-load policy (runtime spec Section 11) defines "max 2 short paragraphs." Does Level 1 reduce this to 1 paragraph? A tighter word count? A prompt-level instruction to the pedagogy agent? The degradation action must be precise enough for an implementer to know what changes. Reference the specific constraint being tightened and the degraded value.

**Request B — clarify Level 1 "tighten bridge planning max exploration."**
This presumably means reducing `MAX_BRIDGE_PATH_LEN` below 6. The bridge planning policy defines `MAX_BRIDGE_PATH_LEN = 6` as a constant, and the planning error `bridge_too_long` fires when paths exceed it. Reducing this under degradation means the bridge planner will return `bridge_too_long` for paths that would normally succeed. State this consequence explicitly: degradation Level 1 may increase `bridge_too_long` error rate and this is an accepted tradeoff.

Also clarify the mechanism: does the orchestrator pass a reduced `max_path_len` to the bridge planner, or does it reduce the number of planning iterations? The bridge planning policy has no provision for a variable path limit — it uses the constant. If the limit is dynamic under degradation, the bridge planner contract needs an input parameter for it, or the orchestrator enforces it externally.

**Request C — clarify Level 2 "skip optional assessor secondary evidence extraction."**
The assessor contract (agent_io_contracts Section 5.5) allows 0-2 event intents. Does "secondary evidence extraction" mean skipping the second intent? Or is it an internal sub-process within the assessor? The degradation action must map to a concrete behavior the assessor (or orchestrator) can implement. If it means "cap assessor at 1 event intent," state that.

### Section 9 — Alerts and Paging: Approve

Thresholds are well-calibrated. The distinction between page-immediately (acute, severe) and ticket (sustained, moderate) is clear.

### Section 10 — Observability: Approve

**Note — `learner_id (hashed)` is good privacy practice.** The hashing approach should be consistent across all observability surfaces so that traces, logs, and metrics can be correlated without exposing PII. This is an implementation detail, not a spec concern, but worth flagging.

### Section 11 — Release Gates: Approve

The gate criteria are concrete and verifiable. The rollback triggers are appropriately conservative.

### Section 12 — Incident Playbook: Approve

Severity mapping aligns with the SLO tiers. Sev1 for safety/trace integrity is the right priority call. Mandatory artifacts list is good.

### Section 13 — Known Deferrals: Approve

Provider-specific latency, regional SLOs, and cost-per-turn are all reasonable to defer. Each has a clear scope boundary.

---

## Structural Gaps

### Gap 1 — No SLI for `as_of` consistency enforcement

The cross-spec rule (canonical schema, runtime, bridge policy) requires `as_of` to match across all agents within a turn. This is a correctness invariant, not just a trace field. Is it validated at runtime (orchestrator rejects mismatched envelopes) or only at replay (nightly job catches mismatches after the fact)? If only at replay, a bug that passes mismatched `as_of` values would be undetected until the next nightly run. Consider adding a runtime-level assertion that `as_of` matches across all envelopes within a turn, tracked as an SLI (violation rate should be 0.0%).

### Gap 2 — No mention of governance latitude metrics interaction

The agent latitude governance doc defines weekly metrics (`agent_override_rate`, `bridge_agent_selection_rate`, etc.) with alert thresholds. These are product/architecture metrics, not SLOs. But degradation modes (Section 8) can affect them — Level 2 enforces deterministic fallback on navigator timeout, which would push `agent_override_rate` toward zero during degradation periods. The ops doc should note that degradation levels may suppress latitude metrics and that governance metric evaluation should exclude or annotate periods of active degradation.

### Gap 3 — No retry budget accounting formula

Section 5 states "retry invocations consume the same turn budget pool." Section 6 of the I/O contracts doc specifies pedagogy gets 1 retry on timeout and safety gets 2 rewrites. But the total worst-case budget consumption for a turn is not derived anywhere. For a bridge turn with pedagogy retry + 2 safety rewrites: the pedagogy agent could consume up to 2x its allocation, and safety could consume up to 3x its allocation, all from the same pool. The remaining agents would get squeezed. Derive the worst-case total and confirm the turn p99 budget can accommodate it, or state that retry budget starvation is addressed by the hard timeout caps.

---

## Summary of Actions

| # | Type | Section | Action |
|---|---|---|---|
| 1 | Request | 3 | Make availability vs success SLI boundary explicit with rationale |
| 2 | Note | 4.1 | Acknowledge bridge mode disproportionate tail latency contribution |
| 3 | Note | 4.3 | State replay page-vs-SLO gap rationale |
| 4 | Request | 5 | Resolve reservation vs mode-weight budget ambiguity |
| 5 | Request | 5 | Define "critically degraded mode" trigger condition |
| 6 | Request | 8 | Clarify Level 1 pedagogy response shortening (degraded value) |
| 7 | Request | 8 | Clarify Level 1 bridge planning tightening (mechanism, consequence) |
| 8 | Request | 8 | Clarify Level 2 assessor "secondary evidence extraction" |
| 9 | Gap | New | Add runtime SLI for `as_of` consistency enforcement |
| 10 | Gap | New | Note degradation impact on governance latitude metrics |
| 11 | Gap | New | Derive or bound worst-case retry budget consumption per turn |

---

## Maintainer Response (2026-02-20)

Disposition legend:
- `Accepted`: apply in next patch.
- `Accepted (scoped)`: apply with bounded v1 scope.
- `Deferred`: intentionally postponed.
- `Rejected`: not adopted.

| # | Reviewer item | Disposition | Maintainer response | Planned action |
|---|---|---|---|---|
| 1 | Availability vs success boundary rationale | Accepted | Agreed. Distinction is correct but currently implicit. | Add explicit rationale text in Section 3 with examples (`safety_blocked`, `no_legal_move`, `bridge_too_long`, `goal_unavailable`). |
| 2 | Bridge mode tail-latency note | Accepted | Agreed. Aggregate turn p95 can hide bridge-specific tails. | Add note in Section 4.1 and add bridge-mode informational SLI tracking (non-paging) in Section 4/9. |
| 3 | Replay page-vs-SLO gap rationale | Accepted | Agreed. This is intentional but unstated. | Add explanatory note in Section 4.3 and cross-reference page policy in Section 9. |
| 4 | Budget reservation vs mode-weight ambiguity | Accepted | Agreed. Current wording is ambiguous and can produce divergent implementations. | Normalize policy to full-budget mode weights with explicit 15% floor for safety+editor; remove “remaining budget” phrasing. |
| 5 | Define “critically degraded mode” trigger | Accepted | Agreed. Exception path must be machine-triggerable. | Define trigger as active Degradation Level 3 or explicit turn budget below fixed floor; make threshold explicit. |
| 6 | Clarify Level 1 pedagogy shortening | Accepted | Agreed. Action must be implementable. | Specify concrete degraded value (e.g., max 1 short paragraph + 1 action line). |
| 7 | Clarify Level 1 bridge tightening mechanism/consequence | Accepted | Agreed. Must state both mechanism and tradeoff. | Define mechanism as orchestrator-passed temporary `max_bridge_path_len_override` and state expected increase in `bridge_too_long` during degradation. |
| 8 | Clarify Level 2 assessor secondary extraction | Accepted | Agreed. Current phrase is too vague. | Define as “cap assessor outputs to one intent and skip optional secondary evidence derivation.” |
| 9 | Add runtime SLI for `as_of` consistency | Accepted | Agreed. This is a correctness invariant and should be real-time monitored. | Add `as_of_consistency_violation_rate` SLI with target `0.0%`; page on any sustained non-zero rate. |
| 10 | Note degradation impact on latitude metrics | Accepted | Agreed. Governance metrics should not be interpreted naively during active degradation. | Add annotation rule: governance dashboards must tag/exclude degradation windows from baseline-latitude interpretation. |
| 11 | Derive/bound worst-case retry budget consumption | Accepted | Agreed. Retry layers need explicit budget guardrail. | Add worst-case formula and statement that hard timeout caps + shared pool enforce upper bound; include planning guidance. |

### Consolidated decisions

Accepted now: 11  
Deferred: 0  
Rejected: 0

### Patch plan for `runtime_ops_slo_v1.md`

1. Clarify SLI semantics and rationale (`#1, #3, #9`).
2. Resolve budget model ambiguity and degraded-mode trigger (`#4, #5, #11`).
3. Make degradation actions executable and explicit (`#6, #7, #8`).
4. Add bridge-tail and governance-interaction notes (`#2, #10`).

### Execution Status

Applied on 2026-02-20:
- `runtime_ops_slo_v1.md` updated to v`1.0.1`.
- all 11 accepted transcript items implemented.
- budget policy ambiguity resolved (full-budget weights + explicit safety/editor floor).
- `as_of` consistency SLI and paging rule added.
- degradation actions now use concrete operational values.

---

## Reviewer Sign-Off (2026-02-20)

Decision: Lock and move on. No second review cycle needed.

All 11 items accepted with precise, actionable resolutions. No deferrals or rejections.

Notable responses:
- Item `#4` (budget model) — normalizing to full-budget mode weights with an explicit 15% floor for safety+editor removes the ambiguity cleanly without restructuring the allocation model.
- Item `#7` (bridge tightening mechanism) — introducing `max_bridge_path_len_override` as an orchestrator-passed parameter correctly identifies that the bridge planning policy needs a dynamic input for degradation rather than external enforcement. This is a minor bridge planner contract extension that should be cross-referenced when the bridge policy is next patched.

Patch plan is clean. The 4 batches have no ordering dependencies.
