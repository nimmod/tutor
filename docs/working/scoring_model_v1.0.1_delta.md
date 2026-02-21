# Scoring Model Delta

Version: 1.0.1  
Base: 1.0.0  
Status: Draft for implementation

## Summary

This delta tightens Scoring Model v1 with deterministic clarifications and one behavioral guardrail change (`hint_rate` clamp).

## Normative changes

1. Initial state explicitly defined for non-milestone nodes:
- `mastery=0.0`, `confidence=0.0`, `forgetting_risk=0.0`, `attempts=0`, `last_seen_at=null`

2. Cold-start behavior documented:
- with defaults, approximately 4 high-score attempts (~0.85) are needed to cross default mastery threshold 0.70 from zero.

3. Confidence penalty guardrail:
- `hint_rate` is now clamped to `[0,1]` before penalty term in confidence formula.

4. Consistency term fully specified:
- computed over last `K=8` scored contributions by `sequence_no`
- weighted stddev uses contribution weights (`attempt=1.0`, `bridge=0.8`, `reflection=0.5`) multiplied by target weight.

5. Forgetting-risk semantics clarified for unseen nodes:
- numeric `0.0` is emitted because schema requires numeric `[0,1]` (nullable not allowed)
- interpreted as not-applicable/unseen; consumers must gate forgetting-driven prioritization on `last_seen_at != null`.

6. Disposition ownership clarified:
- scoring spec no longer recommends precedence ordering
- precedence remains owned by projection/disposition policy.

7. Lineage-era target resolution defined:
- resolve targets using event-era topology (`curriculum_version_at_event`)
- map forward via lineage chain with deterministic transfer:
  - unchanged/rename: full transfer
  - split: equal-share transfer of final Stage A contribution weight (mass-conserving across successors)
  - merge: full transfer
  - retired: audit-only drop

8. Correction-chain compliance test added:
- `scoring_error` followed by `duplicate` on same event must nullify target event (last directive wins).

9. Constant rationale added:
- `eta` ordering explicitly reflects evidence strength hierarchy.

## Compatibility

- Formula-compatible for most runs, except confidence may be slightly higher in high-hint/low-evidence nodes due to clamped `hint_rate`.
- Version bump from `1.0.0` to `1.0.1` is patch-level.
