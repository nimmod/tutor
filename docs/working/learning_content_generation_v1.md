# Learning Content Generation Specification

Version: 1.0.1
Status: Locked for implementation
Last updated: 2026-02-19
Locked at: 2026-02-19
Depends on:
- canonical_schema_v0.1.1.md
- multi_agent_runtime_v0.2.md
- multi_agent_runtime_v0.2.1_delta.md
- scoring_model_v1.md
- agent_io_contracts_v1.md
- agent_io_contracts_v1.1.0_delta.md
- bridge_planning_policy_v1.md

## 1. Purpose

Define how learning content is generated, validated, versioned, and served.

This spec covers:
- content data model
- generation I/O contracts
- deterministic validation gates
- non-deterministic quality review gates
- publish and serving lifecycle
- runtime integration and traceability

## 2. Scope and Non-Goals

In scope:
- node/mode-scoped content units
- pre-generated and on-demand generation paths
- operational and quality constraints for generated content

Out of scope:
- UI layout and interaction design
- scoring/projection formula changes
- curriculum graph authoring semantics

## 3. Principles

1. Graph-constrained content
- content must be anchored to legal `(curriculum_id, curriculum_version, node_id, mode)`.

2. Immutable published artifacts
- published content units are immutable.
- edits produce new content versions.

3. Deterministic serving, non-deterministic generation
- generation may be non-deterministic.
- serving and replay are deterministic by content identifier recorded in trace.

4. Separation of concerns
- generation creates content candidates.
- validation and publish gates decide what can be served.

## 4. Content Data Model

### 4.1 ContentUnit

```yaml
ContentUnit:
  content_unit_id: string
  curriculum_id: string
  curriculum_version: int
  node_id: string
  mode: learn | practice | check | reflect | bridge
  locale: string                 # default: en-US
  readability_profile: string    # default: default_13
  content_version: int           # monotonic per (curriculum_version, node_id, mode, locale, readability_profile)
  status: draft | validated | approved | published | retired
  body:
    explanation_blocks:
      - id: string
        text: string
    worked_examples:
      - id: string
        prompt: string
        solution: string
        steps: [string, ...]
    checks:
      - check_id: string
        type: mcq | short_answer | numeric | proof_skeleton
        intent: assess | reflect | bridge_support   # default: assess
        prompt: string
        estimated_seconds: int
        options: optional [string, ...]
        expected_answer:
          mcq:
            correct_option_index: int
          short_answer:
            accepted_patterns: [string, ...]
            case_sensitive: boolean
          numeric:
            target: optional number
            min: optional number
            max: optional number
            tolerance: optional number
          proof_skeleton:
            required_steps: [string, ...]
            optional_steps: [string, ...]
        rubric:
          criteria:
            - label: string
              max_points: int
              guidance: string
    hints:
      - hint_id: string
        text: string
        level: 1 | 2 | 3
    misconceptions:
      - id: string
        pattern: string
        correction: string
    bridge_step_note: optional string
  metadata:
    estimated_minutes: int
    difficulty: float            # 0..1
    tags: [string, ...]
    source_type: generated | human | hybrid
  provenance:
    generated_by:
      provider: string
      model: string
      temperature: float
    prompt_template_version: string
    generation_policy_version: string
    generated_at: timestamp
    generated_from:
      retrieval_refs: [string, ...]
      prior_content_unit_id: optional string
      carry_forward_from: optional string
  integrity:
    canonical_hash: string
    schema_version: string
```

Deterministic structural rules for checks:
- when `type=mcq`, `options` is required and length must be >= 2.
- `expected_answer` must match the check `type` discriminator.

Mode-floor rule:
- mode minimum requirements in Section 7 are floors, not ceilings.
- additional body sections are permitted for contextual enrichment.

### 4.2 ContentBundle (optional serving optimization)

```yaml
ContentBundle:
  bundle_id: string
  curriculum_id: string
  curriculum_version: int
  node_id: string
  locale: string
  readability_profile: string
  by_mode:
    learn: optional content_unit_id
    practice: optional content_unit_id
    check: optional content_unit_id
    reflect: optional content_unit_id
    bridge: optional content_unit_id
  created_at: timestamp
```

## 5. Generation Contracts

### 5.1 GenerateContentRequest

```yaml
GenerateContentRequest:
  request_id: string
  curriculum_id: string
  curriculum_version: int
  node_id: string
  mode: learn | practice | check | reflect | bridge
  locale: string
  readability_profile: string
  constraints:
    max_explanation_blocks: int
    max_examples: int
    max_checks: int
    allow_bridge_note: boolean
  context:
    node_kind: knowledge | skill | exercise | milestone
    prerequisite_summary: optional string
    learner_band: optional early | developing | secure
  policy_versions:
    generation_policy_version: string
    safety_policy_version: string
```

`learner_band` derivation guidance (if supplied):
- `early`: target-node mastery < 0.35
- `developing`: target-node mastery >= 0.35 and < 0.75
- `secure`: target-node mastery >= 0.75

### 5.2 GenerateContentResponse

```yaml
GenerateContentResponse:
  request_id: string
  status: ok | blocked | failed
  draft_content_unit: optional ContentUnit
  diagnostics:
    code: optional string
    message: optional string
    block_reason: optional safety_block | policy_block | input_not_eligible | capacity_throttle
    validator_precheck:
      passed: boolean
      errors: [string, ...]
      warnings: [string, ...]
```

Contract rules:
- `status=ok` requires `draft_content_unit.status=draft`.
- `status=blocked` means generation was intentionally prevented by policy/safety/process gating; this is not an execution crash.
- `status=failed` means generation failed technically (for example provider/runtime failure).
- `content_unit_id` is assigned at persist time if not pre-assigned.
- generation does not publish directly.

