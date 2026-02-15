from datetime import UTC, datetime, timedelta

from app.engine import (
    DiagnosticSnapshot,
    apply_decay,
    apply_ema,
    build_demand_contract,
    should_exit_diagnostic,
)


def test_apply_decay_decreases_over_time() -> None:
    now = datetime.now(UTC)
    last = now - timedelta(days=5)
    value = apply_decay(0.8, last, now, lam=0.02)
    assert value < 0.8
    assert value > 0.0


def test_apply_ema_moves_toward_outcome() -> None:
    updated = apply_ema(decayed_mastery=0.3, outcome_score=1.0, alpha=0.1)
    assert updated > 0.3
    assert updated < 1.0


def test_diagnostic_exit_on_three_mastered_concepts() -> None:
    snapshot = DiagnosticSnapshot(
        recent_scores=[0.0, 0.5, 1.0],
        consecutive_completed=3,
        concept_masteries=[0.71, 0.8, 0.75],
        max_tasks_reached=False,
    )
    assert should_exit_diagnostic(snapshot) is True


def test_diagnostic_exit_on_low_variance() -> None:
    snapshot = DiagnosticSnapshot(
        recent_scores=[0.52, 0.49, 0.51],
        consecutive_completed=2,
        concept_masteries=[0.4, 0.5],
        max_tasks_reached=False,
    )
    assert should_exit_diagnostic(snapshot) is True


def test_diagnostic_stays_active_when_thresholds_not_met() -> None:
    snapshot = DiagnosticSnapshot(
        recent_scores=[0.0, 1.0, 0.0],
        consecutive_completed=2,
        concept_masteries=[0.2, 0.3, 0.4],
        max_tasks_reached=False,
    )
    assert should_exit_diagnostic(snapshot) is False


def test_demand_contract_forces_l1_on_fatigue() -> None:
    contract = build_demand_contract(
        mode="FORMAL_REASONING",
        age_band="adult",
        ability_level="advanced",
        writing_fluency="advanced",
        cognitive_style="analytic",
        recent_outcomes=["SUCCESS", "SUCCESS", "SUCCESS"],
        fatigue_signal=True,
    )
    assert contract.demand_level == "L1"
    assert contract.downshift_applied is True


def test_demand_contract_caps_diagnostic_mode_at_l2() -> None:
    contract = build_demand_contract(
        mode="DIAGNOSTIC",
        age_band="adult",
        ability_level="advanced",
        writing_fluency="advanced",
        cognitive_style="mixed",
        recent_outcomes=["SUCCESS", "SUCCESS", "SUCCESS", "SUCCESS"],
        fatigue_signal=False,
    )
    assert contract.demand_level == "L2"


def test_demand_contract_downshifts_after_fail_streak() -> None:
    contract = build_demand_contract(
        mode="CONCEPTUAL",
        age_band="adult",
        ability_level="intermediate",
        writing_fluency="developing",
        cognitive_style="mixed",
        recent_outcomes=["FAIL", "FAIL", "PARTIAL", "SUCCESS"],
        fatigue_signal=False,
    )
    assert contract.demand_level == "L2"
    assert contract.downshift_applied is True


def test_demand_contract_upshifts_with_strong_recent_success() -> None:
    contract = build_demand_contract(
        mode="FACTUAL",
        age_band="adult",
        ability_level="advanced",
        writing_fluency="proficient",
        cognitive_style="mixed",
        recent_outcomes=["SUCCESS", "SUCCESS", "SUCCESS", "SUCCESS"],
        fatigue_signal=False,
    )
    assert contract.demand_level == "L4"


def test_demand_contract_adds_style_specific_requirement() -> None:
    contract = build_demand_contract(
        mode="CONCEPTUAL",
        age_band="adult",
        ability_level="intermediate",
        writing_fluency="developing",
        cognitive_style="example_first",
        recent_outcomes=["PARTIAL", "SUCCESS"],
        fatigue_signal=False,
    )
    assert "begin with a concrete example" in contract.required_elements


def test_demand_contract_applies_rich_cognitive_style_brief_requirements() -> None:
    brief = (
        "Teach me by making artifacts. Start with a top-level map, then micro-steps with checkpoints. "
        "Use A/B contrasts and force a choice. Define assumptions and constraints. "
        "End with a concrete deliverable. Force a minimal working version early and use time boxes."
    )
    contract = build_demand_contract(
        mode="CONCEPTUAL",
        age_band="adult",
        ability_level="intermediate",
        writing_fluency="developing",
        cognitive_style=brief,
        recent_outcomes=["PARTIAL", "SUCCESS"],
        fatigue_signal=False,
    )
    assert contract.response_type == "constrained making response"
    assert "produce a concrete artifact output" in contract.required_elements
    assert "start with a top-level map before detail" in contract.required_elements
    assert "use small testable steps with checkpoints" in contract.required_elements
    assert "force a minimal working version early before expanding" in contract.required_elements
    assert "apply stop rules and time boxes" in contract.required_elements
    assert "map -> micro-steps -> verified output -> iteration" in contract.prompt_hint


def test_demand_contract_downshifts_on_low_confidence_scores() -> None:
    contract = build_demand_contract(
        mode="CONCEPTUAL",
        age_band="adult",
        ability_level="advanced",
        writing_fluency="proficient",
        cognitive_style="analytic",
        recent_outcomes=["SUCCESS", "SUCCESS", "SUCCESS"],
        recent_format_scores=[0.8, 0.9, 0.85],
        recent_confidence_scores=[0.2, 0.3, 0.35],
        low_stamina_recent=False,
        fatigue_signal=False,
    )
    assert contract.demand_level in {"L2", "L3"}
    assert contract.downshift_applied is True


def test_demand_contract_downshifts_on_recent_low_stamina_guardrail() -> None:
    contract = build_demand_contract(
        mode="FACTUAL",
        age_band="adult",
        ability_level="intermediate",
        writing_fluency="developing",
        cognitive_style="mixed",
        recent_outcomes=["SUCCESS", "PARTIAL"],
        recent_format_scores=[0.7, 0.7],
        recent_confidence_scores=[0.7, 0.7],
        low_stamina_recent=True,
        fatigue_signal=False,
    )
    assert contract.demand_level == "L1"
    assert contract.downshift_applied is True


def test_demand_contract_never_exceeds_l4() -> None:
    contract = build_demand_contract(
        mode="FORMAL_REASONING",
        age_band="adult",
        ability_level="advanced",
        writing_fluency="advanced",
        cognitive_style="analytic",
        recent_outcomes=["SUCCESS", "SUCCESS", "SUCCESS", "SUCCESS", "SUCCESS"],
        recent_format_scores=[1.0, 1.0, 1.0],
        recent_confidence_scores=[1.0, 1.0, 1.0],
        low_stamina_recent=False,
        fatigue_signal=False,
    )
    assert contract.demand_level == "L4"


def test_demand_contract_never_drops_below_l1() -> None:
    contract = build_demand_contract(
        mode="DIAGNOSTIC",
        age_band="child",
        ability_level="foundational",
        writing_fluency="emerging",
        cognitive_style="mixed",
        recent_outcomes=["FAIL", "FAIL", "FAIL", "FAIL"],
        recent_format_scores=[0.0, 0.1],
        recent_confidence_scores=[0.0, 0.1],
        low_stamina_recent=True,
        fatigue_signal=False,
    )
    assert contract.demand_level == "L1"
