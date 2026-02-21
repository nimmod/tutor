from __future__ import annotations

import pytest

from app.canonical_io import (
    CurriculumImportError,
    export_curriculum_spec,
    parse_curriculum_spec_document,
    round_trip_normalized_curriculum_spec,
    validate_and_normalize_curriculum_spec,
)


def _spec_v1() -> dict[str, object]:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [
            {"id": "limit-intuition", "kind": "knowledge", "label": "Limit intuition"},
            {"id": "ex-limit-intuition", "kind": "exercise", "label": "Practice limits"},
        ],
        "edges": [
            {
                "id": "e1",
                "relation": "assessed_by",
                "source": "limit-intuition",
                "target": "ex-limit-intuition",
            },
            {
                "id": "e2",
                "relation": "practices",
                "source": "ex-limit-intuition",
                "target": "limit-intuition",
            },
        ],
    }


def _spec_v2() -> dict[str, object]:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 2,
        "name": "Calculus",
        "lineage": {
            "from_curriculum_version": 1,
            "mappings": [
                {"type": "unchanged", "from": "limit-intuition", "to": ["limit-intuition"]},
                {"type": "retired", "from": "ex-limit-intuition", "to": []},
            ],
        },
        "nodes": [
            {"id": "limit-intuition", "kind": "knowledge", "label": "Limit intuition"},
        ],
        "edges": [],
    }


def test_round_trip_normalized_curriculum_spec_json_and_yaml() -> None:
    spec = _spec_v1()
    assert round_trip_normalized_curriculum_spec(spec, document_format="json") is True
    assert round_trip_normalized_curriculum_spec(spec, document_format="yaml") is True


def test_validate_and_normalize_requires_prior_for_version_gt_one() -> None:
    with pytest.raises(CurriculumImportError) as exc:
        validate_and_normalize_curriculum_spec(_spec_v2(), prior_spec=None)

    assert exc.value.stage == "semantic_validation"
    assert any(issue.code == "LINEAGE_PRIOR_SPEC_REQUIRED" for issue in exc.value.issues)


def test_validate_and_normalize_accepts_valid_lineage_with_prior() -> None:
    result = validate_and_normalize_curriculum_spec(_spec_v2(), prior_spec=_spec_v1())
    assert result.normalized_spec["curriculum_version"] == 2
    assert result.warnings == []


def test_parse_and_export_curriculum_spec_yaml_json() -> None:
    spec = _spec_v1()
    as_yaml = export_curriculum_spec(spec, document_format="yaml")
    parsed_yaml = parse_curriculum_spec_document(as_yaml, document_format="yaml")
    assert parsed_yaml["curriculum_id"] == "calc-101"

    as_json = export_curriculum_spec(spec, document_format="json")
    parsed_json = parse_curriculum_spec_document(as_json, document_format="json")
    assert parsed_json["curriculum_version"] == 1
