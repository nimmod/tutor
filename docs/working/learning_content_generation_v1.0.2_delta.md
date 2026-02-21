# Learning Content Generation Delta

Delta Version: 1.0.2  
Base: `learning_content_generation_v1.md`  
Date: 2026-02-19  
Status: Locked for implementation

## 1. Scope

Governance compliance augmentation for content-generation policy.

No content data-model field, serving-order rule, or publish lifecycle behavior is changed by this delta.

## 2. Normative Additions

### 2.1 Governance Compliance

Surface narrowing check (Section 3 obligation):
- `No` (does not narrow runtime protected decision surfaces).

Agent decision surface:
- generation remains non-deterministic.
- serving/replay remain deterministic by recorded `content_unit_id` and trace basis.
- pedagogy remains an open decision surface for message construction from resolved content.

Deterministic boundary:
- structural + semantic content validation gates, serving key resolution, and replay content-resolution checks are deterministic.

Fallback behavior:
- serving fallback order is unchanged: exact key -> profile fallback -> locale fallback -> on-demand generation -> `content_unavailable`.

Latitude impact:
- expected no material change to `agent_override_rate`, `bridge_agent_selection_rate`, or `fallback_dominance_streak`.
- possible modest positive effect on `pedagogy_variation_rate` from richer structured content context.

### 2.2 Admission Gate Tag Classification

| Rule | Tag | Rationale | Source |
|---|---|---|---|
| Structural content validation (required fields, discriminator checks, ranges) | `legality` | Enforces legal content-unit shape and mode validity | `learning_content_generation_v1.md` |
| Semantic curriculum-key legality (`curriculum_version`, `node_id`, `mode`) | `legality` | Prevents serving/generation against illegal graph targets | `learning_content_generation_v1.md` |
| Serving resolution order and replay-by-`content_unit_id` rule | `replay_integrity` | Guarantees deterministic serving/replay behavior from recorded trace context | `learning_content_generation_v1.md` |
| Generation-time safety pipeline and block semantics | `safety` | Enforces content safety before publish/serve | `learning_content_generation_v1.md` |
| Deterministic readability heuristics (word/sentence caps) | `replay_integrity` (provisional) | Deterministic validator behavior must be reproducible; governance follow-up may introduce dedicated quality tag class | `learning_content_generation_v1.md` |

No additional deterministic content rule is introduced by this delta beyond governance classification metadata.

## 3. Compatibility

Additive and backward compatible with `1.0.1`.
