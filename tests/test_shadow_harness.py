from __future__ import annotations

from app.shadow_harness import run_shadow_comparison


def test_shadow_harness_blocks_on_hard_tier_divergence() -> None:
    result = run_shadow_comparison(
        compared_turns=[
            {
                "turn_id": "t-1",
                "mode": "learn",
                "legacy": {"safety_blocked": False, "legality_ok": True},
                "new": {"safety_blocked": True, "legality_ok": True},
            }
        ],
        observed_window_days=14,
        min_sample_size_required=1,
    )
    assert result["hard_divergence_count"] == 1
    assert result["hard_tier_pass"] is False
    assert result["switch_eligible"] is False
    assert "hard_tier_divergence" in result["blocking_reasons"]


def test_shadow_harness_can_pass_gate_when_thresholds_met() -> None:
    compared_turns = []
    for i in range(100):
        compared_turns.append(
            {
                "turn_id": f"learn-{i}",
                "mode": "learn",
                "legacy": {"selected_node": "n1", "safety_blocked": False, "legality_ok": True},
                "new": {"selected_node": "n1", "safety_blocked": False, "legality_ok": True},
            }
        )
    result = run_shadow_comparison(
        compared_turns=compared_turns,
        observed_window_days=14,
        min_sample_size_required=100,
    )
    assert result["hard_tier_pass"] is True
    assert result["soft_tier_pass"] is True
    assert result["sample_size_pass"] is True
    assert result["stability_window_pass"] is True
    assert result["switch_eligible"] is True
