# Canonical Schema Delta

Version: 0.1.2 (patch)  
Status: Locked for implementation  
Base: Canonical Schema 0.1.1 (2026-02-19)

## 1. Scope

This delta resolves the two remaining canonical open decisions:
1. Decision trace retention policy
2. Threshold for blocking legacy-to-new switch in shadow phase

No core document model, node/edge/event schema shape, or projection signature is changed.

## 2. Normative Changes

### 2.1 DecisionTrace retention policy (resolved)

Canonical `DecisionTrace` records are timeline-authoritative artifacts and are retained indefinitely.

Retention split model:

1. Canonical trace fields (non-prunable)
- Canonical fields are non-prunable and must remain available for deterministic replay and legality revalidation.
- Canonical set includes:
  - fields defined in canonical `DecisionTrace` schema
  - declared trace extension blocks that are required by locked replay contracts in dependent specs
- Current explicit extension example:
  - `content_resolution` replay block defined by `learning_content_generation_v1.md`

2. Out-of-band diagnostics (prunable)
- Non-canonical diagnostics may be stored out-of-band with finite TTL.
- Out-of-band diagnostics must not be required for deterministic replay or legality revalidation.
- Implementations must define concrete TTL policy.
- Advisory defaults:
  - hot retention: 90 days
  - cold retention: 1 year

Boundary discrimination rule:
- A trace field is canonical if it is in:
  - canonical `DecisionTrace` schema, or
  - a declared replay-required extension block in a locked dependent spec.
- Any other trace-associated diagnostic payload is out-of-band.

### 2.2 Shadow-phase switch gate (resolved)

Shadow-to-switch progression uses a two-tier gate.

1. Hard-tier correctness gate (zero tolerance)
- Any hard-tier divergence blocks switch immediately.
- Hard-tier classes:
  - `safety`
  - `legality`
  - `immutability` (canonical append-only invariant; not an admission-gate class)
  - `replay_integrity`
- Threshold: `0` tolerated hard-tier divergence events.

2. Soft-tier behavioral parity gate (bounded)
- Weighted divergence rate across compared turns: `<= 0.5%`
- Per-mode divergence cap (`learn`, `practice`, `check`, `reflect`, `bridge`): each `<= 1.0%`
- Stability window: 14 consecutive days
- Minimum sample size in pass window: >= 50,000 compared turns

Weighting rule:
- Soft-tier weighted divergence uses the production mode-mix weighting profile.
- Weight profile must be fixed for the full evaluation window and recorded with audit output.

Switch rule:
- Switch may proceed only when both tiers pass.
- Hard-tier breach blocks switch immediately.

Soft-tier breach remediation rule:
- switch remains blocked
- remediation issue must be opened and tracked
- after remediation deployment, parity window resets
- a fresh 14-day pass window with minimum sample must be achieved before switch

### 2.3 Open decision status update

In the composed canonical state including this delta:
- Open Decision #1 is resolved by Section 2.1.
- Open Decision #2 is resolved by Section 2.2.

For lock-process compliance:
- this resolution is expressed in delta form only.
- base `canonical_schema_v0.1.1.md` remains unchanged while locked.

## 3. Compatibility

This delta is patch-level and backward compatible.

Notes:
- no document parse/shape break is introduced
- this delta makes policy previously marked as open now explicit and normative
