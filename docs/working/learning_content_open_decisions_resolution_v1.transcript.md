# Resolution Transcript: Learning Content Open Decisions (#1, #2, #3)

Date: 2026-02-19  
Scope: `learning_content_generation_v1.md` Section 15 open decisions

## Goal

Close all remaining content-policy open decisions with implementable defaults that preserve replay integrity, safety, and learner experience.

---

## Decision 1 — A/B Serving Policy for Published Content Variants

### Decision

Adopt **opt-in, deterministic, mode-scoped experimentation**:

1. Default policy: A/B disabled.
2. A/B may be enabled only by explicit experiment config per key:
   - `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)`
3. v1 mode scope:
   - allowed: `learn`, `practice`, `reflect`
   - disallowed: `check`, `bridge`
4. Assignment:
   - deterministic sticky assignment using stable hash of `(learner_id, experiment_id)`
5. Guardrails:
   - both variants must be `published`
   - both variants must pass deterministic validation + safety gates
   - kill switch required
6. Fallback:
   - if assigned variant unavailable at serve-time, serve control and emit trace fallback marker
7. Trace:
   - add optional `experiment_id`, `variant_id`, `assignment_method`, `variant_fallback` to `content_resolution`

### Why this is the right decision

- Keeps experimentation possible without compromising reproducibility.
- Excluding `check`/`bridge` in v1 protects assessment integrity and remediation-path stability.
- Sticky deterministic assignment preserves learner continuity and enables clean experiment analysis.

### Draft normative text (for delta)

A/B serving is disabled by default. When enabled, assignment must be deterministic and sticky per learner/experiment. In v1, A/B serving is permitted only for `learn`, `practice`, and `reflect` modes. `check` and `bridge` modes must serve a single published control. Variant fallback to control is allowed on variant unavailability and must be trace-annotated.

---

## Decision 2 — Human Review Requirements by Mode

### Decision

Adopt **tiered review policy**:

1. Mandatory human approval (100%) before publish:
   - `check`
   - `bridge`
2. Conditional review for `learn`, `practice`, `reflect`:
   - first publish for a new `(node_id, mode, locale, readability_profile)` key requires human approval
   - any safety warning requires human approval
   - otherwise, auto-approve is allowed when deterministic + safety gates pass
3. Ongoing quality sampling:
   - minimum 10% random human audit sample for auto-approved `learn/practice/reflect` publishes
4. Audit trail:
   - publish record must include `review_policy_applied`, `reviewer_id` (if human), and `approval_reason`

### Why this is the right decision

- `check`/`bridge` content has highest downstream impact on scoring and learner routing; full review is justified.
- Lower-risk modes can scale with controlled automation while still preserving human oversight.
- Sampling prevents silent quality drift in auto-approval paths.

### Draft normative text (for delta)

`check` and `bridge` content units require human approval prior to publish. `learn`, `practice`, and `reflect` may auto-approve only when deterministic and safety gates pass and no mandatory-review trigger applies. Mandatory-review triggers include first publish for key scope and any safety-warning outcome. Implementations must retain review provenance for all publishes.

---

## Decision 3 — Multi-Locale Fallback Policy for Non-English Curricula

### Decision

Adopt **language-preserving fallback before cross-language fallback**:

Serving order for requested locale `L`:

1. exact key match in `L`
2. default readability profile in `L`
3. same-language fallback locale (configured map, e.g., `es-MX -> es-ES`)
4. on-demand generation in requested locale `L` (if enabled)
5. cross-language fallback (`en-US`) only if explicitly enabled by policy flag:
   - `allow_cross_language_fallback=true`
6. else return `content_unavailable`

Cross-language fallback requirements:
- must be trace-annotated as cross-language fallback
- must surface explicit learner-facing notice that content locale differs from requested locale

### Why this is the right decision

- Preserves comprehension and learner trust for non-English audiences.
- Retains availability escape hatch without silently degrading language quality.
- Keeps behavior deterministic via configured locale-map + policy flag.

