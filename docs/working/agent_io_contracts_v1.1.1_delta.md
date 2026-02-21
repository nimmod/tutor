# Agent I/O Contracts Delta

Delta Version: 1.1.1  
Base: `agent_io_contracts_v1.md` + `agent_io_contracts_v1.1.0_delta.md`  
Date: 2026-02-19  
Status: Locked for implementation

## 1. Scope

Governance compliance augmentation for agent I/O contracts and the `content_context` extension.

No payload shape, status enum, or orchestrator fallback behavior is changed by this delta.

## 2. Normative Additions

### 2.1 Governance Compliance

Surface narrowing check:
- `No` (open decision surfaces remain `navigator`, `bridge_planner`, `pedagogy`; constrained surface remains `assessor`).

Agent decision surface:
- open: candidate/strategy selection within deterministic constraints.
- constrained: evidence interpretation and policy gate agents.

Deterministic boundary:
- envelope invariants (`as_of`, `view_basis` equality, contract typing), validation rules, and replay contract are deterministic.

Fallback behavior:
- orchestrator fallback matrix remains authoritative; no bypass of deterministic legality/safety constraints.

Latitude impact:
- expected neutral for selection-rate metrics.
- positive for observability: comparator/fallback trace fields remain explicit for governance metrics.

### 2.2 Admission Gate Tag Classification

| Rule | Tag | Rationale | Source |
|---|---|---|---|
| Envelope `as_of`/`view_basis` equality invariants | `replay_integrity` | Ensures deterministic replay basis consistency | `agent_io_contracts_v1.md` |
| Contract-typed payload validation and per-agent schema conformance | `replay_integrity` | Deterministic contract enforcement | `agent_io_contracts_v1.md` |
| `request_id` uniqueness per `(turn_id, agent)` invocation | `replay_integrity` | Deterministic deduplication and trace integrity | `agent_io_contracts_v1.md` |
| Orchestrator enforcement of event-intent bounds and allowed types | `legality` | Prevents illegal event-path behavior | `agent_io_contracts_v1.md` |
| `safety_policy` hard-gate semantics | `safety` | Enforces safety constraints before commit | `agent_io_contracts_v1.md` |
| `content_context` structural validity when present | `replay_integrity` | Deterministic content-resolution traceability and replay validation | `agent_io_contracts_v1.1.0_delta.md` |

No additional deterministic I/O rule is introduced by this delta beyond governance classification metadata.

## 3. Compatibility

Additive and backward compatible with `v1.0.1` and `v1.1.0`.
