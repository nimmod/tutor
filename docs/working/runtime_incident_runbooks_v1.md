# Runtime Incident Runbooks v1

Version: 1.0.0  
Status: Draft for execution  
Last updated: 2026-02-20  
Depends on:
- `runtime_ops_slo_v1.md`
- `runtime_ops_slo_v1.0.2_delta.md`
- `implementation_tickets_v1.md`

## 1. Purpose

Operational runbooks for required incident classes:
- replay mismatch
- safety blockage spikes
- content unavailability spikes
- bridge stagnation spikes

All runbooks follow a shared frame:
1. detect
2. contain
3. diagnose
4. mitigate
5. recover
6. verify
7. close with artifacts

## 2. Shared Prerequisites

- Admin token available for:
  - `GET /admin/metrics/turns`
  - `GET /admin/metrics/slo`
  - `GET /admin/ops/state`
  - `POST /admin/ops/degradation`
  - `POST /admin/ops/alerts/evaluate`
- Runtime logs available for the last 60 minutes.
- Incident channel created with UTC timeline ownership assigned.

Standard artifact bundle:
- incident id
- UTC timeline
- impacted SLIs/SLOs
- degradation transitions
- root cause statement
- mitigation actions + owner
- verification evidence

## 3. Runbook: Replay Mismatch

### Trigger
- `replay_validation_pass_rate < 99.0%` page condition, or
- replay canary reports deterministic artifact mismatch > 1.0%.

### Immediate containment (first 10 minutes)
1. Set degradation level to `2` to reduce blast radius while preserving legality/safety.
2. Freeze non-incident deploys.
3. Capture current SLO snapshot.

### Diagnosis
1. Pull recent shadow/replay diagnostics by mismatch code.
2. Group by:
  - `version_scope_mismatch`
  - `LEGAL_CANDIDATE_SET_MISMATCH`
  - `DETERMINISTIC_RANKING_MISMATCH`
  - `FALLBACK_SELECTION_MISMATCH`
3. Confirm whether issue aligns to:
  - curriculum/version drift
  - projection/scoring version mismatch
  - runtime arbitration regression.

### Mitigation
- If version mismatch: pin runtime to known-good projection/scoring versions.
- If arbitration regression: disable new arbitration path via hotfix and force deterministic fallback selection.
- If data corruption is suspected: stop switch activity, keep legacy authoritative.

### Recovery and verification
1. Re-run replay canary.
2. Require `>= 99.9%` replay pass on canary before exiting incident mode.
3. Return degradation level gradually (`2 -> 1 -> 0`) over monitored windows.

## 4. Runbook: Safety Blockage Spikes

### Trigger
- Sudden increase in safety-blocked turn errors (`safety_blocked`) above normal baseline.

### Immediate containment
1. Set degradation level to `1`.
2. Confirm safety pipeline health (no model/provider outages).
3. Preserve existing safety gate; do not bypass.

### Diagnosis
1. Sample blocked traces and collect dominant blocking reasons.
2. Segment by mode and content source (`published`, `fallback_locale`, on-demand).
3. Identify whether spike is:
  - prompt-template regression
  - resolver content regression
  - malformed user input burst.

### Mitigation
- Roll back offending prompt/content template version.
- Increase sanitization rewrite guardrails.
- Keep `MAX_SAFETY_REWRITE_ATTEMPTS` unchanged unless emergency override is approved.

### Recovery and verification
1. Verify safety-blocked rate returns to baseline band for 30 minutes.
2. Confirm no safety bypass events.
3. Exit degradation mode.

## 5. Runbook: Content Unavailability Spikes

### Trigger
- Elevated `content_unavailable` resolver outcomes for active turns.

### Immediate containment
1. Set degradation level to `1`.
2. Confirm serving fallback behavior still returns legal tutor action.

### Diagnosis
1. Query missing content by `(curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)`.
2. Determine failure class:
  - publish pipeline lag
  - locale/profile fallback regression
  - bad content status transitions.
3. Validate latest published artifact integrity hashes.

### Mitigation
- Fast-publish validated backups for top missing nodes.
- Temporarily enable controlled on-demand generation where policy allows.
- If locale-specific outage: enable approved cross-language fallback policy.

### Recovery and verification
1. Confirm resolver success rates normalize.
2. Confirm no blocked content bypasses review matrix.
3. Record top missing tuples for backlog hardening.

## 6. Runbook: Bridge Stagnation Spikes

### Trigger
- Increased stagnation execution signals on bridge nodes (no meaningful progression after repeated scored events).

### Immediate containment
1. Keep legality and prerequisite constraints intact.
2. Set degradation level to `1` only if latency/throughput impact is concurrent.

### Diagnosis
1. Identify stagnation concentration:
  - by curriculum/mode/node
  - by bridge path length
  - by confidence gate failures.
2. Inspect whether stagnation comes from:
  - over-aggressive confidence gate
  - poor bridge-node content quality
  - repeated deterministic fallback selection without effective agent variation.

### Mitigation
- Trigger replan path with alternate legal bridge candidates.
- Adjust local bridge strategy to shorter legal prerequisites where possible.
- Route top stagnant nodes for content refresh.

### Recovery and verification
1. Confirm stagnation signal rate drops in next monitoring window.
2. Confirm legal selection and safety constraints remain uncompromised.
3. Close incident with top-affected path summary.

## 7. Tabletop/Smoke Drill Checklist

Run monthly per incident class:
1. Inject synthetic trigger condition in staging.
2. Execute containment steps.
3. Execute one mitigation path.
4. Confirm required dashboard/endpoints produce expected decision inputs.
5. Capture full artifact bundle.
6. Record elapsed time to containment and recovery.

Pass criteria:
- runbook completed without undocumented steps
- required artifacts captured
- no safety/legality invariant violations during drill.
