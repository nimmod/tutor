# Scoring Model Specification

Version: 1.0.1
Status: Locked for implementation
Last updated: 2026-02-19
Locked at: 2026-02-19
Depends on:
- canonical_schema_v0.1.1.md
- multi_agent_runtime_v0.2.md

## 1. Scope

This document defines Scoring Model v1 for projection:
- exact formulas for `mastery`, `confidence`, `forgetting_risk`
- default constants
- clamp and numeric hygiene rules
- deterministic correction handling semantics
- event-era target resolution with lineage-forward mapping

This model is referenced by:
- `LearnerView.projection_components.scoring_model_version = "1.0.1"`
- `DecisionTrace.projection_components.scoring_model_version = "1.0.1"`

## 2. Inputs and Outputs

Projection signature (canonical):
```
project(spec, lineage_chain, events, as_of) -> LearnerView
```

Scoring model v1 consumes:
- curriculum graph (`spec` + lineage resolution)
- timeline event prefix up to `last_event_sequence_no`
- `as_of` timestamp

Scoring model v1 produces per node:
- `mastery` in `[0,1]`
- `confidence` in `[0,1]`
- `forgetting_risk` in `[0,1]`
- `attempts` (non-negative integer)
- `last_seen_at` timestamp

Milestone node mastery is derived by schema rule (`min` of `comprises` members) and is not directly updated by event scoring.

Out-of-scope signal in v1:
- `interest` is not computed by Scoring Model v1.
- Consumers requiring `interest` must default to `0.5` when unavailable.

### 2.1 Initial state (normative)

For every non-milestone node at projection start:
- `mastery = 0.0`
- `confidence = 0.0`
- `forgetting_risk = 0.0`
- `attempts = 0`
- `last_seen_at = null`

For milestone nodes:
- mastery is derived only after non-milestone scoring is complete.

## 3. Numeric Primitives

Definitions:
- `clamp01(x) = min(1, max(0, x))`
- `clamp(x, lo, hi) = min(hi, max(lo, x))`
- `days(dt) = max(0, seconds(dt) / 86400.0)`
- `exp2(x) = 2^x`

Numeric hygiene:
- Non-finite inputs (`NaN`, `+/-Inf`) are treated as missing.
- Missing numeric inputs use defaults from Section 9.
- All emitted bounded metrics are clamped with `clamp01`.
- Materialized floating-point outputs are rounded to 6 decimal places.

## 4. Event Normalization

All events are processed in ascending `sequence_no`.

### 4.1 Effective score extraction

`score(e)` is used for `attempt`, `bridge`, and `reflection`.

Rules:
- If `e.evidence.score` exists and is finite: `score(e) = clamp01(e.evidence.score)`.
- Else if `e.event_type == attempt`:
  - if `hints_used` exists: `score(e) = clamp01(1 - 0.15 * clamp(hints_used, 0, 4))`
  - else `score(e) = 0.55`
- Else if `e.event_type == bridge`: `score(e) = 0.75`
- Else if `e.event_type == reflection`:
  - if `e.evidence.raw.self_score` exists and finite: `score(e) = clamp01(e.evidence.raw.self_score)`
  - else `score(e) = 0.60`
- Else: no score (not applicable).

### 4.2 Target resolution (event-era topology, lineage-forward)

Target resolution is evaluated in two stages.

Stage A: resolve targets in event-era topology
- Resolve event node and edges in `CurriculumSpec` at `event.curriculum_version_at_event`.
- Given event node `n_event_era`:
  - If `n.kind in {knowledge, skill}`: target is `n` with weight `1.0`.
  - If `n.kind == exercise`:
    - For each `assessed_by(source -> n)`: target `source` with weight `1.0`.
    - For each `practices(n -> target)`: target `target` with weight `0.6`.
    - Exercise self-target weight:
      - `0.4` if any assessed/practice targets exist.
      - `1.0` if none exist.
  - If `n.kind == milestone`: no direct mastery update.
- For duplicate target IDs in Stage A from the same event, keep the maximum weight.

Stage B: map Stage A targets to current spec via lineage chain
- For each Stage A target, walk lineage hops from event version to current version.
- Per hop mapping semantics:
  - `unchanged` or `rename`: transfer full weight to successor (`x1.0`).
  - `split`: divide weight equally across successors (`x 1/|to|` each).
  - `merge`: transfer full weight to merged successor (`x1.0`).
  - `retired`: drop from scoring path (audit-only, no current-node update).
