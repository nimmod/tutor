# Governance Tag Vocabulary Follow-Up

Date: 2026-02-19  
Status: Decision recorded for current cycle (keep existing tags)

## Context

Current deterministic-rule admission tags:
- `safety`
- `legality`
- `replay_integrity`
- `temporary_policy_patch`

During governance remediation, some deterministic quality heuristics (for example generation-time readability caps) were tagged as `replay_integrity` provisionally to keep deterministic validator behavior auditable.

## Decision (Current Cycle)

Decision: do **not** add a new tag class in this cycle.

Selected option:
- keep existing tags only
- continue provisional mapping for deterministic quality heuristics with explicit rationale

## Why this matters

Without a dedicated quality tag:
- rule classification can become stretched (`replay_integrity` used as catch-all),
- cross-spec tag semantics become less precise.

With a dedicated quality tag:
- tagging clarity improves,
- audits can separate correctness/safety controls from quality-shaping controls.

## Decision Options

1. Keep existing tags only
- Pros: no governance schema change.
- Cons: continued provisional tagging for quality heuristics.

2. Add `quality_constraint`
- Pros: cleaner taxonomy for deterministic quality rules.
- Cons: requires governance spec update and re-baselining of audit templates.

## Next Cycle Follow-Up

Re-evaluate whether to add `quality_constraint` in the next governance delta cycle.

Until then:
- use current tags
- require explicit rationale whenever quality heuristics are mapped provisionally
