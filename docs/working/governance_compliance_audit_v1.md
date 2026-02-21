# Governance Compliance Audit

Date: 2026-02-19  
Scope baseline: `/Users/dnimmo/bin/tutor/docs/working/agent_latitude_governance_v0.md` Section 6  
Required checks:
1. Surface narrowing check
2. Agent decision surface
3. Deterministic boundary
4. Fallback behavior
5. Latitude impact
6. Admission gate tag (per deterministic rule)

## Summary

- Audited specs and deltas: 7
- Full pass: 0
- Partial: 5
- Fail: 2

No audited document currently includes all six mandatory Section 6 governance fields explicitly.

## Compliance Matrix

Legend:
- `P` = explicit pass
- `~` = partially covered or implicit
- `M` = missing

| File | 1 | 2 | 3 | 4 | 5 | 6 | Overall |
|---|---|---|---|---|---|---|---|
| `multi_agent_runtime_v0.2.md` | M | ~ | P | P | M | M | Partial |
| `bridge_planning_policy_v1.md` | M | P | P | P | M | M | Partial |
| `agent_io_contracts_v1.md` | M | P | P | P | M | M | Partial |
| `runtime_ops_slo_v1.md` | M | M | ~ | P | ~ | M | Fail |
| `learning_content_generation_v1.md` | M | ~ | P | P | M | M | Partial |
| `multi_agent_runtime_v0.2.1_delta.md` | M | ~ | P | ~ | M | M | Partial |
| `agent_io_contracts_v1.1.0_delta.md` | M | M | ~ | ~ | M | M | Fail |

## Evidence Notes

### `multi_agent_runtime_v0.2.md`
- Deterministic boundary: `/Users/dnimmo/bin/tutor/docs/working/multi_agent_runtime_v0.2.md:21`
- Fallback behavior: `/Users/dnimmo/bin/tutor/docs/working/multi_agent_runtime_v0.2.md:122`, `/Users/dnimmo/bin/tutor/docs/working/multi_agent_runtime_v0.2.md:139`
- Missing explicit Section 6 governance fields: no dedicated governance block with checks 1/5/6.

### `bridge_planning_policy_v1.md`
- Agent decision surface: `/Users/dnimmo/bin/tutor/docs/working/bridge_planning_policy_v1.md:25`, `/Users/dnimmo/bin/tutor/docs/working/bridge_planning_policy_v1.md:132`
- Deterministic boundary + fallback: `/Users/dnimmo/bin/tutor/docs/working/bridge_planning_policy_v1.md:98`, `/Users/dnimmo/bin/tutor/docs/working/bridge_planning_policy_v1.md:143`
- Missing explicit surface narrowing check, latitude impact, and admission gate tags.

### `agent_io_contracts_v1.md`
- Agent decision surfaces: `/Users/dnimmo/bin/tutor/docs/working/agent_io_contracts_v1.md:190`, `/Users/dnimmo/bin/tutor/docs/working/agent_io_contracts_v1.md:238`
- Deterministic boundary + fallback matrix: `/Users/dnimmo/bin/tutor/docs/working/agent_io_contracts_v1.md:337`, `/Users/dnimmo/bin/tutor/docs/working/agent_io_contracts_v1.md:363`
- Missing explicit surface narrowing check, latitude impact, and admission gate tags.

### `runtime_ops_slo_v1.md`
- Fallback/degradation behavior present: `/Users/dnimmo/bin/tutor/docs/working/runtime_ops_slo_v1.md:176`
- Partial deterministic boundary: `/Users/dnimmo/bin/tutor/docs/working/runtime_ops_slo_v1.md:196`
- Partial latitude handling signal: `/Users/dnimmo/bin/tutor/docs/working/runtime_ops_slo_v1.md:203`
- Missing explicit governance checks 1/2/6.

### `learning_content_generation_v1.md`
- Deterministic boundary: `/Users/dnimmo/bin/tutor/docs/working/learning_content_generation_v1.md:225`
- Fallback behavior: `/Users/dnimmo/bin/tutor/docs/working/learning_content_generation_v1.md:312`
- Agent decision surface only implicit (`generation may be non-deterministic`): `/Users/dnimmo/bin/tutor/docs/working/learning_content_generation_v1.md:49`
- Missing explicit checks 1/5/6.

### `multi_agent_runtime_v0.2.1_delta.md`
- Deterministic replay boundary: `/Users/dnimmo/bin/tutor/docs/working/multi_agent_runtime_v0.2.1_delta.md:19`
- Partial fallback/error behavior: `/Users/dnimmo/bin/tutor/docs/working/multi_agent_runtime_v0.2.1_delta.md:58`
- Missing explicit governance checks 1/5/6.

### `agent_io_contracts_v1.1.0_delta.md`
- Additive payload change + note on fallback unchanged: `/Users/dnimmo/bin/tutor/docs/working/agent_io_contracts_v1.1.0_delta.md:16`, `/Users/dnimmo/bin/tutor/docs/working/agent_io_contracts_v1.1.0_delta.md:51`
- Missing explicit governance checks 1/2/5/6; deterministic boundary and fallback are only implicit.

## Remediation Backlog (Minimum to Comply with Section 6)

For each non-compliant file, add a dedicated `Governance Compliance` section with:
- `Surface narrowing check` (explicit yes/no and sign-off if yes)
- `Agent decision surface` (remaining judgment scope)
- `Deterministic boundary` (constraint scope + rationale)
- `Fallback behavior` (abstain/timeout/invalid path)
- `Latitude impact` (expected effect on governance metrics)
- `Admission gate tags` for each newly introduced deterministic rule (`safety`, `legality`, `replay_integrity`, or approved temporary patch class)

Priority order:
1. `multi_agent_runtime_v0.2.md`
2. `bridge_planning_policy_v1.md`
3. `agent_io_contracts_v1.md`
4. `learning_content_generation_v1.md`
5. `runtime_ops_slo_v1.md`
6. `multi_agent_runtime_v0.2.1_delta.md`
7. `agent_io_contracts_v1.1.0_delta.md`