- If contributions converge to same final target, sum weights and cap at `1.0`.

Split-transfer clarification (normative):
- Equal-share applies to the final Stage A target contribution weight, regardless of how that weight was produced.
- Example:
  - if Stage A produced weight `1.0` (for example from `assessed_by`), split to two successors yields `0.5` each.
  - if Stage A produced weight `0.6` (for example from `practices`), split to two successors yields `0.3` each.
- This preserves total contribution mass across successors (sum of successor weights equals pre-split weight).
- Behavioral consequence: each successor receives a smaller per-node historical update than the pre-split coarse node; this is intentional to avoid over-crediting newly fine-grained concepts.

This ensures historical events use the pedagogical graph that existed when the event happened, then map identity into the current graph deterministically.

## 5. Mastery Update Rules

State variable per node: `M` (`mastery`).

For scored events (`attempt`, `bridge`, `reflection`), per resolved target `t`:
```
delta = eta(event_type) * w_t * (score(e) - M_t_prev)
M_t_new = clamp01(M_t_prev + delta)
```

Learning-rate constants:
- `eta(attempt) = 0.35`
- `eta(bridge) = 0.30`
- `eta(reflection) = 0.12`

Rationale:
- direct attempt evidence is strongest,
- bridge completion is strong but slightly weaker than direct attempt,
- reflection is soft self-report evidence and therefore lower weight.

For `hint` events, per resolved target `t`:
```
penalty = lambda_hint * (0.30 + 0.70 * M_t_prev) * w_t
M_t_new = clamp01(M_t_prev - penalty)
```
with:
- `lambda_hint = 0.025`

For `skip` events:
- no direct mastery change.

### 5.1 Cold-start behavior (normative note)

With defaults (`eta(attempt)=0.35`, `mastery_threshold=0.70`), repeated high attempts around `score=0.85` require approximately 4 attempts to cross threshold from cold start (`M0=0`). This is intentional and prevents single-event over-promotion.

### 5.2 Attempts counter

`attempts` increments by 1 for each `attempt` event that resolves to the node as a target (including direct and mapped exercise targets).

## 6. Confidence Formula

Confidence is recomputed from event-derived statistics per node at projection end.

Let scored contributions for node `t` be ordered by `sequence_no` and truncated to last `K=8` entries.
For contribution `i`:
- value `x_i = score(e_i)`
- weight `q_i = base_weight(event_type_i) * w_i`
- `base_weight(attempt)=1.0`, `base_weight(bridge)=0.8`, `base_weight(reflection)=0.5`

Then:
- `n_eff = sum(q_i)` over scored contributions
- `hint_eff = sum(0.5 * w_j)` over hint contributions to node
- `hint_rate_raw = hint_eff / max(1.0, n_eff)`
- `hint_rate = clamp01(hint_rate_raw)`

Coverage term:
```
coverage = 1 - exp(-n_eff / k_cov)
k_cov = 4.0
```

Consistency term (weighted stddev over last `K=8` scored contributions by `sequence_no`):
```
if count(scored_contribs) < 2 or n_eff < 1.5:
  consistency = 0.50
else:
  mu = sum(q_i * x_i) / sum(q_i)
  sigma_w = sqrt(sum(q_i * (x_i - mu)^2) / sum(q_i))
  consistency = 1 - min(1, sigma_w / sigma_max)
sigma_max = 0.30
```

Recency term:
```
recency = exp(-days(as_of - last_scored_contribution_at) / tau_conf)
tau_conf = 30.0
```
If no scored contributions, `recency = 0.0`.

Final confidence:
```
confidence = clamp01(
  0.50 * coverage +
  0.35 * consistency +
  0.15 * recency -
  0.10 * hint_rate
)
```

## 7. Forgetting Risk Formula

If node has no scored contributions:
- `forgetting_risk = 0.0`
- reason: canonical schema requires numeric `forgetting_risk` in `[0,1]` (nullable is not permitted).
- interpretation: not-applicable/unseen (not evidence of stable retention).

Else:
```
strength = clamp01(0.70 * mastery + 0.30 * confidence)
half_life_days = hl_min + (hl_max - hl_min) * strength^gamma
retention = exp2(-days(as_of - last_seen_at) / half_life_days)
forgetting_risk = clamp01(1 - retention)
```

Constants:
- `hl_min = 2.0`
- `hl_max = 45.0`
- `gamma = 2.0`

