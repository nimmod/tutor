# Agent Latitude Governance

Version: 0.1.1
Status: Locked for implementation
Last updated: 2026-02-19
Locked at: 2026-02-19
Depends on:
- canonical_schema_v0.1.1.md
- multi_agent_runtime_v0.2.md
- multi_agent_runtime_v0.2.1_delta.md
- bridge_planning_policy_v1.md
- scoring_model_v1.md

## 1. Purpose

Prevent architectural drift from agentic-with-guardrails to fully deterministic control.

This document defines:
- minimum required decision surfaces for agents
- when deterministic rules may be added
- metrics that detect loss of agent latitude

Healthy latitude (v0 definition):
- agent decision surfaces are real judgment points where agent choices can materially change learner path/teaching strategy within legal constraints.
- latitude metrics measure whether those surfaces are active.
- outcome metrics determine whether that latitude is useful.

## 2. Principle

Deterministic layer owns:
- legality
- safety hard constraints
- deterministic artifact integrity and trace integrity (not deterministic re-generation of agent inference)

Agent layer owns:
- proposals within legal space
- pedagogical strategy
- intent-sensitive tradeoffs among legal alternatives

## 3. Required Agent Decision Surfaces (v0)

These must remain open (non-ceremonial):

1. `navigator`
- may choose among legal candidate nodes, not just top deterministic rank.

2. `bridge_planner`
- may choose any node in actionable legal set `A`.
- deterministic objective remains fallback/baseline comparator.

3. `pedagogy`
- controls explanation strategy and sequencing within mode constraints.
- not reducible to a single fixed deterministic template.

v0 classification for remaining runtime agents:
- `orchestrator`, `learner_modeler`, `safety_policy`, `response_editor` are deterministic/control agents by design and are not protected open-surfaces.
- `assessor` is treated as constrained evidence-interpretation in v0 and is not yet a protected open-surface. If assessor judgment latitude is introduced, it must be added to this section in a versioned update.

Surface-narrowing trigger:
- if any spec/delta narrows or removes a protected surface, architecture review is mandatory before lock.

## 4. Deterministic Rule Admission Gate

Any new deterministic runtime rule must be tagged as exactly one:
- `safety`
- `legality`
- `replay_integrity`

Rules outside these classes are rejected by default.

Classification examples:
- turn-level `as_of` consistency: `replay_integrity`
- canonical trace extension nesting rules: `replay_integrity`
- required stagnation trace annotations: `replay_integrity`

Exception path:
- label as `temporary_policy_patch`
- include owner, reason, and expiry date
- include rollback condition
- auto-review at expiry
- maximum renewals: `2`
- after 2 renewals, patch must be promoted to permanent rule (and pass this gate) or removed

## 5. Latitude Health Metrics

Track weekly.

Metric source rule:
- all latitude metrics are computed from persisted decision traces.
- agent selections are treated as trace-recorded facts and are not expected to be deterministically re-generated during replay.

1. `agent_override_rate` (v0 scoped)
- scope: decisions where deterministic comparator is trace-recorded.
- v0 computable scope is bridge step decisions.
- numerator: accepted agent selections where selected node differs from deterministic top-ranked candidate.
- denominator: bridge step decisions with deterministic ranked candidates present.

2. `bridge_agent_selection_rate`
- share of bridge steps with `selection_source=agent`.

3. `pedagogy_variation_rate`
- share of turns where pedagogical strategy class differs from deterministic default.
- if required strategy-class trace field is absent, metric is `N/A` and must not trigger alerting.

4. `fallback_dominance_streak`
- consecutive days where fallback-selected decisions exceed 95%.
- day counts toward streak only if daily eligible decision count >= `MIN_DAILY_DECISIONS`.

Constants:
- `MIN_DAILY_DECISIONS = 50`

Alert thresholds:
- `agent_override_rate < 0.05` for 7 consecutive eligible days
- `bridge_agent_selection_rate < 0.10` for 7 consecutive eligible days
- `fallback_dominance_streak >= 7`

Interpretation rule:
- latitude metrics are necessary-but-not-sufficient.
- evaluate together with outcome metrics (bridge completion rate, mastery progression, learner drop-off).

## 6. Spec Change Requirements

Forward-looking scope:
- this checklist is mandatory for new runtime/policy specs and deltas.
- existing specs are baseline inputs and tracked through a one-time compliance backlog.

Every new runtime/policy spec must include:

1. `Surface narrowing check`
- explicit yes/no: does this change narrow/remove any Section 3 surface?
- if yes, include architecture-review reference and sign-off.

2. `Agent decision surface`
- what judgment remains non-deterministic.

3. `Deterministic boundary`
- what is constrained and why.

4. `Fallback behavior`
- how deterministic fallback works if agent abstains/fails.

5. `Latitude impact`
- expected effect on Section 5 metrics.

6. `Admission gate tag`
- for each new deterministic rule, include Section 4 tag and rationale.

## 7. Review Cadence

- Weekly: metric review and drift check.
- Monthly: spec audit for temporary patches, expired overrides, and backlog progress.
- Pre-lock for new major policy docs: explicit sign-off that agent surfaces remain real.

Major-change trigger for pre-lock latitude review:
- any spec/delta that changes Section 3 decision surfaces, or
- any spec/delta that introduces new deterministic runtime rules under Section 4.

## 8. Underperforming-Agent Handling

If agent latitude is active but outcome quality degrades:
- improve agent behavior first (prompt/model/tools/policy tuning).
- use deterministic fallback as comparator and guardrail, not as replacement for protected surfaces.
- do not collapse protected decision surfaces unless required by safety or legality, with architecture review.

## 9. Governance and Lock Policy

This governance spec is versioned and lockable.

For this version:
- status is locked for implementation.
- changes must be made via versioned update or explicit delta document; no silent in-place drift.

## 10. Non-Goals

- Does not define pedagogy prompt content.
- Does not change legality validation.
- Does not change scoring formulas.
- Does not replace safety policy.
