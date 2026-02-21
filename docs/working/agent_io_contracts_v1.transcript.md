# Review Transcript: agent_io_contracts_v1

Document under review: `agent_io_contracts_v1.md`
Reviewer: Claude (automated spec review)
Date: 2026-02-20

## Overall Assessment

This is the right document at the right time. The spec suite had schema, runtime, scoring, bridge planning, and governance — but no single place defining the concrete call shapes that make them interoperate as a system. This document fills that gap well. The shared envelope, per-agent contracts, fallback matrix, and trace contract are the glue between the other specs.

The main issues are: several payload fields are under-typed in ways that will block implementers, a few fallback behaviors have unstated consequences, and there are two contract ambiguities that could produce divergent implementations.

---

## Item-by-Item Feedback

### Section 3 — Shared Envelope: Approve with requests

The envelope design is clean. Turn-scoped, versioned, with consistent basis fields.

**Request A — clarify orchestrator exclusion from agent enum.**
The `agent` field lists 7 agents. The runtime spec defines 8 (including `orchestrator`). The orchestrator consumes envelopes rather than receiving them, so its exclusion from the enum is correct — but it should be stated explicitly. Otherwise a reader comparing this doc against the runtime agent set will think it was forgotten.

**Request B — clarify `request_id` idempotency semantics during retries.**
`request_id` is described as "idempotency key per agent call within a turn." The safety retry model (runtime spec Section 8) allows up to 2 rewrites of pedagogy/response_editor output. These rewrites are separate agent calls with the goal of producing *different* output. If they share a `request_id`, the "idempotency key" semantics are contradicted (idempotency means same input → same output). If they use different `request_id` values, the idempotency semantics apply only to network-level dedup of a single call.

Clarify: `request_id` is a dedup key for infrastructure-level retries of the same call, not a key spanning deliberate re-invocations. Each distinct orchestrator invocation of an agent (including safety rewrites) gets a unique `request_id`.

**Note — `time_budget_ms` has no guidance.**
Including it in the envelope is good. But there's no guidance on reasonable ranges, whether budgets differ per agent, or whether the orchestrator can dynamically allocate budget (e.g., giving bridge_planner more time when planning a complex path). This is likely an implementation concern, not a contract one, but a brief note ("budget allocation is orchestrator policy, not contract-defined") would prevent someone from treating the field as decorative.

### Section 4 — Shared Runtime Types: Approve with requests

**Request A — clarify mode authority for `NodeCandidate.mode_hint`.**
The navigator produces candidates with `mode_hint`. The pedagogy agent later drafts a response for a mode. Who has final authority over mode selection? The runtime spec execution order (Section 5) implies the orchestrator selects the mode and hands it to pedagogy. If `mode_hint` is advisory and the orchestrator or pedagogy may override it, state that. If the orchestrator is bound by it (absent an override condition), state that. Without this, navigator and pedagogy implementers will make conflicting assumptions.

**Request B — note that `DeterministicRankedCandidate.terms` structure varies by agent/policy.**
`terms: object` is intentionally flexible, but the bridge planning policy defines specific term names (`mastery_gap`, `distance_to_goal`, `load`, etc.) while the navigator may use different terms. A reader tracing a term from a trace record back to a policy needs to know which agent produced it. Add a note that the `terms` structure is agent-specific and should be interpreted in context of the producing agent's ranking policy.

### Section 5.1 — `learner_modeler`: Approve

Clean, deterministic, no latitude. The `projection_hash` trace field is a good addition.

**Note — hash algorithm unspecified.**
`projection_hash` and the trace contract's `input_hash`/`output_hash` (Section 9) all rely on hashing but don't specify the algorithm. For cross-implementation replay verification, the hash algorithm must be deterministic and agreed. This can be deferred to implementation guidance but should be flagged as an open item.

### Section 5.2 — `navigator`: Approve with request

The contract directly addresses the governance doc's trace data gap for `agent_override_rate` — the navigator must include `deterministic_ranked_candidates` and `selection_source`. Good.

**Request — justify or remove `deterministic_fallback: enabled: true`.**
The request payload includes `deterministic_fallback: enabled: true`. If this is always `true`, it's dead configuration that will confuse implementers ("when would I set this to false?"). If there is a scenario where it's `false` (e.g., a test harness, or a future mode where the navigator must select or fail), document that scenario. Otherwise remove the field — the fallback requirement is already implicit in the contract and the orchestrator fallback matrix.

