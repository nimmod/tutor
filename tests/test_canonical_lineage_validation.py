from __future__ import annotations

from copy import deepcopy

from app.canonical_schema_validation import validate_curriculum_semantic, validate_lineage_semantic


def _spec_v1() -> dict:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [
            {"id": "a", "kind": "knowledge", "label": "A"},
            {"id": "b", "kind": "knowledge", "label": "B"},
            {"id": "c", "kind": "knowledge", "label": "C"},
        ],
        "edges": [],
    }


def _spec_v2() -> dict:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 2,
        "name": "Calculus",
        "nodes": [
            {"id": "a", "kind": "knowledge", "label": "A"},
            {"id": "b-core", "kind": "knowledge", "label": "B Core"},
            {"id": "b-adv", "kind": "knowledge", "label": "B Advanced"},
        ],
        "edges": [],
        "lineage": {
            "from_curriculum_version": 1,
            "mappings": [
                {"type": "split", "from": "b", "to": ["b-core", "b-adv"]},
                {"type": "retired", "from": "c", "to": []},
            ],
        },
    }


def test_lineage_valid_with_implicit_unchanged_and_retired() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    result = validate_lineage_semantic(current, prior_spec=prior)
    assert result.ok
    assert not result.errors


def test_lineage_must_be_adjacent_hop() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    current["lineage"]["from_curriculum_version"] = 0
    result = validate_lineage_semantic(current, prior_spec=prior)
    assert not result.ok
    assert any(err.code == "LINEAGE_NON_ADJACENT_HOP" for err in result.errors)


def test_lineage_prior_version_must_match_provided_prior_spec() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    prior["curriculum_version"] = 9
    result = validate_lineage_semantic(current, prior_spec=prior)
    assert not result.ok
    assert any(err.code == "LINEAGE_PRIOR_VERSION_MISMATCH" for err in result.errors)


def test_lineage_requires_explicit_retired_for_removed_node() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    current["lineage"]["mappings"] = [{"type": "split", "from": "b", "to": ["b-core", "b-adv"]}]
    result = validate_lineage_semantic(current, prior_spec=prior)
    assert not result.ok
    assert any(err.code == "LINEAGE_MISSING_PRIOR_NODE_RESOLUTION" for err in result.errors)


def test_lineage_rejects_mapping_from_unknown_prior_node() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    current["lineage"]["mappings"].append({"type": "rename", "from": "ghost", "to": ["ghost-v2"]})
    result = validate_lineage_semantic(current, prior_spec=prior)
    assert not result.ok
    assert any(err.code == "LINEAGE_FROM_NODE_NOT_IN_PRIOR" for err in result.errors)


def test_lineage_rejects_mapping_to_unknown_current_node() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    current["lineage"]["mappings"] = [{"type": "rename", "from": "b", "to": ["b-renamed"]}]
    result = validate_lineage_semantic(current, prior_spec=prior)
    assert not result.ok
    assert any(err.code == "LINEAGE_TO_NODE_NOT_IN_CURRENT" for err in result.errors)


def test_lineage_rejects_duplicate_mapping_of_same_prior_node() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    current["lineage"]["mappings"] = [
        {"type": "rename", "from": "b", "to": ["b-core"]},
        {"type": "split", "from": "b", "to": ["b-core", "b-adv"]},
        {"type": "retired", "from": "c", "to": []},
    ]
    result = validate_lineage_semantic(current, prior_spec=prior)
    assert not result.ok
    assert any(err.code == "LINEAGE_DUPLICATE_FROM_MAPPING" for err in result.errors)


def test_lineage_unchanged_mapping_must_preserve_id() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    current["lineage"]["mappings"] = [
        {"type": "unchanged", "from": "b", "to": ["b-core"]},
        {"type": "retired", "from": "c", "to": []},
    ]
    result = validate_lineage_semantic(current, prior_spec=prior)
    assert not result.ok
    assert any(err.code == "LINEAGE_UNCHANGED_ID_MUST_MATCH" for err in result.errors)


def test_semantic_validator_accepts_prior_spec_parameter() -> None:
    prior = _spec_v1()
    current = _spec_v2()
    current["edges"] = []
    result = validate_curriculum_semantic(current, prior_spec=prior)
    assert result.ok

