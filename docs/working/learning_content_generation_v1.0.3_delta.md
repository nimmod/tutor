# Learning Content Generation Delta

Delta Version: 1.0.3  
Base: `learning_content_generation_v1.md` + `learning_content_generation_v1.0.2_delta.md`  
Date: 2026-02-19  
Status: Locked for implementation

## 1. Scope

This delta resolves all remaining open decisions from Section 15 of `learning_content_generation_v1.md`:
1. A/B serving policy for published content variants
2. Human review requirements by mode
3. Multi-locale fallback policy for non-English curricula

## 2. Normative Additions

### 2.1 A/B serving policy (resolved)

Default:
- A/B serving is disabled.

When enabled:
- experiment config must be explicit per key:
  - `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)`
- v1 mode eligibility:
  - allowed: `learn`, `practice`, `reflect`
  - disallowed: `check`, `bridge`
- assignment must be deterministic and sticky per `(learner_id, experiment_id)` using a stable hash function.

Guardrails:
- both variants must be `published`.
- both variants must pass deterministic validation and generation-time safety gates.
- kill switch is required for each active experiment.

Variant fallback:
- if assigned variant is unavailable, serve control.
- this fallback must be trace-annotated.

### 2.2 Human review policy by mode (resolved)

Mandatory human approval before publish:
- `check`
- `bridge`

Conditional human approval for `learn`, `practice`, `reflect`:
- first publish for new `(node_id, mode, locale, readability_profile)` key requires human approval.
- any safety-warning outcome requires human approval.
- otherwise, auto-approval is permitted after deterministic validation + safety pass.

Ongoing quality audit:
- minimum 10% random human audit sample for auto-approved `learn/practice/reflect` publishes.

Publish provenance requirement:
- publish record must include:
  - `review_policy_applied`
  - `reviewer_id` (if human-reviewed)
  - `approval_reason`

### 2.3 Multi-locale fallback policy (resolved)

This section replaces the serving order in Section 9 with locale-aware fallback precedence.

For requested locale `L`:
1. exact key match in `L`
2. default readability profile in `L`
3. same-language fallback locale via configured locale-map
4. on-demand generation in `L` (if enabled)
5. cross-language fallback (`en-US`) only if explicitly enabled:
  - `allow_cross_language_fallback=true`
6. else return `content_unavailable`

Cross-language fallback requirements:
- must be trace-annotated as cross-language fallback.
- learner-facing output must include explicit notice that served content locale differs from requested locale.

## 3. Trace Contract Extension

Extend `content_resolution` trace block with optional experiment/locale fallback metadata:

```yaml
content_resolution:
  # existing required fields unchanged
  experiment_id: optional string
  variant_id: optional string
  assignment_method: optional string
  variant_fallback: optional boolean
  cross_language_fallback: optional boolean
```

Rules:
- fields are optional and present only when applicable.
- when A/B assignment is active, `experiment_id`, `variant_id`, and `assignment_method` are required.
- when assigned variant fallback occurs, `variant_fallback=true` is required.
- when cross-language fallback occurs, `cross_language_fallback=true` is required.

## 4. Cross-Spec Implications

- No new `agent_io_contracts` delta is required for this change set.
- Experiment and locale-fallback metadata are orchestrator trace-resolution outputs, not agent request/response envelope fields.

## 5. Open Decision Status

In the composed content-generation state including this delta:
- Open Decision #1 is resolved by Section 2.1.
- Open Decision #2 is resolved by Section 2.2.
- Open Decision #3 is resolved by Section 2.3.

For lock-process compliance:
- resolution is expressed in delta form.
- base `learning_content_generation_v1.md` remains unchanged while locked.

## 6. Compatibility

Additive and backward compatible with `1.0.2`.