## 6. Validation Gates

Validation runs after generation and before publish.

### 6.1 Deterministic gates

Structural:
- required fields present and typed
- mode-specific body sections meet minimums
- all IDs unique within unit
- `difficulty` in `[0,1]`
- check discriminator rules satisfied (`type` vs `expected_answer` and `options` requirements)

Semantic:
- `(curriculum_version, node_id, mode)` is legal
- `node_id` exists in `CurriculumSpec`
- no illegal prerequisite references (if node IDs are referenced in text metadata, they must belong to the prerequisite ancestor subgraph for target node)
- checks/rubrics align with declared expected answers

Readability heuristics (generation-time, deterministic):
- max words per explanation block <= 140
- max words per sentence <= 28
- max checks per unit must satisfy request constraint caps

### 6.2 Non-deterministic quality review gates

These gates are quality checks and not deterministic validators:
- prerequisite contradiction semantics (for example implicit advice to skip required prerequisites)
- pedagogical coherence and misconception quality
- nuanced readability quality beyond deterministic heuristics

### 6.3 Generation-time safety gate

Generation-time safety uses an offline safety pipeline, distinct from runtime turn safety execution:
1. deterministic lexical/pattern safety scanner
2. policy-model safety reviewer (offline service)
3. optional human escalation for blocked/high-risk cases

Requirements:
- safety pipeline records `safety_policy_version` used
- policy version family is shared with runtime safety policy, execution context is separate

Diagnostics:
- `errors` block publish
- `warnings` permit publish with explicit approval

## 7. Mode Minimum Requirements

- `learn`
  - at least 1 explanation block
  - at least 1 misconception or hint

- `practice`
  - at least 1 check
  - at least 1 hint

- `check`
  - at least 1 check with rubric and expected answer

- `reflect`
  - at least 1 `checks` item with `intent=reflect` and `type=short_answer`

- `bridge`
  - at least 1 bridge step note
  - at least 1 low-load check item

Low-load check definition:
- `type` in `mcq | short_answer | numeric`
- `estimated_seconds <= 180`

## 8. Publish, Lifecycle, and Lineage Carry-Forward

State transitions:
- `draft -> validated -> approved -> published -> retired`
- `draft -> retired` allowed
- `validated -> retired` allowed
- `published` is immutable

Publish rules:
- exactly one active published content unit per `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)` unless explicit A/B policy is enabled
- publishing a new unit retires prior active unit in same key scope

Lineage carry-forward rules for curriculum version transitions:
- `unchanged`: eligible for deterministic carry-forward by cloning prior published unit to new `curriculum_version` key with incremented `content_version` and `carry_forward_from` provenance
- `rename`: same as `unchanged`, remapped to new `node_id`
- `split`: no automatic carry-forward to child nodes; new content generation required per target node
- `merge`: no direct auto-publish; may auto-create `draft` seeds from source nodes for review
- `retired`: content must be retired and excluded from serving

## 9. Serving Policy and Pedagogy Delivery

Serving selection order:
1. exact key match with published unit
2. fallback to default readability profile in same locale
3. fallback to default locale (`en-US`) with same readability profile
4. on-demand generation path (if enabled)
5. return content_unavailable error

Delivery mechanism:
- orchestrator resolves `ContentUnit` before pedagogy invocation
- orchestrator injects resolved content context into pedagogy request payload
- this requires the `agent_io_contracts_v1.1.0_delta.md` extension (Section 12 cross-spec dependency)

Runtime tie-in:
- `pedagogy` consumes structured `content_context.content_body` and compiles `MessageDraft`
- `response_editor` still enforces final cognitive-load constraints

## 10. Replay and Trace Contract

Replay rule:
- replay does not regenerate content.
- replay resolves `content_unit_id` from trace and verifies it was valid for recorded turn basis.

Required trace fields per served turn:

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
  generation_policy_version: optional string
  canonical_hash: string
```

## 11. Corrections and Retractions

If published content is found defective:
- publish replacement as new `content_version`
- retire defective unit
- append operational incident/audit record

No in-place mutation of published content.

## 12. Cross-Spec Dependency Deltas

Required delta for this spec:
- `agent_io_contracts_v1.1.0_delta.md`
  - add `content_context` to pedagogy request payload
  - include fields:
    - `content_unit_id`
    - `content_version`
    - `content_body`
    - `content_source`

## 13. Operational Metrics

- content publish lead time (draft to published)
- generation pass rate (precheck and full validation)
- on-demand generation fallback rate
- content_unavailable error rate
- replay content-resolution mismatch rate
- per-mode content freshness age

## 14. Security and Privacy

- no learner PII in persisted content units
- prompt templates are stored in an access-controlled prompt registry; content provenance stores only template version references
- provenance stores model/prompt metadata, not raw secret prompts containing credentials
- access controls for approve/publish actions

## 15. Open Decisions

1. A/B serving policy for published content variants
2. Human review requirements by mode (`check`/`bridge` likely stricter)
3. Multi-locale fallback policy for non-English curricula

## 16. Implementation Checklist

- [ ] ContentUnit schema and persistence model
- [ ] GenerateContent request/response API
- [ ] Deterministic validation pipeline
- [ ] Non-deterministic quality review workflow
- [ ] Generation-time safety pipeline and policy-version wiring
- [ ] Publish workflow and status transitions
- [ ] Lineage carry-forward worker for `unchanged`/`rename`
- [ ] Serving selector with fallback order
- [ ] Orchestrator content injection into pedagogy payload (agent I/O delta)
- [ ] Trace integration for content resolution metadata
- [ ] Replay validator for content resolution
- [ ] Metrics dashboards and alert thresholds
