from __future__ import annotations

import pytest

from app.canonical_projection import project


def _spec_v1() -> dict:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus v1",
        "nodes": [
            {"id": "a", "kind": "knowledge", "label": "A"},
            {"id": "b", "kind": "knowledge", "label": "B"},
            {"id": "ex", "kind": "exercise", "label": "Exercise"},
        ],
        "edges": [{"id": "e1", "relation": "assessed_by", "source": "a", "target": "ex"}],
    }


def _spec_v2_split() -> dict:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 2,
        "name": "Calculus v2",
        "nodes": [
            {"id": "a-core", "kind": "knowledge", "label": "A Core"},
            {"id": "a-adv", "kind": "knowledge", "label": "A Adv"},
            {"id": "ex", "kind": "exercise", "label": "Exercise"},
        ],
        "edges": [{"id": "e1", "relation": "assessed_by", "source": "a-core", "target": "ex"}],
        "lineage": {
            "from_curriculum_version": 1,
            "mappings": [
                {"type": "split", "from": "a", "to": ["a-core", "a-adv"]},
                {"type": "retired", "from": "b", "to": []},
                {"type": "unchanged", "from": "ex", "to": ["ex"]},
            ],
        },
    }


def _spec_v2_merge() -> dict:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 2,
        "name": "Calculus v2",
        "nodes": [
            {"id": "ab", "kind": "knowledge", "label": "AB"},
            {"id": "ex", "kind": "exercise", "label": "Exercise"},
        ],
        "edges": [{"id": "e1", "relation": "assessed_by", "source": "ab", "target": "ex"}],
        "lineage": {
            "from_curriculum_version": 1,
            "mappings": [
                {"type": "merge", "from": ["a", "b"], "to": "ab"},
                {"type": "unchanged", "from": "ex", "to": ["ex"]},
            ],
        },
    }


def test_lineage_split_equal_share_transfer_from_event_era_topology() -> None:
    spec_v1 = _spec_v1()
    spec_v2 = _spec_v2_split()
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
    out = project(spec_v2, [spec_v1], events, "2026-02-20T10:00:00Z")
    # Stage A on v1: assessed_by(a)=1.0 and self(ex)=0.4. Split maps a -> a-core/a-adv equally.
    assert out["nodes"]["a-core"]["mastery"] == pytest.approx(0.175, abs=1e-6)
    assert out["nodes"]["a-adv"]["mastery"] == pytest.approx(0.175, abs=1e-6)
    assert out["nodes"]["ex"]["mastery"] == pytest.approx(0.14, abs=1e-6)


def test_lineage_merge_transfers_full_weight() -> None:
    spec_v1 = _spec_v1()
    spec_v2 = _spec_v2_merge()
    events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "a",
            "event_type": "attempt",
            "evidence": {"score": 1.0},
        }
    ]
    out = project(spec_v2, [spec_v1], events, "2026-02-20T10:00:00Z")
    assert out["nodes"]["ab"]["mastery"] == pytest.approx(0.35, abs=1e-6)


def test_lineage_retired_target_drops_scoring_contribution() -> None:
    spec_v1 = _spec_v1()
    spec_v2 = _spec_v2_split()
    events = [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "b",  # b is retired in v2
            "event_type": "attempt",
            "evidence": {"score": 1.0},
        }
    ]
    out = project(spec_v2, [spec_v1], events, "2026-02-20T10:00:00Z")
    assert out["nodes"]["a-core"]["mastery"] == 0.0
    assert out["nodes"]["a-adv"]["mastery"] == 0.0
    assert out["nodes"]["ex"]["mastery"] == 0.0