### Section 5.3 — `bridge_planner`: Approve

Contract-by-reference is the right call. No duplication with bridge planning policy.

### Section 5.4 — `pedagogy`: Approve with request

**Request — specify minimum shape for `bridge_context`.**
`bridge_context: optional object` is the payload when the pedagogy agent operates in bridge mode. Pedagogy needs to know at minimum:
- current position in bridge path
- goal node
- remaining bridge steps
- current bridge node's mastery gap

Leaving this as untyped `object` forces implementers to guess what the orchestrator will provide. Define a minimum shape (even if extensible), or cross-reference the bridge plan response fields that should be forwarded.

### Section 5.5 — `assessor`: Approve with concerns

**Concern A — forward-references an uncommitted governance change.**
The contract states assessor is a "constrained evidence interpretation surface (not a protected open-latitude surface in governance v0.1.1)." This references the governance transcript's accepted-but-not-yet-applied resolution (item 2). If the governance doc is updated before this contract is locked, no issue. If this contract is locked first, it references a classification that doesn't yet exist in the governance doc. Coordinate the two updates, or add a note: "pending governance v0.1.1 update; if governance classification changes, reassess this contract."

**Concern B — assessor receives `pedagogy_output: MessageDraft`.**
This means the assessor sees the full pedagogy draft, including learner-facing message text. This is necessary for interpreting the learner's response in context. But it also means the assessor could be influenced by the pedagogy framing when interpreting evidence (e.g., if the pedagogy draft contained a leading hint, the assessor might score the learner's response differently). This is probably fine and intentional, but the coupling should be acknowledged — the assessor's evidence interpretation is not independent of the pedagogy strategy.

### Section 5.6 — `safety_policy`: Approve with request

**Request — specify minimum shape for `learner_context`.**
Same issue as `bridge_context` in pedagogy. `learner_context: object` is untyped. For safety evaluation, the agent likely needs at minimum: learner age/profile, content sensitivity flags, session history indicators. Define a minimum shape or list the expected fields with optionality markers. An under-specified safety input is a particularly risky gap — it could lead to implementations that omit context the safety policy needs to make correct decisions.

### Section 5.7 — `response_editor`: Approve

Clean. The constraint that it "must not change selected node legality or event semantics" is an important invariant.

### Section 6 — Orchestrator Arbitration Contract: Approve with concerns

The fallback matrix is the operational heart of the runtime and it's good to have it in one place.

**Concern A — pedagogy retry count differs from runtime spec.**
The fallback matrix says pedagogy timeout → "retry once, else TutorTurnError(agent_timeout)." That's 2 total attempts. The runtime spec's safety retry model (Section 8) allows "2 rewrites (3 total attempts including initial)." These are different mechanisms (pedagogy timeout vs safety rejection rewrite), but the difference in retry counts is unstated. Clarify: is the pedagogy timeout retry separate from and in addition to safety rewrites? Can a single turn have up to 2 pedagogy attempts and then up to 3 safety attempts on the successful pedagogy output? The total worst-case call count per turn should be derivable from this section.

**Concern B — assessor fallback has an unstated learner-visible consequence.**
`assessor invalid_output → treat as zero intents for turn, keep response path` means: the learner sees a full response (pedagogy + editor output) but no events are committed. If the learner answered a check question correctly and the assessor failed, the learner gets feedback but no mastery update. On the next turn, the system will behave as if the attempt never happened. This is a defensible choice (data integrity over progress), but the consequence should be stated explicitly so that the pedagogy agent (or orchestrator) can adjust the response — e.g., by appending a "we couldn't record your progress, you may see this question again" note.

**Concern C — response_editor failure severity.**
`response_editor timeout/hard_fail → fail turn (agent_timeout)` is aggressive. The alternative — returning the safety-approved but unformatted draft — would preserve the turn at the cost of potentially violating cognitive-load constraints. The doc should state the rationale: failing the turn is preferred because an unformatted response could violate the readability contract and degrade the learner experience. If the team would prefer the fallback-to-unformatted approach, this is the place to decide.

### Section 7 — Status and Error Semantics: Approve

