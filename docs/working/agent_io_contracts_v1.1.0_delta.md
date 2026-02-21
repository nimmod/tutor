# Agent I/O Contracts Delta

Delta Version: 1.1.0
Base: agent_io_contracts_v1.md (v1.0.1)
Date: 2026-02-20
Status: Draft for implementation

## 1. Scope

Add content-delivery fields needed by `learning_content_generation_v1.md` so orchestrator can inject resolved content into pedagogy requests.

This delta is additive and backward compatible.

## 2. Normative Additions

### 2.1 Pedagogy request payload extension

Add `content_context` to `pedagogy` request payload:

```yaml
payload:
  # existing fields unchanged
  content_context: optional
    content_unit_id: string
    content_version: int
    content_body: object
    content_source: published | generated_on_demand | fallback_locale | fallback_profile
```

Rules:
- when content serving succeeds before pedagogy invocation, `content_context` is required.
- when no content is resolved (for example content_unavailable path), `content_context` may be omitted.
- `content_body` must be a structurally valid `ContentUnit.body` payload.

### 2.2 Trace patch recommendation

Pedagogy trace patch should include:
- `content_unit_id` (if provided)
- `content_source`

This complements canonical `DecisionTrace` extension fields defined in `learning_content_generation_v1.md`.

## 3. Compatibility

- Existing v1.0.1 consumers remain valid.
- Producers may emit `content_context` incrementally.
- Consumers should ignore unknown fields if not yet integrated.

## 4. Implementation Notes

- This delta does not change fallback semantics.
- Orchestrator remains authoritative for content resolution and payload injection.
