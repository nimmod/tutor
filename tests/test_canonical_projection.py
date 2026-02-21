from __future__ import annotations

import pytest

from app.canonical_projection import project


def _spec() -> dict:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [
            {"id": "k1", "kind": "knowledge", "label": "Limits"},
            {"id": "s1", "kind": "skill", "label": "Compute limits"},
            {"id": "m1", "kind": "milestone", "label": "Unit complete"},
        ],
        "edges": [
            {"id": "e1", "relation": "requires", "source": "k1", "target": "s1"},
            {"id": "e2", "relation": "comprises", "source": "m1", "target": "k1"},
            {"id": "e3", "relation": "comprises", "source": "m1", "target": "s1"},
        ],
    }


def _events() -> list[dict]:
    return [
        {
            "event_id": "evt-2",
            "sequence_no": 2,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "s1",
            "event_type": "attempt",
            "evidence": {"score": 0.9},
        },
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T11:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 0.8},
        },
    ]


def test_projection_uses_sequence_order_not_timestamp_order() -> None:
    spec = _spec()
    events = _events()
    as_of = "2026-02-20T12:00:00Z"
    output = project(spec, [], events, as_of)

    assert output["last_event_sequence_no"] == 2
    assert output["learner_id"] == "u-1"
    assert output["as_of"] == as_of
    assert output["nodes"]["k1"]["attempts"] == 1
    assert output["nodes"]["s1"]["attempts"] == 1
    assert output["nodes"]["k1"]["mastery"] == pytest.approx(0.28, abs=1e-6)
    assert output["nodes"]["k1"]["confidence"] == pytest.approx(0.435391, abs=1e-6)
    assert output["nodes"]["m1"]["mastery"] == min(
        output["nodes"]["k1"]["mastery"], output["nodes"]["s1"]["mastery"]
    )


def test_projection_is_stable_under_event_list_permutation() -> None:
    spec = _spec()
    events = _events()
    as_of = "2026-02-20T12:00:00Z"
    forward = project(spec, [], events, as_of)
    reverse = project(spec, [], list(reversed(events)), as_of)

    assert forward["last_event_sequence_no"] == reverse["last_event_sequence_no"]
    assert forward["as_of"] == reverse["as_of"]
    assert forward["nodes"] == reverse["nodes"]


def test_projection_empty_events_sets_last_event_sequence_zero() -> None:
    spec = _spec()
    output = project(spec, [], [], "2026-02-20T12:00:00Z")
    assert output["last_event_sequence_no"] == 0
    assert output["nodes"]["k1"]["attempts"] == 0
    assert output["nodes"]["k1"]["interest"] == 0.5
    assert output["nodes"]["k1"]["forgetting_risk"] == 0.0
    assert output["nodes"]["k1"]["disposition"] in {
        "available",
        "blocked",
    }


def test_projection_duplicate_correction_nullifies_target_event() -> None:
    spec = _spec()
    events = _events()
    correction = {
        "event_id": "evt-3",
        "sequence_no": 3,
        "timestamp": "2026-02-20T13:00:00Z",
        "learner_id": "u-1",
        "curriculum_id": "calc-101",
        "curriculum_version_at_event": 1,
        "event_type": "correction",
        "evidence": {"correction_type": "duplicate", "target_event_id": "evt-2"},
    }
    with_correction = project(spec, [], events + [correction], "2026-02-20T14:00:00Z")
    without_s1 = project(spec, [], [events[1]], "2026-02-20T14:00:00Z")

    assert with_correction["nodes"]["s1"]["attempts"] == 0
    assert without_s1["nodes"]["s1"]["attempts"] == 0
    assert with_correction["nodes"]["k1"] == without_s1["nodes"]["k1"]


def test_projection_hint_penalty_and_confidence_formula_vector() -> None:
    spec = {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [{"id": "k1", "kind": "knowledge", "label": "Limits"}],
        "edges": [],
    }
    events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 0.8},
        },
        {
            "event_id": "evt-2",
            "sequence_no": 2,
            "timestamp": "2026-02-20T10:01:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "hint",
            "evidence": {},
        },
    ]
    out = project(spec, [], events, "2026-02-20T10:01:00Z")
    node = out["nodes"]["k1"]
    assert node["mastery"] == pytest.approx(0.2676, abs=1e-6)
    assert node["confidence"] == pytest.approx(0.385596, abs=1e-6)
    assert node["attempts"] == 1
    assert node["forgetting_risk"] == 0.0


