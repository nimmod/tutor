# Review Transcript: learning_content_generation_v1

Document under review: `learning_content_generation_v1.md`
Reviewer: Claude (automated spec review)
Date: 2026-02-20

## Overall Assessment

This spec fills a critical gap — until now, the spec suite defined how the runtime selects nodes and modes, but not where the actual learning content comes from. The data model is well-structured, the principles (graph-constrained, immutable, deterministic serving with non-deterministic generation) are sound and consistent with the rest of the suite. The publish lifecycle and trace integration are clean.

The main issues are: a cross-spec integration gap with the pedagogy agent contract, several validation gates that claim deterministic status but lack defined methods, and missing curriculum lineage interaction rules for content versioning.

---

## Item-by-Item Feedback

### Section 3 — Principles: Approve

All four principles are sound and consistent with the spec suite. Principle 3 (deterministic serving, non-deterministic generation) is the right architectural split — it aligns exactly with the CSC patch's replay semantics (replay resolves recorded identifiers, doesn't regenerate).

### Section 4.1 — ContentUnit: Approve with requests

The data model is comprehensive. The key tuple `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)` with monotonic `content_version` is well-designed. Provenance and integrity fields are good additions.

**Request A — type-constrain `expected_answer` per check type.**
`expected_answer: object` is untyped, but the answer format depends on `type`:
- `mcq`: option index or label
- `short_answer`: text or text pattern
- `numeric`: number or range
- `proof_skeleton`: structured proof template

An implementer generating checks doesn't know what shape to produce. At minimum, add per-type guidance in a note or define a discriminated union. Without this, validation gate "checks/rubrics align with declared expected answers" (Section 6) can't be implemented — you can't validate alignment between a check and an answer of unknown structure.

**Request B — state that `options` is required when `type=mcq`.**
`options` is marked optional on checks. For MCQ checks, options are structurally required (the learner needs choices). State the constraint: `options` is required when `type=mcq` and must contain at least 2 items.

**Note — body structure allows cross-mode content.**
The body is a flat bag (explanation_blocks, worked_examples, checks, hints, misconceptions, bridge_step_note). Nothing prevents a `check`-mode unit from including explanation_blocks, or a `learn`-mode unit from including checks. The mode minimum requirements (Section 7) define floors, not ceilings. This is probably intentional — an explanation block in a check unit could provide context. If so, state that explicitly: mode minimums are floors; additional body sections are permitted and may be used by the pedagogy agent for contextual enrichment.

### Section 4.2 — ContentBundle: Approve

Clean serving optimization. Correctly positioned as optional and non-authoritative.

### Section 5 — Generation Contracts: Approve with requests

**Request A — define `learner_band`.**
The generation context includes `learner_band: optional string` but this term doesn't appear in any upstream spec. The canonical schema has `mastery` (0-1) and `disposition`, but no band concept. Is this a coarse proficiency bucket (e.g., beginner/intermediate/advanced) derived from mastery? A manually-assigned classification? Define it, or reference how it's derived from existing schema fields. Without a definition, generation implementations will invent incompatible interpretations.

**Request B — define what `blocked` status means in generation response.**
`GenerateContentResponse.status` can be `ok | blocked | failed`. `ok` and `failed` are self-explanatory. What does `blocked` mean in a generation context? Is it a safety block (the content request itself is flagged)? A policy block (generation is not permitted for this node/mode)? A prerequisite block (content for required parents must exist first)? The diagnostic codes should disambiguate, but the status semantics should be defined.

### Section 6 — Validation Gates: Approve with concerns

