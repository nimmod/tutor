# Multi-Agent Runtime Delta

Delta Version: 0.2.2  
Base: `multi_agent_runtime_v0.2.md` + `multi_agent_runtime_v0.2.1_delta.md`  
Date: 2026-02-19  
Status: Locked for implementation

## 1. Scope

This delta adds an explicit governance compliance block and admission-gate tagging for deterministic runtime rules.

No runtime behavior changes are introduced by this delta.

## 2. Normative Additions

### 2.1 Governance Compliance

Surface narrowing check:
- `No` (no Section 3 protected decision surface is narrowed/removed).

Agent decision surface:
- non-deterministic judgment remains in `navigator`, `bridge_planner`, and `pedagogy`.
- `assessor` remains constrained evidence interpretation per governance baseline.

Deterministic boundary:
- graph legality validation, turn atomicity, replay deterministic-artifact reconstruction, `as_of` consistency, and trace-basis invariants remain deterministic.

Fallback behavior:
- orchestrator fallback matrix remains authoritative for agent timeout/abstain/invalid output and safety rewrite handling.

Latitude impact:
- expected neutral impact on `agent_override_rate` and `bridge_agent_selection_rate`.
- improved auditability from explicit rule-tagging and compliance declarations.

### 2.2 Admission Gate Tag Classification

Deterministic rules classified for governance audit:

| Rule | Tag | Rationale | Source |
|---|---|---|---|
| Graph legality mandatory | `legality` | Enforces legal node/action boundary from curriculum constraints | `multi_agent_runtime_v0.2.md` |
| Turn atomic commit (response+events+trace) | `replay_integrity` | Preserves event/trace consistency for deterministic replay/validation | `multi_agent_runtime_v0.2.md` |
| Replay deterministic-artifact reconstruction + legality revalidation | `replay_integrity` | Defines replay contract deterministically | `multi_agent_runtime_v0.2.md`, `multi_agent_runtime_v0.2.1_delta.md` |
| Turn-level `as_of` equality across projection/bridge/trace basis | `replay_integrity` | Prevents temporal-basis drift in deterministic artifacts | `multi_agent_runtime_v0.2.md`, `multi_agent_runtime_v0.2.1_delta.md` |
| Replay failure mode (`version_scope_mismatch`, strict/audit modes) | `replay_integrity` | Guarantees deterministic replay error semantics | `multi_agent_runtime_v0.2.md`, `multi_agent_runtime_v0.2.1_delta.md` |
| Safety rejection rewrite loop and hard fail after retries | `safety` | Enforces safety gate before commit | `multi_agent_runtime_v0.2.md` |
| Stagnation trace annotations in same turn trace | `replay_integrity` | Preserves deterministic execution-context traceability | `multi_agent_runtime_v0.2.1_delta.md` |

No additional deterministic runtime rule is introduced by this delta beyond governance classification metadata.

## 3. Compatibility

Additive and backward compatible with runtime `0.2.0/0.2.1`.
