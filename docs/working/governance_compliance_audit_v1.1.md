# Governance Compliance Audit

Version: 1.1  
Date: 2026-02-19  
Audit baseline commit: `350a7f347ee15c95ac5c38abf1a8298deabdc968`

## 1. Scope

In scope (runtime/policy families governed by `agent_latitude_governance_v0.md`):
- `multi_agent_runtime_v0.2.md` (+ `multi_agent_runtime_v0.2.1_delta.md`, `multi_agent_runtime_v0.2.2_delta.md`)
- `bridge_planning_policy_v1.md` (+ `bridge_planning_policy_v1.0.2_delta.md`)
- `agent_io_contracts_v1.md` (+ `agent_io_contracts_v1.1.0_delta.md`, `agent_io_contracts_v1.1.1_delta.md`)
- `runtime_ops_slo_v1.md` (+ `runtime_ops_slo_v1.0.2_delta.md`)
- `learning_content_generation_v1.md` (+ `learning_content_generation_v1.0.2_delta.md`)

Out of scope (explicit):
- `canonical_schema_v0.1.1.md` (data-model contract; no runtime agent decision surface)
- `scoring_model_v1.md` (deterministic formula spec; no agent decision surface)

## 2. Checklist Provenance

Operational checklist used in this audit:
1. Surface narrowing check
2. Agent decision surface
3. Deterministic boundary
4. Fallback behavior
5. Latitude impact
6. Admission gate tags for deterministic rules

Provenance mapping:
- Checks 1-5 are Section 6-style governance compliance fields.
- Check 6 is a Section 4 admission-gate requirement.
- Surface narrowing confirmation is a Section 3 obligation included here for operational completeness.

## 3. Scoring Rules

Legend:
- `P` = explicit pass
- `~` = partially covered/implicit
- `M` = missing

Full pass threshold:
- every required check is `P`
- no `~` and no `M` remain for any in-scope target.

## 4. Results

Summary:
- In-scope targets scored: 7
- Full pass: 7
- Partial: 0
- Fail: 0

| Target | Compliance carrier | 1 | 2 | 3 | 4 | 5 | 6 | Overall |
|---|---|---|---|---|---|---|---|---|
| `multi_agent_runtime_v0.2` family | `multi_agent_runtime_v0.2.2_delta.md` | P | P | P | P | P | P | Pass |
| `bridge_planning_policy_v1` family | `bridge_planning_policy_v1.0.2_delta.md` | P | P | P | P | P | P | Pass |
| `agent_io_contracts_v1` family | `agent_io_contracts_v1.1.1_delta.md` | P | P | P | P | P | P | Pass |
| `runtime_ops_slo_v1` family | `runtime_ops_slo_v1.0.2_delta.md` | P | P | P | P | P | P | Pass |
| `learning_content_generation_v1` family | `learning_content_generation_v1.0.2_delta.md` | P | P | P | P | P | P | Pass |
| `multi_agent_runtime_v0.2.1_delta` target | `multi_agent_runtime_v0.2.2_delta.md` (retroactive classification) | P | P | P | P | P | P | Pass |
| `agent_io_contracts_v1.1.0_delta` target | `agent_io_contracts_v1.1.1_delta.md` (retroactive classification) | P | P | P | P | P | P | Pass |

## 5. Evidence References

- Runtime governance block + tags: `docs/working/multi_agent_runtime_v0.2.2_delta.md:16`, `docs/working/multi_agent_runtime_v0.2.2_delta.md:35`
- Bridge governance block + tags: `docs/working/bridge_planning_policy_v1.0.2_delta.md:16`, `docs/working/bridge_planning_policy_v1.0.2_delta.md:35`
- Agent I/O governance block + tags: `docs/working/agent_io_contracts_v1.1.1_delta.md:16`, `docs/working/agent_io_contracts_v1.1.1_delta.md:35`
- Ops governance block + tags: `docs/working/runtime_ops_slo_v1.0.2_delta.md:16`, `docs/working/runtime_ops_slo_v1.0.2_delta.md:34`
- Content governance block + tags: `docs/working/learning_content_generation_v1.0.2_delta.md:16`, `docs/working/learning_content_generation_v1.0.2_delta.md:36`

## 6. Baseline Hashes (Pinned)

- `multi_agent_runtime_v0.2.2_delta.md`: `a09df1fe3ea1c0646997485821837a7123d0c4caa11e6645e4fa01f7f387ddcd`
- `bridge_planning_policy_v1.0.2_delta.md`: `3fbd014115aa00b8d1fe452cbce0d487755e84be7e820c8d82a0d6ffa4727041`
- `agent_io_contracts_v1.1.1_delta.md`: `798d0a246b2ffcff52f03cecce99c18377b573a7b6b962b5bf5c572c69bed4a1`
- `runtime_ops_slo_v1.0.2_delta.md`: `29c502e5960c6cbe8450dc9109a7bbecc514a674eb30303e18f52b205ca1638e`
- `learning_content_generation_v1.0.2_delta.md`: `7da6c483bc9a8ecc0e1a155b459b2bda84edb347e53263dd8a4a4f1e98e03d02`
