# Bridge Planning Policy Delta

Delta Version: 1.0.2  
Base: `bridge_planning_policy_v1.md`  
Date: 2026-02-19  
Status: Locked for implementation

## 1. Scope

Governance compliance augmentation for bridge planning policy.

No planning algorithm, objective weights, or error semantics are changed by this delta.

## 2. Normative Additions

### 2.1 Governance Compliance

Surface narrowing check:
- `No` (agent selection within actionable set `A` remains intact).

Agent decision surface:
- `bridge_planner` agent may choose any legal candidate in actionable set `A`.
- deterministic objective is fallback/baseline comparator only.

Deterministic boundary:
- actionable-set generation, hard constraints, objective scoring, tie-breaks, and path bounds remain deterministic.

Fallback behavior:
- if agent selection is absent/invalid/timeout, deterministic top-ranked fallback is selected.

Latitude impact:
- no expected suppression of `bridge_agent_selection_rate`.
- explicit trace fields (`selection_source`, ranked candidates) improve override-vs-fallback analysis quality.

### 2.2 Admission Gate Tag Classification

| Rule | Tag | Rationale | Source |
|---|---|---|---|
| `requires`-only legality for bridge planning | `legality` | Enforces graph-constrained prerequisite routing | `bridge_planning_policy_v1.md` |
| Actionable set `A` generation and membership validation | `legality` | Prevents illegal candidate selection | `bridge_planning_policy_v1.md` |
| Deterministic fallback objective + strict tie-breaks | `replay_integrity` | Ensures reproducible fallback path from identical inputs | `bridge_planning_policy_v1.md` |
| Path bounds (`MAX_BRIDGE_PATH_LEN`, unique node constraints) | `legality` | Enforces legal bounded route semantics | `bridge_planning_policy_v1.md` |
| Planning errors (`no_legal_move`, `bridge_too_long`, invalid goal classes) | `legality` | Deterministic legal-state failure reporting | `bridge_planning_policy_v1.md` |
| Execution signal detection (`stagnation`) and trace requirements | `replay_integrity` | Deterministic replay/diagnostic consistency for execution context | `bridge_planning_policy_v1.md` |

No additional deterministic bridge-planning rule is introduced by this delta beyond governance classification metadata.

## 3. Compatibility

Additive and backward compatible with `1.0.1`.