def test_projection_exercise_target_weighting_vector() -> None:
    spec = {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [
            {"id": "k", "kind": "knowledge", "label": "K"},
            {"id": "s", "kind": "skill", "label": "S"},
            {"id": "ex", "kind": "exercise", "label": "E"},
        ],
        "edges": [
            {"id": "e1", "relation": "assessed_by", "source": "s", "target": "ex"},
            {"id": "e2", "relation": "practices", "source": "ex", "target": "k"},
        ],
    }
    events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "ex",
            "event_type": "attempt",
            "evidence": {"score": 1.0},
        }
    ]
    out = project(spec, [], events, "2026-02-20T10:00:00Z")
    assert out["nodes"]["s"]["mastery"] == pytest.approx(0.35, abs=1e-6)
    assert out["nodes"]["k"]["mastery"] == pytest.approx(0.21, abs=1e-6)
    assert out["nodes"]["ex"]["mastery"] == pytest.approx(0.14, abs=1e-6)
    assert out["nodes"]["s"]["attempts"] == 1
    assert out["nodes"]["k"]["attempts"] == 1
    assert out["nodes"]["ex"]["attempts"] == 1


def test_projection_forgetting_risk_increases_with_as_of_for_seen_nodes() -> None:
    spec = {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [{"id": "k1", "kind": "knowledge", "label": "Limits"}],
        "edges": [],
    }
    events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 0.8},
        }
    ]
    near = project(spec, [], events, "2026-02-20T10:00:00Z")
    later = project(spec, [], events, "2026-03-22T10:00:00Z")
    assert near["nodes"]["k1"]["forgetting_risk"] < later["nodes"]["k1"]["forgetting_risk"]


def test_projection_scoring_error_correction_overrides_effective_score() -> None:
    spec = {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [{"id": "k1", "kind": "knowledge", "label": "Limits"}],
        "edges": [],
    }
    events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 0.2},
        },
        {
            "event_id": "corr-1",
            "sequence_no": 2,
            "timestamp": "2026-02-20T10:01:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "event_type": "correction",
            "evidence": {
                "correction_type": "scoring_error",
                "target_event_id": "evt-1",
                "raw": {"corrected_score": 0.9},
            },
        },
    ]
    out = project(spec, [], events, "2026-02-20T10:02:00Z")
    assert out["nodes"]["k1"]["mastery"] == pytest.approx(0.315, abs=1e-6)


def test_projection_hint_rate_penalty_is_clamped() -> None:
    spec = {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [{"id": "k1", "kind": "knowledge", "label": "Limits"}],
        "edges": [],
    }
    events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 0.8},
        },
        {
            "event_id": "h1",
            "sequence_no": 2,
            "timestamp": "2026-02-20T10:01:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "hint",
            "evidence": {},
        },
        {
            "event_id": "h2",
            "sequence_no": 3,
            "timestamp": "2026-02-20T10:02:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "hint",
            "evidence": {},
        },
        {
            "event_id": "h3",
            "sequence_no": 4,
            "timestamp": "2026-02-20T10:03:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "hint",
            "evidence": {},
        },
    ]
    out = project(spec, [], events, "2026-02-20T10:03:00Z")
    # Confidence remains in-bounds even with a high raw hint-rate ratio.
    assert 0.0 <= out["nodes"]["k1"]["confidence"] <= 1.0


def test_projection_last_correction_directive_wins() -> None:
    spec = {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [{"id": "k1", "kind": "knowledge", "label": "Limits"}],
        "edges": [],
    }
    events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 0.2},
        },
        {
            "event_id": "corr-1",
            "sequence_no": 2,
            "timestamp": "2026-02-20T10:01:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "event_type": "correction",
            "evidence": {
                "correction_type": "scoring_error",
                "target_event_id": "evt-1",
                "raw": {"corrected_score": 0.9},
            },
        },
        {
            "event_id": "corr-2",
            "sequence_no": 3,
            "timestamp": "2026-02-20T10:02:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "event_type": "correction",
            "evidence": {"correction_type": "duplicate", "target_event_id": "evt-1"},
        },
    ]
    out = project(spec, [], events, "2026-02-20T10:03:00Z")
    assert out["nodes"]["k1"]["mastery"] == 0.0
    assert out["nodes"]["k1"]["attempts"] == 0


def test_projection_invalid_correction_payload_degrades_to_noop() -> None:
    spec = {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [{"id": "k1", "kind": "knowledge", "label": "Limits"}],
        "edges": [],
    }
    base_events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 0.8},
        }
    ]
    malformed = {
        "event_id": "corr-1",
        "sequence_no": 2,
        "timestamp": "2026-02-20T10:01:00Z",
        "learner_id": "u-1",
        "curriculum_id": "calc-101",
        "curriculum_version_at_event": 1,
        "event_type": "correction",
        "evidence": {"correction_type": "scoring_error", "target_event_id": "evt-1", "raw": {}},
    }
    out_ok = project(spec, [], base_events, "2026-02-20T10:02:00Z")
    out_malformed = project(spec, [], base_events + [malformed], "2026-02-20T10:02:00Z")
    assert out_ok["nodes"]["k1"] == out_malformed["nodes"]["k1"]