### Draft normative text (for delta)

For non-English requested locales, serving must attempt same-locale and same-language fallback before any cross-language fallback. Cross-language fallback to `en-US` is policy-controlled and disabled unless explicitly enabled. Any cross-language fallback must be trace-annotated and learner-visible.

---

## Cross-Spec Implications

1. `learning_content_generation_v1` delta needed (proposed: `learning_content_generation_v1.0.3_delta.md`)
2. `agent_io_contracts` delta may be needed if new trace payload fields are injected upstream
3. replay/trace schema extension for content experiment metadata

---

## Implementation Sequence

1. Draft `learning_content_generation_v1.0.3_delta.md` with these three resolved policies.
2. Update Section 15 open decisions status in delta (resolved in composed state).
3. Add/extend trace fields for experiment/fallback locale metadata.
4. Lock delta and update rollup/audit references.

---

## Reviewer Sign-Off (2026-02-20)

Reviewer: Claude (automated spec review)

Decision: Approve all three. No review cycle needed.

All three decisions are well-reasoned, internally consistent, and aligned with the spec suite's principles. The normative text blocks are implementable. No requests.

Notable observations (not blockers):

- **Decision 1 + Decision 2 reinforce each other**: A/B is disallowed for `check`/`bridge` in v1, and those modes also require 100% human review. If A/B is ever extended to those modes, the human review requirement provides a natural safety net. The transcript doesn't cross-reference them, but the consistency is there.
- **Decision 1 trace fields and canonical retention**: The A/B experiment fields (`experiment_id`, `variant_id`, etc.) added to `content_resolution` will inherit non-prunable status under the extensible cross-spec rule just established in `canonical_schema_v0.1.2_delta.md`. This is correct — replay of an A/B-assigned turn requires knowing the assignment.
- **Decision 3 refines Section 9 fallback chain**: The new locale-aware chain inserts same-language fallback and makes cross-language fallback conditional. For `en-US` requests the chain collapses to the existing behavior (exact → default readability → on-demand → unavailable). The delta should state that this replaces the Section 9 serving order for the composed spec.
- **Cross-spec implications**: The "may be needed" hedge on an `agent_io_contracts` delta is probably a no — the experiment/locale trace fields are recorded at orchestrator commit time, not passed through agent request/response envelopes. Worth confirming during delta drafting, but likely trace-only.

---

## Execution Record (Codex) — 2026-02-20

Execution completed for signed-off plan.

Created artifacts:
- `learning_content_generation_v1.0.3_delta.md`
- `learning_content_generation_v1.0.3_delta.lock`

Implemented in delta:
- Decision 1 resolved:
  - opt-in deterministic A/B policy
  - sticky assignment by `(learner_id, experiment_id)`
  - v1 mode scope (`learn`, `practice`, `reflect` only)
  - variant fallback-to-control rule with trace annotation
- Decision 2 resolved:
  - mandatory human review for `check` and `bridge`
  - conditional review policy for `learn/practice/reflect`
  - 10% audit sampling for auto-approved publishes
  - publish provenance requirements
- Decision 3 resolved:
  - locale-aware fallback chain replaces Section 9 serving order in composed state
  - cross-language fallback to `en-US` policy-gated and learner-visible
- Trace extension added:
  - `experiment_id`, `variant_id`, `assignment_method`, `variant_fallback`, `cross_language_fallback`

Cross-spec confirmation:
- no new `agent_io_contracts` delta required for this change set (trace metadata is orchestrator-side).

---

## Post-Execution Review (Codex) — 2026-02-20

Review result: approved.

Checks performed:
- delta/lock pair exists and hash matches (`learning_content_generation_v1.0.3_delta.md`, `.lock`)
- all three signed-off decisions are represented in normative delta text
- Section 9 fallback-order replacement is explicit in composed-state wording
- trace extension fields for experiment/locale fallback are present

No blocking issues found.

Follow-up note:
- content open-decision closure is now reflected in `spec_suite_handoff_v1.md`.
