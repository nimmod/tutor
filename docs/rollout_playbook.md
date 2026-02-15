# Adaptive Tutor Rollout Playbook

## Objective

Roll out adaptive writing-demand behavior safely while monitoring quality by learner segment.

## Phased Rollout

### Phase 0: Internal Validation

- Scope: team-only and local test users.
- Duration: minimum 3 days or 200 turns, whichever is later.
- Required checks:
  - `make test`
  - `make test-integration`
  - `make e2e-local`
  - `curl -H "x-admin-token: $ADMIN_TOKEN" "$APP_URL/admin/metrics/turns?since_hours=72"`
  - `make segment-metrics`
- Exit criteria:
  - no blocking regressions in API/UI paths
  - success-rate trend stable by mode
  - no persistent downshift lock for normal users

### Phase 1: Limited Cohort

- Scope: small pilot group (e.g., 10-20 users).
- Duration: minimum 1 week.
- Daily checks:
  - admin mode metrics endpoint
  - segment metrics script output
  - review sampled tutor outputs for shape clarity
- Guardrails:
  - if average confidence drops below `0.40` in any segment for two consecutive days, pause expansion
  - if downshift-recommended turns exceed `40%` for any segment, investigate overload

### Phase 2: Broader Release

- Scope: all users.
- Cadence:
  - daily dashboard checks for first week
  - weekly tuning review afterward
- Rollback trigger examples:
  - substantial success-rate regression by mode
  - widespread UI confusion around expected response shape
  - unstable demand oscillation across consecutive turns

## Tuning Review Checklist

- Review by mode:
  - success, partial, fail proportions
  - avg learner length and tutor length
  - avg retry count
- Review by segment (`age_band`, `ability_level`):
  - avg correctness
  - avg format adherence
  - avg confidence
  - share of `downshift_recommended`
- Adjustments to consider:
  - reduce baseline demand for overloaded segments
  - increase specificity of mode templates
  - tighten/loosen low-confidence downshift thresholds

## Commands

```bash
# 1) Mode-level metrics
curl -H "x-admin-token: $ADMIN_TOKEN" "$APP_URL/admin/metrics/turns?since_hours=168"

# 2) Segment-level metrics
make segment-metrics

# 3) Full verification pass
make test
DATABASE_URL="$DATABASE_URL" make test-integration
make e2e-local
```
