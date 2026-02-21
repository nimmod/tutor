from __future__ import annotations

from copy import deepcopy

from app.canonical_schema_validation import validate_structural


def _curriculum_spec(*, version: int = 1) -> dict:
    payload = {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": version,
        "name": "Calculus",
        "nodes": [
            {"id": "n1", "kind": "knowledge", "label": "Limits"},
            {"id": "n2", "kind": "skill", "label": "Compute limits"},
            {"id": "ex1", "kind": "exercise", "label": "Limit drill"},
        ],
        "edges": [
            {"id": "e1", "relation": "requires", "source": "n1", "target": "n2"},
            {"id": "e2", "relation": "assessed_by", "source": "n2", "target": "ex1"},
        ],
    }
    if version > 1:
        payload["lineage"] = {
            "from_curriculum_version": version - 1,
            "mappings": [{"type": "unchanged", "from": "n1", "to": ["n1"]}],
        }
    return payload


def _learner_timeline() -> dict:
    return {
        "learner_id": "u-1",
        "curriculum_id": "calc-101",
        "current_curriculum_version": 1,
        "events": [
            {
                "event_id": "evt-1",
                "sequence_no": 1,
                "timestamp": "2026-02-19T10:00:00Z",
                "learner_id": "u-1",
                "curriculum_id": "calc-101",
                "curriculum_version_at_event": 1,
                "node_id": "n2",
                "event_type": "attempt",
                "evidence": {"score": 0.8, "raw": {"k": "v"}},
            }
        ],
        "traces": [
            {
                "trace_id": "tr-1",
                "timestamp": "2026-02-19T10:01:00Z",
                "learner_id": "u-1",
                "curriculum_id": "calc-101",
                "curriculum_version": 1,
                "projection_version": "1.0.0",
                "projection_components": {"scoring_model_version": "1.0.1"},
                "view_basis": {
                    "curriculum_version": 1,
                    "last_event_sequence_no": 1,
                    "as_of": "2026-02-19T10:01:00Z",
                },
            }
        ],
    }


def _decision_trace() -> dict:
    return {
        "trace_id": "tr-1",
        "timestamp": "2026-02-19T10:00:00Z",
        "learner_id": "u-1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "projection_version": "1.0.0",
        "projection_components": {"scoring_model_version": "1.0.1"},
        "view_basis": {
            "curriculum_version": 1,
            "last_event_sequence_no": 1,
            "as_of": "2026-02-19T10:00:00Z",
        },
        "proposals": [
            {
                "agent": "navigator",
                "recommended_node": "n2",
                "confidence": 0.8,
                "rationale": "next logical step",
            }
        ],
        "validation": {"target_node": "n2", "permitted": True},
        "resolution": {"chosen_node": "n2", "strategy": "direct"},
    }


def test_curriculum_spec_valid_passes() -> None:
    result = validate_structural("curriculum_spec", _curriculum_spec())
    assert result.ok
    assert not result.errors


def test_curriculum_spec_requires_lineage_when_version_gt_1() -> None:
    payload = _curriculum_spec(version=2)
    payload.pop("lineage")
    result = validate_structural("curriculum_spec", payload)
    assert not result.ok
    assert any(err.path == "/" and "lineage" in err.message for err in result.errors)


def test_curriculum_spec_duplicate_node_id_fails() -> None:
    payload = _curriculum_spec()
    payload["nodes"].append({"id": "n1", "kind": "knowledge", "label": "Dup"})
    result = validate_structural("curriculum_spec", payload)
    assert not result.ok
    assert any(err.code == "DUPLICATE_NODE_ID" for err in result.errors)


def test_curriculum_spec_edge_target_must_exist() -> None:
    payload = _curriculum_spec()
    payload["edges"][0]["target"] = "missing-node"
    result = validate_structural("curriculum_spec", payload)
    assert not result.ok
    assert any(err.code == "EDGE_TARGET_NOT_FOUND" for err in result.errors)


def test_learner_timeline_valid_passes() -> None:
    result = validate_structural("learner_timeline", _learner_timeline())
    assert result.ok
    assert not result.errors


def test_learner_timeline_correction_requires_target_event_id() -> None:
    payload = _learner_timeline()
    payload["events"][0] = {
        "event_id": "evt-c1",
        "sequence_no": 2,
        "timestamp": "2026-02-19T10:05:00Z",
        "learner_id": "u-1",
        "curriculum_id": "calc-101",
        "curriculum_version_at_event": 1,
        "event_type": "correction",
        "evidence": {"correction_type": "duplicate"},
    }
    result = validate_structural("learner_timeline", payload)
    assert not result.ok
    assert any("target_event_id" in err.message for err in result.errors)


def test_learner_timeline_rejects_raw_payload_over_8kb() -> None:
    payload = _learner_timeline()
    payload["events"][0]["evidence"]["raw"] = {"blob": "x" * 9000}
    result = validate_structural("learner_timeline", payload)
    assert not result.ok
    assert any(err.code == "EVENT_RAW_TOO_LARGE" for err in result.errors)


def test_learner_timeline_rejects_trace_basis_curriculum_mismatch() -> None:
    payload = _learner_timeline()
    payload["traces"][0]["view_basis"]["curriculum_version"] = 2
    result = validate_structural("learner_timeline", payload)
    assert not result.ok
    assert any(err.code == "TRACE_VIEW_BASIS_CURRICULUM_MISMATCH" for err in result.errors)


def test_decision_trace_valid_passes() -> None:
    result = validate_structural("decision_trace", _decision_trace())
    assert result.ok


def test_decision_trace_rejects_basis_curriculum_mismatch() -> None:
    payload = deepcopy(_decision_trace())
    payload["view_basis"]["curriculum_version"] = 9
    result = validate_structural("decision_trace", payload)
    assert not result.ok
    assert any(err.code == "TRACE_VIEW_BASIS_CURRICULUM_MISMATCH" for err in result.errors)