Clean granularity. The distinction between `abstain` (deliberate non-selection) and `timeout` (couldn't respond in time) is useful for diagnostics.

### Section 8 — Cross-Agent Invariants: Approve

All invariants are correct and traceable to the canonical schema and runtime spec. No issues.

### Section 9 — Trace Contract: Approve with note

**Note — assessor trace expectations under constrained classification.**
The additional trace fields (deterministic comparator, selection source, rejection reason) apply to "open decision surfaces (navigator, bridge_planner, pedagogy)." The assessor, classified as constrained, is excluded. If a future governance revision reclassifies assessor as an open surface, the trace contract here will need to be extended. Worth noting as a known dependency.

### Section 10 — Replay Contract: Approve

Consistent restatement of CSC patch replay semantics. No issues.

### Section 11 — Validation Rules: Approve

`explicit_next_action must match one options item` is a good structural catch. All rules are traceable to upstream specs.

### Section 12 — Implementation Checklist: Approve

Comprehensive. Covers the right artifacts.

---

## Structural Gaps

### Gap 1 — Orchestrator contract is implicit

The orchestrator is the only runtime agent without its own contract section. It's the consumer of all envelopes, not a callee, so it correctly doesn't appear in the agent enum. But its obligations are scattered across Section 6 (fallback matrix), Section 8 (invariants), and the runtime spec. Consider adding a brief "Orchestrator obligations" subsection consolidating: what it must validate before committing, what invariants it enforces, and what trace fields it owns (the top-level trace metadata that isn't contributed by any individual agent).

### Gap 2 — No contract versioning strategy

The document defines payload shapes but doesn't address how contracts evolve. If `pedagogy` needs a new field in its request payload in v1.1, does that require a new version of this entire document? Can individual agent contracts be versioned independently? The envelope has no `contract_version` field. For a v1.0 this is fine, but a note on the intended evolution strategy would help.

### Gap 3 — No latency or throughput expectations

`time_budget_ms` exists in the envelope but there's no guidance on expected latency profiles. For implementation planning, it matters whether `learner_modeler` is expected to respond in 50ms (cached projection lookup) or 500ms (full recomputation), and whether `pedagogy` is expected in 200ms (template expansion) or 3000ms (LLM inference). Even rough order-of-magnitude guidance would help implementers set realistic budgets and identify which agents are on the critical path.

---

## Summary of Actions

| # | Type | Section | Action |
|---|---|---|---|
| 1 | Request | 3 | State orchestrator exclusion from agent enum explicitly |
| 2 | Request | 3 | Clarify `request_id` idempotency as infrastructure-level dedup |
| 3 | Note | 3 | Note that `time_budget_ms` allocation is orchestrator policy |
| 4 | Request | 4 | Clarify mode authority: who overrides `NodeCandidate.mode_hint`? |
| 5 | Request | 4 | Note that `DeterministicRankedCandidate.terms` is agent-specific |
| 6 | Note | 5.1 | Flag hash algorithm as open implementation item |
| 7 | Request | 5.2 | Justify or remove `deterministic_fallback: enabled: true` |
| 8 | Request | 5.4 | Define minimum shape for `bridge_context` |
| 9 | Concern | 5.5 | Coordinate assessor classification with governance doc update |
| 10 | Concern | 5.5 | Acknowledge assessor-pedagogy coupling in evidence interpretation |
| 11 | Request | 5.6 | Define minimum shape for `learner_context` |
| 12 | Concern | 6 | Clarify pedagogy retry count vs safety rewrite count and total worst-case |
| 13 | Concern | 6 | State assessor-fallback learner-visible consequence |
| 14 | Concern | 6 | State rationale for response_editor failure severity |
| 15 | Note | 9 | Note assessor trace extension dependency on future governance change |
| 16 | Gap | New | Consolidate orchestrator obligations into a subsection |
| 17 | Gap | New | Note contract versioning strategy (or explicitly defer) |
| 18 | Gap | New | Provide order-of-magnitude latency expectations per agent |

---

## Maintainer Response (2026-02-20)

Disposition legend:
- `Accepted`: will be applied in next spec patch.
- `Accepted (scoped)`: accepted with narrower v1 scope.
- `Deferred`: intentionally postponed; tracked as backlog item.
- `Rejected`: not adopted.

| # | Reviewer item | Disposition | Maintainer response | Planned action |
|---|---|---|---|---|
| 1 | Explicitly state orchestrator exclusion from `agent` enum | Accepted | Agreed. Omission was intentional but implicit. | Add explicit note in Section 3: orchestrator is envelope coordinator, not envelope callee. |
| 2 | Clarify `request_id` idempotency during retries | Accepted | Agreed. Must distinguish infra retry from deliberate re-invocation. | Define `request_id` as per-invocation dedup key; safety rewrites get new `request_id`. |
| 3 | `time_budget_ms` guidance | Accepted (scoped) | Agreed this is policy-owned, not contract-owned. | Add note: budget allocation is orchestrator policy; contract only carries budget. |
| 4 | Mode authority for `mode_hint` | Accepted | Agreed. Current authority chain is implicit. | Add rule: `mode_hint` is advisory; orchestrator owns final mode selection. |
| 5 | `DeterministicRankedCandidate.terms` is agent-specific | Accepted | Agreed. | Add explicit interpretation rule and producing-agent context requirement. |
| 6 | Hash algorithm unspecified | Accepted (scoped) | Agreed; needed for cross-implementation verification. | Add open item: standardize hash algorithm/canonicalization (likely SHA-256 over normalized JSON). |
| 7 | Justify/remove `deterministic_fallback.enabled` | Accepted | Agreed this is dead config in v1. | Remove field from navigator request payload. |
| 8 | Minimum `bridge_context` shape | Accepted | Agreed. | Add typed minimum shape (goal, current step index, remaining path, current-node gap). |
| 9 | Assessor classification depends on governance update | Accepted (resolved) | This dependency is now resolved: governance v0.1.1 is already updated and locked with constrained assessor classification. | Add reference note to governance v0.1.1 lock baseline. |
| 10 | Acknowledge assessor-pedagogy coupling | Accepted | Agreed. Coupling is intentional and should be explicit. | Add note in assessor contract that evidence interpretation is contextual to pedagogy output. |
| 11 | Minimum `learner_context` shape for safety | Accepted | Agreed. | Add typed minimum shape (readability profile, safety flags, recent safety-relevant turn summary). |
| 12 | Clarify pedagogy retry vs safety rewrite counts | Accepted | Agreed. Retry layers are distinct and must be composable. | Add explicit sequencing and worst-case call-count formula. |
| 13 | Assessor fallback learner-visible consequence | Accepted | Agreed. | Add orchestrator rule: when assessor fails and zero intents are used, include trace flag and optional learner-facing progress-record note policy. |
| 14 | Rationale for response_editor failure severity | Accepted | Agreed. | Add rationale: failing turn preserves readability/safety contract over unformatted fallback. |
| 15 | Note assessor trace dependency if governance changes | Accepted | Agreed. | Add dependency note in Section 9. |
| 16 | Consolidate orchestrator obligations subsection | Accepted | Agreed. | Add dedicated subsection listing validation/commit/trace ownership obligations. |
| 17 | Contract versioning strategy | Accepted (scoped) | Agreed. Full per-agent independent versioning is out of v1 scope. | Add v1 strategy: document-level semver, additive field rules, breaking-change handling via new major. |
| 18 | Latency/throughput guidance | Deferred | Useful, but better in runtime SLO/ops doc than protocol contract. | Add explicit defer note and cross-reference future ops/SLO spec backlog. |

### Consolidated decisions

Accepted now: 17  
Deferred: 1 (`#18`)  
Rejected: 0

### Patch plan for `agent_io_contracts_v1.md`

1. Clarify envelope semantics and orchestrator exclusion (`#1-3`).
2. Tighten shared runtime type authority and comparator semantics (`#4-5, #7`).
3. Add minimum typed context payloads (`#8, #11`).
4. Align assessor contract notes with governance baseline and coupling (`#9-10, #15`).
5. Expand orchestration failure semantics and retry accounting (`#12-14, #16`).
6. Add v1 contract evolution strategy and defer latency guidance to ops spec (`#17-18`).

### Execution Status

Applied on 2026-02-19:
- `agent_io_contracts_v1.md` updated to v`1.0.1` with all accepted transcript items implemented.
- deferred item `#18` preserved as explicit v1 defer in the spec.
- status set to `Locked for implementation`.
- lock file created: `agent_io_contracts_v1.lock`.

---

## Reviewer Sign-Off (2026-02-20)

Decision: Lock and move on. No second review cycle needed.

All 17 accepted items have clear, actionable resolutions. The single deferral (`#18` — latency guidance to ops/SLO spec) is well-reasoned; latency expectations are operational guidance, not protocol contracts.

One dependency to confirm: item `#9` states "governance v0.1.1 is already updated and locked with constrained assessor classification." The assessor contract language in this spec depends on that classification being in place. As long as that lock is confirmed, the coordination risk is resolved.

The patch plan's 6 batches are logically grouped and have no ordering dependencies between them. Patch can be applied in any convenient sequence.