**Concern A — "no prerequisite contradiction" is not deterministically validatable as stated.**
The gate says content must not instruct skipping required parents. Detecting this requires understanding the semantic meaning of the generated text — for example, recognizing that "you can skip the previous section" contradicts the graph. This is an NLP/LLM task, not a deterministic validation. Either:
- narrow the rule to something structurally checkable (e.g., content must not reference node IDs that aren't in the prerequisite subgraph), or
- reclassify this as a non-deterministic quality gate (LLM-assisted review), separate from the deterministic structural/semantic gates.

Calling a non-deterministic check a "deterministic gate" undermines the spec suite's careful distinction between deterministic and agent-judgment layers.

**Concern B — "readability/profile constraints satisfied" lacks a defined method.**
The cognitive-load policy (runtime spec Section 11) defines output constraints ("max 2 short paragraphs"), but those apply to final learner-facing messages after response_editor formatting. Content units are upstream — they're raw material the pedagogy agent compiles into a MessageDraft. What readability constraints apply to raw content units? Flesch-Kincaid thresholds? Word/sentence count limits? These must be specified for the gate to be implementable.

**Concern C — safety gate process unclear.**
The safety gate references "safety policy pass." At runtime, the `safety_policy` agent is an online agent in the orchestration pipeline. Content validation is an offline process (content is generated and validated before being served). Is the safety gate here the same `safety_policy` agent invoked offline? A separate static safety checker? A different policy? The safety mechanism for content validation should be identified explicitly, especially since content persists long-term (a safety gap in content validation is worse than in a single runtime turn).

### Section 7 — Mode Minimum Requirements: Approve with requests

**Request A — define "low-load check" for bridge mode.**
Bridge mode requires "at least 1 low-load check item." Low-load is not defined. Is this:
- a difficulty threshold (e.g., `difficulty < 0.3`)?
- an estimated_minutes threshold (e.g., `estimated_minutes <= 3`)?
- a qualitative check-type constraint (e.g., MCQ only, no proof_skeleton)?

This is a validation gate input — without a concrete definition, the gate can't enforce it.

**Request B — clarify reflect mode prompt form.**
Reflect mode requires "at least 1 reflection prompt in explanation/check form." The content model doesn't have a `reflection_prompt` field type. Is a reflection prompt stored as an `explanation_block`? A `check` with a specific type? This should map to concrete body fields.

### Section 8 — Publish and Lifecycle: Approve with concern

**Concern — curriculum lineage interaction is missing.**
Content units are keyed by `curriculum_version`. When a curriculum bumps from version 3 to version 4:
- Content for version 3 is no longer servable for version 4 learners.
- If a node is unchanged across versions (lineage type=unchanged), must new content be generated for version 4? Or can the version 3 content carry forward?

The canonical schema defines lineage mappings (unchanged, rename, split, merge, retired). Content should interact with lineage:
- `unchanged`/`rename`: prior content could be re-published under the new key (or automatically carried forward).
- `split`: prior content is invalid for the new fine-grained nodes; new content required.
- `merge`: prior content from any source node could seed generation for the merged node.
- `retired`: prior content should be retired.

Without lineage rules, every curriculum version bump requires regenerating all content from scratch, even for unchanged nodes. This is an operational scalability concern.

### Section 9 — Serving Policy: Approve with request

**Request — define how content reaches the pedagogy agent.**
The serving policy states "pedagogy may consume structured ContentUnit.body and compile into MessageDraft." But the pedagogy agent's request payload (agent_io_contracts Section 5.4) includes `selected_node`, `mode`, `learner_input`, `cognitive_profile`, and `bridge_context` — it does not include a content_unit_id or content body.

How does the pedagogy agent get the content? Options:
1. Orchestrator resolves content and includes it in the pedagogy request payload (requires extending the I/O contract).
2. Pedagogy agent resolves content itself (breaks the orchestrator-as-coordinator pattern).
3. Content is pre-loaded into a shared context accessible to all agents (requires defining that context).

This is a cross-spec integration gap. The serving policy needs to specify the delivery mechanism, and the agent I/O contracts need a corresponding payload extension.

### Section 10 — Replay and Trace: Approve

Clean. `content_unit_id` + `canonical_hash` in trace enables deterministic replay without regeneration. The `source` field capturing which serving path was taken is useful for operational analysis.

### Section 11 — Corrections and Retractions: Approve

Consistent with canonical schema's immutability patterns. New version + retire old is the right approach.

### Section 12 — Operational Metrics: Approve

Good set. `on-demand generation fallback rate` is particularly important — a high rate indicates pre-generation coverage gaps.

### Section 13 — Security and Privacy: Approve with note

**Note — clarify prompt template storage.**
The provenance stores `prompt_template_version` but not the prompt content. The doc says "not raw secret prompts containing credentials." Does this mean prompt templates are stored in a separate, access-controlled system referenced by version? If so, state that. If prompt templates are not persisted at all, the provenance is incomplete for auditability (you'd know which version was used but couldn't inspect what it contained).

### Section 14 — Open Decisions: Approve

All three deferrals are reasonable and bounded.

---

## Structural Gaps

### Gap 1 — Pedagogy I/O contract extension

The content serving policy and the pedagogy agent contract don't connect. The pedagogy agent needs content to compile into a MessageDraft, but its request payload has no content field. One of the two specs needs to be extended. This is the highest-priority gap — without it, the content generation spec can't be implemented end-to-end.

### Gap 2 — Curriculum lineage content carry-forward

No rules for how content interacts with curriculum version transitions. For a system designed around curriculum evolution (the lineage model is a core schema feature), content versioning must account for it. Without carry-forward rules, content regeneration cost scales linearly with curriculum versions for unchanged nodes.

### Gap 3 — Generation-time safety vs runtime safety

The document references "safety policy pass" as a validation gate but doesn't identify whether this is the runtime `safety_policy` agent, an offline equivalent, or a separate system. Content safety validation has different characteristics than runtime safety (content persists, is served to many learners, and errors compound). The safety mechanism and its relationship to the runtime safety agent should be explicit.

---

## Summary of Actions

| # | Type | Section | Action |
|---|---|---|---|
| 1 | Request | 4.1 | Type-constrain `expected_answer` per check type |
| 2 | Request | 4.1 | State `options` required when `type=mcq` |
| 3 | Note | 4.1 | State that mode minimums are floors; extra body sections permitted |
| 4 | Request | 5.1 | Define `learner_band` or reference derivation |
| 5 | Request | 5.2 | Define `blocked` status semantics for generation response |
| 6 | Concern | 6 | "No prerequisite contradiction" is not deterministically validatable |
| 7 | Concern | 6 | Readability validation method undefined |
| 8 | Concern | 6 | Safety gate mechanism (online vs offline) unspecified |
| 9 | Request | 7 | Define "low-load check" concretely |
| 10 | Request | 7 | Clarify reflect mode prompt mapping to body fields |
| 11 | Concern | 8 | Add curriculum lineage interaction rules for content versioning |
| 12 | Request | 9 | Define content delivery mechanism to pedagogy agent |
| 13 | Note | 13 | Clarify prompt template storage and access model |
| 14 | Gap | New | Extend pedagogy I/O contract with content resolution field |
| 15 | Gap | New | Define curriculum lineage content carry-forward rules |
| 16 | Gap | New | Identify and distinguish generation-time safety mechanism |

---

## Maintainer Response (2026-02-20)

Disposition legend:
- `Accepted`: apply in next patch.
- `Accepted (cross-spec)`: accepted, requires updates in another locked spec via delta doc.
- `Accepted (scoped)`: accepted with constrained v1 scope.
- `Deferred`: intentionally postponed.
- `Rejected`: not adopted.

| # | Reviewer item | Disposition | Maintainer response | Planned action |
|---|---|---|---|---|
| 1 | Type-constrain `expected_answer` per check type | Accepted | Agreed. Validation and rubric alignment depend on this. | Add discriminated answer schema by `checks.type`. |
| 2 | Require `options` for `mcq` | Accepted | Agreed. | Add rule: `type=mcq` requires `options` length >= 2. |
| 3 | Mode minimums are floors | Accepted | Agreed, this was intended. | Add explicit statement in Section 4/7. |
| 4 | Define `learner_band` | Accepted (scoped) | Agreed. Keep v1 simple and derived from learner view. | Define as optional coarse proficiency bucket derived from mastery/disposition (`early`, `developing`, `secure`), with derivation guidance. |
| 5 | Define `blocked` status semantics in generation response | Accepted | Agreed. | Define `blocked` as policy/safety/process block (not model crash), with required diagnostic subtype. |
| 6 | `no prerequisite contradiction` not deterministic as written | Accepted | Agreed. | Split gate into deterministic structural checks + nondeterministic semantic quality review gate. |
| 7 | Readability validation method undefined | Accepted | Agreed. | Define generation-time readability heuristics (word/sentence caps, lexicon constraints) separate from runtime response editor constraints. |
| 8 | Safety gate mechanism unspecified | Accepted | Agreed. | Define explicit generation-time/offline safety checker and relation to runtime `safety_policy` (shared policy version, separate execution context). |
| 9 | Define “low-load check” | Accepted | Agreed. | Add concrete threshold rules (allowed check types + estimated effort limits). |
| 10 | Clarify reflect-mode prompt mapping | Accepted | Agreed. | Add explicit mapping to body fields (for example `checks` with `type=short_answer` + reflection intent tag). |
| 11 | Add curriculum lineage interaction rules | Accepted | Agreed; this is core scalability. | Add carry-forward rules by lineage mapping type (`unchanged`, `rename`, `split`, `merge`, `retired`). |
| 12 | Define content delivery mechanism to pedagogy | Accepted (cross-spec) | Agreed. This is highest-priority integration gap. | Define orchestrator-resolved content injection path and mark required `agent_io_contracts_v1` delta for pedagogy request payload extension. |
| 13 | Clarify prompt template storage/access model | Accepted (scoped) | Agreed. | Add policy: templates stored in access-controlled prompt registry; provenance stores version reference only. |
| 14 | Extend pedagogy I/O contract with content resolution field | Accepted (cross-spec) | Agreed. | Create `agent_io_contracts_v1.1.0_delta.md` (or equivalent) adding `content_context` to pedagogy request. |
| 15 | Define lineage content carry-forward rules | Accepted | Agreed. | Resolve in this spec Section 8 with deterministic carry-forward matrix and invalidation rules. |
| 16 | Distinguish generation-time safety mechanism | Accepted | Agreed. | Add dedicated subsection for generation-time safety pipeline and escalation behavior. |

### Consolidated decisions

Accepted now: 13  
Accepted (cross-spec): 2 (`#12`, `#14`)  
Accepted (scoped): 2 (`#4`, `#13`)  
Deferred: 0  
Rejected: 0

### Patch plan

1. Tighten `ContentUnit` and check-answer typing (`#1-3`, `#9-10`).
2. Clarify generation response semantics and deterministic vs nondeterministic gates (`#5-8`).
3. Add lineage-aware content carry-forward and invalidation rules (`#11`, `#15`).
4. Add content-to-pedagogy delivery contract and note cross-spec delta dependency (`#12`, `#14`).
5. Add prompt-template registry/security clarification (`#13`).

### Execution Status

Applied on 2026-02-20:
- `learning_content_generation_v1.md` updated to v`1.0.1` with all accepted transcript changes implemented.
- created cross-spec delta: `agent_io_contracts_v1.1.0_delta.md` for pedagogy `content_context` injection.
- deterministic and non-deterministic gates are now separated explicitly.
- lineage carry-forward rules added for `unchanged`, `rename`, `split`, `merge`, and `retired`.

---

## Governance Compliance Check (2026-02-20)

Checked against: `agent_latitude_governance_v0.md` Section 6 requirements.

### Passes

- Deterministic boundary is explicit (`learning_content_generation_v1.md` Sections 3 and 6).
- Fallback behavior is explicit (`learning_content_generation_v1.md` Section 9).
- Cross-spec dependency on agent I/O is explicit (`learning_content_generation_v1.md` Section 12).

### Gaps (must be added for strict governance conformance)

1. Missing explicit **Surface narrowing check** (`yes/no`) and result.
2. Missing explicit **Latitude impact** statement against governance metrics.
3. Missing explicit **Admission gate tags** for new deterministic rules, with rationale.

### Required remediation (next patch before lock)

Add a dedicated “Governance Compliance” section in `learning_content_generation_v1.md` containing:
- Surface narrowing check (`No`) with short justification.
- Latitude impact assessment (expected impact on `agent_override_rate`, `bridge_agent_selection_rate`, `pedagogy_variation_rate`, `fallback_dominance_streak`).
- Admission gate tags for deterministic additions (primarily `replay_integrity`, plus any `safety` rules where applicable).

---

## Reviewer Sign-Off (2026-02-20)

Decision: Lock and move on. No second review cycle needed.

All 16 items accepted (2 cross-spec, 2 scoped, 0 deferred, 0 rejected). Responses are precise throughout.

Notable responses:
- Items `#12`/`#14` (pedagogy content delivery) — correctly routed as a cross-spec delta to `agent_io_contracts` rather than silently modifying a locked spec. Orchestrator-resolved injection is the right delivery pattern.
- Item `#6` (prerequisite contradiction) — splitting into deterministic structural checks + non-deterministic quality review preserves the suite's core deterministic/agent-judgment distinction.
- Items `#11`/`#15` (lineage carry-forward) — deterministic matrix by lineage mapping type mirrors the scoring model's lineage-era target resolution pattern and addresses the operational scalability concern directly.

Patch plan is clean. The 5 batches have no ordering dependencies except batch 4 (cross-spec delta) which can proceed in parallel with a tracked dependency on the `agent_io_contracts` delta.

---

## Governance Compliance Audit Review (2026-02-20)

The audit (above) is correct in substance — it caught the right gaps. Three framing adjustments:

### 1. One listed "pass" is not a Section 6 requirement

"Cross-spec dependency on agent I/O is explicit" is good practice but not one of the four governance Section 6 requirements. The passes should be:
- Deterministic boundary (Section 6 requirement 2) — pass
- Fallback behavior (Section 6 requirement 3) — pass

### 2. Gap 1 conflates two governance mechanisms

The audit frames gap 1 as "surface narrowing check" — this is a Section 3 concern (protected decision surfaces), not a Section 6 concern (spec checklist). The actual Section 6 requirement 1 is "Agent decision surface: what judgment remains non-deterministic." For the content spec, the statement should be: content generation is non-deterministic (LLM-based); content selection/serving is deterministic by `content_unit_id`; pedagogy retains full open-surface judgment over how to compile content into a MessageDraft. The Section 3 narrowing confirmation ("No") is a separate check and should be labeled as such.

### 3. Latitude impact statement can be more specific

The remediation proposes assessing impact against all four metrics. In practice, the content generation spec has minimal direct impact — content is upstream of agent decisions, not a replacement for them. The impact statement should say: no expected negative impact on latitude metrics; structured content input may modestly increase `pedagogy_variation_rate` by providing richer material for strategy variation; no impact on `agent_override_rate`, `bridge_agent_selection_rate`, or `fallback_dominance_streak`.

### Verdict

The audit caught the right gaps and the remediation (add a governance compliance section) is the correct fix. These framing adjustments improve precision but are not blockers. Proceed with remediation as proposed.