Policy note:
- downstream navigation must gate forgetting-driven prioritization on `last_seen_at != null`.

## 8. Correction Handling (Deterministic)

Correction events do not directly update mastery/confidence.
They alter the effective interpretation of earlier non-correction events within the projected prefix.

### 8.1 Processing model

For projection prefix `<= N`:
1. Collect all events with `sequence_no <= N`.
2. Build correction chains per `target_event_id`, sorted by correction `sequence_no`.
3. For each non-correction event `e`, apply its correction chain in order to produce `effective_event(e)`.
4. Fold only effective non-correction events.

### 8.2 Correction type semantics

- `duplicate`:
  - marks target event inactive (nullified).
- `evidence_override`:
  - marks target event active
  - replace target evidence fields from `correction.evidence.raw.override` (partial overwrite).
- `scoring_error`:
  - marks target event active
  - replace effective `score` with `correction.evidence.raw.corrected_score`.
- `administrative`:
  - no scoring change.

If multiple corrections target the same event, apply sequentially by correction `sequence_no`; last applicable directive wins.

### 8.3 Required correction payloads (scoring-model level)

Additional requirements (beyond schema minimum):
- `evidence_override` requires `evidence.raw.override` object.
- `scoring_error` requires finite `evidence.raw.corrected_score`.

If missing:
- emit warning `CORRECTION_PAYLOAD_MISSING`
- treat the correction as `administrative` (no scoring effect).

## 9. Defaults and Constants

### 9.1 Projection-level defaults

- Default edge `mastery_threshold` when omitted: `0.70`
- Decaying disposition threshold (`forgetting_risk`): `0.45`

### 9.2 Event input defaults

- Attempt without score and without hints: `score = 0.55`
- Bridge without score: `score = 0.75`
- Reflection without self-score: `score = 0.60`
- Missing `hints_used` in derived attempt scoring: treated as absent.

### 9.3 Clamp defaults

- `hints_used` clamp for derived attempt scoring: `[0, 4]`
- `hint_rate` is clamped to `[0,1]` before confidence penalty application.
- All bounded outputs: `[0,1]`

## 10. Disposition Interface Boundary

Scoring model produces inputs used by disposition logic:
- `mastery`
- `forgetting_risk`
- `attempts`

Disposition precedence/order is defined by projection/disposition policy in canonical schema and is out of scope for this scoring specification.

## 11. Deterministic Pseudocode

```text
function score_projection(spec, lineage_chain, events, as_of):
  effective_events = apply_corrections(events)
  init state for non-milestones:
    mastery=0, confidence=0, forgetting_risk=0, attempts=0, last_seen_at=null

  for e in effective_events ordered by sequence_no:
    targets = resolve_targets_event_era_then_map_forward(spec, lineage_chain, e)
    update last_seen_at for targets

    if e.type in {attempt, bridge, reflection}:
      x = score(e)
      for t in targets:
        M[t] = clamp01(M[t] + eta(e.type) * w(t,e) * (x - M[t]))
        record scored contribution stats for confidence
        if e.type == attempt:
          attempts[t] += 1

    else if e.type == hint:
      for t in targets:
        M[t] = clamp01(M[t] - lambda_hint * (0.30 + 0.70*M[t]) * w(t,e))
        record hint contribution stats

    else if e.type == skip:
      continue

  for each node t:
    confidence[t] = compute_confidence(stats[t], as_of)
    forgetting_risk[t] = compute_forgetting_risk(M[t], confidence[t], last_seen_at[t], as_of)

  derive milestone mastery from comprises edges using min()
  round outputs to 6 decimals
  return node_state
```

## 12. Compliance Tests (Required)

- Determinism: repeated run with identical input yields identical output.
- Correction replay: duplicate/override/scoring_error/admin chains produce expected effective events.
- Correction chain precedence: `scoring_error` followed by `duplicate` on same target event nullifies event (last directive wins).
- Bounds: all bounded outputs in `[0,1]`.
- Monotonic sanity:
  - repeated high-score attempts increase mastery.
  - repeated low-score attempts decrease mastery.
  - no new events + increasing `as_of` increases `forgetting_risk` (for seen nodes).
- Mode consistency:
  - `learn` turns can yield zero scoring events.
  - `bridge` and `check` two-event patterns stay within runtime `0..2` bound.
- Lineage-era consistency:
  - historical event target resolution uses event-era topology before forward mapping.
