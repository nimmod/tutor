from __future__ import annotations

from copy import deepcopy

from app.canonical_schema_validation import validate_curriculum_semantic


def _curriculum_semantic_fixture() -> dict:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [
            {"id": "k1", "kind": "knowledge", "label": "Limits"},
            {"id": "s1", "kind": "skill", "label": "Compute limits"},
            {"id": "ex1", "kind": "exercise", "label": "Skill check"},
            {"id": "m1", "kind": "milestone", "label": "Unit complete"},
        ],
        "edges": [
            {"id": "e1", "relation": "requires", "source": "k1", "target": "s1"},
            {"id": "e2", "relation": "assessed_by", "source": "s1", "target": "ex1"},
            {"id": "e3", "relation": "practices", "source": "ex1", "target": "s1"},
            {"id": "e4", "relation": "comprises", "source": "m1", "target": "k1"},
            {"id": "e5", "relation": "comprises", "source": "m1", "target": "s1"},
        ],
    }


def test_valid_curriculum_semantics_pass() -> None:
    result = validate_curriculum_semantic(_curriculum_semantic_fixture())
    assert result.ok
    assert not result.warnings


def test_relation_algebra_violation_detected() -> None:
    payload = deepcopy(_curriculum_semantic_fixture())
    payload["edges"][1] = {
        "id": "e2",
        "relation": "assessed_by",
        "source": "ex1",
        "target": "s1",
    }
    result = validate_curriculum_semantic(payload)
    assert not result.ok
    assert any(err.code == "RELATION_ALGEBRA_VIOLATION" for err in result.errors)


def test_requires_cycle_detected() -> None:
    payload = deepcopy(_curriculum_semantic_fixture())
    payload["edges"].append({"id": "e6", "relation": "requires", "source": "s1", "target": "k1"})
    result = validate_curriculum_semantic(payload)
    assert not result.ok
    assert any(err.code == "REQUIRES_CYCLE" for err in result.errors)


def test_comprises_cycle_detected() -> None:
    payload = deepcopy(_curriculum_semantic_fixture())
    payload["nodes"].append({"id": "m2", "kind": "milestone", "label": "Cycle node"})
    payload["edges"].append({"id": "e6", "relation": "comprises", "source": "m1", "target": "m2"})
    payload["edges"].append({"id": "e7", "relation": "comprises", "source": "m2", "target": "m1"})
    result = validate_curriculum_semantic(payload)
    assert not result.ok
    assert any(err.code == "COMPRISES_CYCLE" for err in result.errors)


def test_milestone_without_comprises_edge_fails() -> None:
    payload = deepcopy(_curriculum_semantic_fixture())
    payload["edges"] = [edge for edge in payload["edges"] if edge["relation"] != "comprises"]
    result = validate_curriculum_semantic(payload)
    assert not result.ok
    assert any(err.code == "MILESTONE_WITHOUT_COMPRISES" for err in result.errors)


def test_exercise_without_assessed_or_practices_fails() -> None:
    payload = deepcopy(_curriculum_semantic_fixture())
    payload["edges"] = [
        edge for edge in payload["edges"] if edge["relation"] not in {"assessed_by", "practices"}
    ]
    result = validate_curriculum_semantic(payload)
    assert not result.ok
    assert any(err.code == "EXERCISE_WITHOUT_PEDAGOGICAL_EDGE" for err in result.errors)


def test_assessed_by_without_practices_or_supports_warns() -> None:
    payload = deepcopy(_curriculum_semantic_fixture())
    payload["edges"] = [edge for edge in payload["edges"] if edge["relation"] != "practices"]
    result = validate_curriculum_semantic(payload)
    assert result.ok
    assert any(issue.code == "PEDAGOGY_WEAK_LINK" for issue in result.warnings)

