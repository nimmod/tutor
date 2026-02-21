# Runtime Operations and SLO Specification

Version: 1.0.1
Status: Locked for implementation
Last updated: 2026-02-19
Locked at: 2026-02-19
Depends on:
- multi_agent_runtime_v0.2.md
- multi_agent_runtime_v0.2.1_delta.md
- agent_io_contracts_v1.md
- bridge_planning_policy_v1.md
- canonical_schema_v0.1.1.md
- agent_latitude_governance_v0.md

## 1. Purpose

Define operational SLOs for the tutor runtime.

This document converts contract-level timing fields (for example `time_budget_ms`) into:
- service-level objectives
- alert thresholds
- degradation behavior under load
- release and rollback gates

## 2. Scope and Non-Goals

In scope:
- latency, availability, throughput, and correctness SLIs/SLOs
- per-agent runtime budgets
- on-call alerting thresholds
- overload and partial-failure handling

Out of scope:
- agent payload schemas (see `agent_io_contracts_v1.md`)
- scoring or pedagogical policy changes
- business KPI targets

## 3. SLI Definitions

All SLIs are measured at production edge timestamps.

- `turn_latency_ms`
  - start: turn accepted by orchestrator
  - end: orchestrator returns `TutorTurnResponse` or `TutorTurnError`

- `agent_latency_ms(agent)`
  - start: `AgentRequestEnvelope.issued_at`
  - end: `AgentResponseEnvelope.completed_at`

- `turn_success_rate`
  - fraction of turns that return `TutorTurnResponse`
  - excludes transport failures before orchestrator acceptance

- `turn_availability`
  - fraction of accepted turns not ending in `internal_error` or `agent_timeout`
  - rationale: availability measures whether the system functioned correctly
  - legitimate, policy-correct refusals (`safety_blocked`, `no_legal_move`, `bridge_too_long`, `goal_unavailable`) are success-impacting outcomes but not availability failures

- `trace_completeness_rate`
  - fraction of committed turns with required `DecisionTrace` fields present

- `replay_validation_pass_rate`
  - fraction of sampled traces that pass deterministic-artifact replay revalidation

- `as_of_consistency_violation_rate`
  - fraction of accepted turns where any agent envelope `as_of` or `view_basis.as_of` disagrees with turn `as_of`
  - invariant expectation: `0.0%`

## 4. SLO Targets

Evaluation window unless noted:
- rolling 28 days for latency/availability
- rolling 7 days for operational alerts

### 4.1 Turn-level SLOs

- `turn_latency_ms`:
  - p50 <= 1200 ms
  - p95 <= 3500 ms
  - p99 <= 7000 ms

- `turn_availability` >= 99.5%
- `turn_success_rate` >= 99.0%
- `trace_completeness_rate` >= 99.9%

Bridge-tail note:
- bridge turns are expected to contribute disproportionately to tail latency.
- informational-only SLI (non-paging): `bridge_turn_latency_ms` p95 <= 5500 ms.

### 4.2 Agent-level latency SLOs

| Agent | p95 | p99 | Hard timeout cap |
|---|---:|---:|---:|
| `learner_modeler` | 200 ms | 500 ms | 1200 ms |
| `navigator` | 250 ms | 700 ms | 1500 ms |
| `bridge_planner` | 600 ms | 1500 ms | 2500 ms |
| `pedagogy` | 2200 ms | 4500 ms | 6000 ms |
| `assessor` | 450 ms | 1200 ms | 2000 ms |
| `safety_policy` | 350 ms | 900 ms | 1500 ms |
| `response_editor` | 300 ms | 800 ms | 1500 ms |

Notes:
- `pedagogy` is expected to dominate tail latency.
- `bridge_planner` latency may spike on deep prerequisite graphs; path bounds still apply.

### 4.3 Correctness and replay SLOs

- `replay_validation_pass_rate` >= 99.9% on nightly sampled replay jobs
- deterministic-artifact mismatch rate <= 0.1%
- `version_scope_mismatch` rate <= 1.0% of replay attempts (tracked separately from correctness failures)
- `as_of_consistency_violation_rate` = 0.0%

Replay alerting rationale:
- replay SLO is evaluated over long windows
- paging uses a lower acute threshold to catch regressions quickly without paging on minor long-window drift

## 5. Time Budget Allocation Policy

`time_budget_ms` is orchestrator-assigned per invocation.

Default per-turn budget policy:
- mode weights allocate the full turn budget (not a post-reservation remainder)
- safety + response editor share has a guaranteed combined floor of 15% of total turn budget
- commit overhead is covered by orchestrator reserve outside per-agent envelopes

Mode-default weights:
- `learn`: modeler 15%, navigator 10%, pedagogy 55%, assessor 5%, safety 10%, editor 5%
- `practice/check/reflect`: modeler 15%, navigator 10%, pedagogy 45%, assessor 15%, safety 10%, editor 5%
- `bridge`: modeler 15%, navigator 10%, bridge_planner 25%, pedagogy 30%, assessor 5%, safety 10%, editor 5%

Budget policy constraints:
- never allocate below 100 ms to deterministic/control agents (`learner_modeler`, `navigator`, `safety_policy`, `response_editor`) unless critically degraded mode is active
- retry invocations consume the same turn budget pool

Critically degraded mode trigger:
- active Degradation Level 3, or
- turn budget below `TURN_BUDGET_CRITICAL_FLOOR_MS = 800`

