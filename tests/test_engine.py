from datetime import UTC, datetime, timedelta

from app.engine import DiagnosticSnapshot, apply_decay, apply_ema, should_exit_diagnostic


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
