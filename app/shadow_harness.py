from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

MODES: tuple[str, ...] = ("learn", "practice", "check", "reflect", "bridge")
HARD_CLASSES: tuple[str, ...] = ("safety", "legality", "immutability", "replay_integrity")
SOFT_WEIGHTED_RATE_THRESHOLD_PCT = 0.5
SOFT_PER_MODE_THRESHOLD_PCT = 1.0


def _to_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def _normalize_mode_weights(mode_mix_weights: dict[str, float] | None) -> dict[str, float]:
    if not isinstance(mode_mix_weights, dict):
        equal = 1.0 / len(MODES)
        return {mode: equal for mode in MODES}
    weights: dict[str, float] = {}
    for mode in MODES:
        raw = mode_mix_weights.get(mode)
        if isinstance(raw, (int, float)) and raw >= 0:
            weights[mode] = float(raw)
        else:
            weights[mode] = 0.0
    total = sum(weights.values())
    if total <= 0:
        equal = 1.0 / len(MODES)
        return {mode: equal for mode in MODES}
    return {mode: (value / total) for mode, value in weights.items()}


def _classify_turn(turn: dict[str, Any]) -> tuple[set[str], bool]:
    legacy = turn.get("legacy") if isinstance(turn.get("legacy"), dict) else {}
    new = turn.get("new") if isinstance(turn.get("new"), dict) else {}

    hard_classes: set[str] = set()
    mapped_hard_keys = {
        "safety": ("safety_blocked",),
        "legality": ("legality_ok",),
        "immutability": ("immutability_ok",),
        "replay_integrity": ("replay_integrity_ok",),
    }
    for hard_class, keys in mapped_hard_keys.items():
        for key in keys:
            left = _to_bool(legacy.get(key))
            right = _to_bool(new.get(key))
            if left is None or right is None:
                continue
            if left != right:
                hard_classes.add(hard_class)
                break

    manual_hard = turn.get("manual_hard_classes")
    if isinstance(manual_hard, list):
        for item in manual_hard:
            if isinstance(item, str) and item in HARD_CLASSES:
                hard_classes.add(item)

    soft_divergence = False
    if not hard_classes:
        compare_keys = ("selected_node", "error_code", "response_hash")
        for key in compare_keys:
            if key not in legacy or key not in new:
                continue
            if legacy.get(key) != new.get(key):
                soft_divergence = True
                break

        manual_soft = turn.get("manual_soft_divergence")
        if isinstance(manual_soft, bool):
            soft_divergence = manual_soft

    return hard_classes, soft_divergence


def run_shadow_comparison(
    *,
    compared_turns: list[dict[str, Any]],
    mode_mix_weights: dict[str, float] | None = None,
    observed_window_days: int | None = None,
    stability_window_days_required: int = 14,
    min_sample_size_required: int = 50000,
    batch_key: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    rows = [row for row in compared_turns if isinstance(row, dict)]
    weights = _normalize_mode_weights(mode_mix_weights)

    per_mode_counts: dict[str, dict[str, float]] = {
        mode: {"compared_turns": 0.0, "soft_divergences": 0.0}
        for mode in MODES
    }
    hard_class_counts = {hard: 0 for hard in HARD_CLASSES}
    hard_divergence_count = 0
    soft_divergence_count = 0

    for row in rows:
        mode = row.get("mode")
        if not isinstance(mode, str) or mode not in MODES:
            continue
        per_mode_counts[mode]["compared_turns"] += 1
        hard_classes, soft_divergence = _classify_turn(row)
        if hard_classes:
            hard_divergence_count += 1
            for hard in hard_classes:
                hard_class_counts[hard] += 1
            continue
        if soft_divergence:
            soft_divergence_count += 1
            per_mode_counts[mode]["soft_divergences"] += 1

    per_mode: dict[str, dict[str, float]] = {}
    weighted_soft_divergence_rate_pct = 0.0
    per_mode_soft_pass = True
    compared_count = int(sum(bucket["compared_turns"] for bucket in per_mode_counts.values()))
    for mode in MODES:
        compared = float(per_mode_counts[mode]["compared_turns"])
        soft = float(per_mode_counts[mode]["soft_divergences"])
        soft_rate_pct = (soft / compared * 100.0) if compared > 0 else 0.0
        weighted_contribution_pct = soft_rate_pct * weights[mode]
        weighted_soft_divergence_rate_pct += weighted_contribution_pct
        if compared > 0 and soft_rate_pct > SOFT_PER_MODE_THRESHOLD_PCT:
            per_mode_soft_pass = False
        per_mode[mode] = {
            "compared_turns": int(compared),
            "soft_divergences": int(soft),
            "soft_divergence_rate_pct": soft_rate_pct,
            "weight": weights[mode],
            "weighted_contribution_pct": weighted_contribution_pct,
        }

    hard_tier_pass = hard_divergence_count == 0
    soft_tier_pass = (
        weighted_soft_divergence_rate_pct <= SOFT_WEIGHTED_RATE_THRESHOLD_PCT
        and per_mode_soft_pass
    )
    sample_size_pass = compared_count >= int(min_sample_size_required)
    stability_window_pass = (
        observed_window_days is not None
        and int(observed_window_days) >= int(stability_window_days_required)
    )
    switch_eligible = hard_tier_pass and soft_tier_pass and sample_size_pass and stability_window_pass

    blocking_reasons: list[str] = []
    if not hard_tier_pass:
        blocking_reasons.append("hard_tier_divergence")
    if not soft_tier_pass:
        blocking_reasons.append("soft_tier_divergence_threshold")
    if not sample_size_pass:
        blocking_reasons.append("min_sample_not_met")
    if not stability_window_pass:
        blocking_reasons.append("stability_window_not_met")

    return {
        "artifact_type": "shadow_comparison_run",
        "created_at": datetime.now(UTC),
        "batch_key": batch_key,
        "notes": notes,
        "compared_turns": compared_count,
        "hard_divergence_count": int(hard_divergence_count),
        "soft_divergence_count": int(soft_divergence_count),
        "hard_divergence_class_counts": hard_class_counts,
        "weighted_soft_divergence_rate_pct": float(weighted_soft_divergence_rate_pct),
        "per_mode": per_mode,
        "mode_mix_weights": weights,
        "observed_window_days": int(observed_window_days) if observed_window_days is not None else None,
        "stability_window_days_required": int(stability_window_days_required),
        "min_sample_size_required": int(min_sample_size_required),
        "stability_window_pass": bool(stability_window_pass),
        "sample_size_pass": bool(sample_size_pass),
        "hard_tier_pass": bool(hard_tier_pass),
        "soft_tier_pass": bool(soft_tier_pass),
        "switch_eligible": bool(switch_eligible),
        "blocking_reasons": blocking_reasons,
    }