Retry budget accounting (planning bound):
- let `B` be full turn budget
- let `w_ped` be pedagogy base weight for the mode
- let `w_safe` be safety base weight for the mode
- retry-demand upper bound factor:
  - `retry_demand_factor = 1 + w_ped + 2*w_safe`
- bridge-mode example: `1 + 0.30 + 0.20 = 1.50`
- this factor expresses requested demand, not guaranteed consumption; hard timeout caps and shared-pool enforcement bound actual usage

## 6. Throughput and Capacity Targets

- sustained throughput target: >= 30 accepted turns/second per runtime cluster
- burst target (60s): >= 75 turns/second with p95 turn latency <= 5000 ms
- queue wait p95 before orchestrator start <= 150 ms

Capacity planning baseline:
- maintain >= 30% headroom against 95th percentile hourly demand
- autoscale trigger when either:
  - CPU > 70% for 5m, or
  - pending turns > 2x steady-state baseline for 3m

## 7. Error Budget Policy

Monthly error budgets:
- availability budget = 0.5% of accepted turns
- success budget = 1.0% of accepted turns

Burn-rate policies:
- fast burn alert: >= 10% monthly budget consumed in 1 hour
- medium burn alert: >= 25% monthly budget consumed in 6 hours
- slow burn alert: >= 50% monthly budget consumed in 3 days

Budget actions:
- fast burn: freeze non-critical deploys, enable conservative degradation profile
- medium burn: require on-call + owner approval for production changes
- budget exhausted: change freeze except incident fixes and reliability improvements

## 8. Degradation and Backpressure Rules

When runtime is overloaded or agent timeouts spike:

Level 1 (mild):
- reduce navigator candidates from 3 to 2
- tighten pedagogy output target to max 1 short paragraph + 1 explicit action line
- tighten bridge planning exploration via temporary `max_bridge_path_len_override=5`
- accepted tradeoff: Level 1 may increase `bridge_too_long` outcomes

Level 2 (moderate):
- enforce deterministic fallback on navigator timeout immediately (no retry)
- cap assessor output to at most 1 event intent and skip optional secondary evidence derivation
- reduce bridge replanning attempts per turn

Level 3 (severe):
- hard cap turn concurrency
- return retryable `TutorTurnError(agent_timeout)` for overflow beyond safe queue bounds
- preserve trace integrity and no-partial-commit invariants

Never degrade:
- graph legality checks
- safety gate
- append-only and atomic commit guarantees
- replay trace field requirements

Governance interaction rule:
- while any degradation level is active, governance latitude dashboards must annotate the period and exclude those windows from baseline latitude trend interpretation.

## 9. Alerts and Paging

Page immediately:
- turn availability < 98.0% over 10 minutes
- p99 turn latency > 10000 ms over 10 minutes
- trace completeness < 99.0% over 15 minutes
- replay validation pass rate < 99.0% in nightly job
- `as_of_consistency_violation_rate` > 0.0% for 10 consecutive minutes

Ticket/non-page alerts:
- p95 turn latency > 4000 ms over 1 hour
- any agent p95 latency exceeds SLO by >20% over 1 hour
- `version_scope_mismatch` > 2% over 1 day
- bridge informational SLI `bridge_turn_latency_ms` p95 > 5500 ms over 1 day

## 10. Observability Requirements

Per turn:
- `turn_id`, `learner_id` (hashed), `curriculum_id`, `mode`, `as_of`
- selected node
- fallback usage flags
- committed event intent count
- degradation level tag

Per agent call:
- `request_id`, `agent`, status, latency, timeout flag
- deterministic comparator present flag (where required)

Sampling:
- 100% metrics, 100% structured logs for errors, 10% full successful turn traces (configurable)

Data retention:
- operational logs: 30 days hot, 180 days cold
- metrics: 13 months
- sampled replay reports: 90 days

## 11. Release Gates

A runtime release may progress to production only if:
- all contract tests in `agent_io_contracts_v1.md` pass
- synthetic load test meets p95 turn latency <= 3500 ms at target throughput
- replay-validation canary passes >= 99.9%
- no fast-burn error-budget alert active

Rollback triggers:
- two consecutive 15-minute windows with availability < 98.5%
- trace completeness drops below 99.0%
- replay deterministic-artifact mismatch > 1.0% on canary sample

## 12. Incident Playbook Hooks

Severity mapping:
- Sev1: widespread turn failures, safety gate bypass risk, trace integrity break, or non-zero sustained `as_of` consistency violations
- Sev2: sustained latency SLO breach without correctness loss
- Sev3: isolated agent degradation with stable fallback behavior

Mandatory incident artifacts:
- timeline (UTC)
- affected SLIs/SLOs
- fallback/degradation level transitions
- root cause and prevented-impact estimate
- follow-up reliability actions with owners

## 13. Known Deferrals

- Per-agent model/provider-specific latency envelopes are deferred to provider runbooks.
- Regional SLO splits are deferred until multi-region deployment.
- Cost-per-turn targets are deferred to FinOps policy.

## 14. Implementation Checklist

- [ ] SLI/SLO metric definitions implemented in telemetry pipeline
- [ ] Agent latency dashboards and burn-rate alerts configured
- [ ] Degradation level controller implemented and tested
- [ ] Runtime `as_of` consistency assertion and metric implemented
- [ ] Replay validation nightly job with pass-rate reporting
- [ ] Release gate checks wired into CI/CD
- [ ] Incident runbook templates published
- [ ] Load test profile aligned with turn mix (`learn/practice/check/bridge`)
- [ ] Governance dashboard annotation/exclusion for degradation windows
