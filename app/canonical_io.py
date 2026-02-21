from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

import yaml

from app.canonical_schema_validation import ValidationIssue, validate_curriculum_semantic, validate_structural

DocumentFormat = Literal["json", "yaml"]

_CANONICAL_ID_KEYS = {"curriculum_id", "id", "source", "target", "from", "to"}


@dataclass(frozen=True, slots=True)
class CurriculumValidationResult:
    normalized_spec: dict[str, Any]
    warnings: list[ValidationIssue]


class CurriculumImportError(ValueError):
    def __init__(self, *, stage: str, issues: list[ValidationIssue]):
        super().__init__(f"curriculum import failed at stage={stage}")
        self.stage = stage
        self.issues = list(issues)


def parse_curriculum_spec_document(document: str, *, document_format: DocumentFormat) -> dict[str, Any]:
    if document_format == "json":
        parsed = json.loads(document)
    elif document_format == "yaml":
        parsed = yaml.safe_load(document)
    else:
        raise ValueError(f"Unsupported document format '{document_format}'")

    if not isinstance(parsed, dict):
        raise ValueError("CurriculumSpec document must parse to an object")
    return parsed


def validate_and_normalize_curriculum_spec(
    parsed_spec: dict[str, Any], *, prior_spec: dict[str, Any] | None = None
) -> CurriculumValidationResult:
    structural = validate_structural("curriculum_spec", parsed_spec)
    if structural.errors:
        raise CurriculumImportError(stage="structural_validation", issues=structural.errors)

    semantic_issues: list[ValidationIssue] = []
    semantic_warnings: list[ValidationIssue] = []
    semantic = validate_curriculum_semantic(parsed_spec, prior_spec=prior_spec)
    semantic_issues.extend(semantic.errors)
    semantic_warnings.extend(semantic.warnings)

    curriculum_version = parsed_spec.get("curriculum_version")
    if isinstance(curriculum_version, int) and curriculum_version > 1 and prior_spec is None:
        semantic_issues.append(
            ValidationIssue(
                code="LINEAGE_PRIOR_SPEC_REQUIRED",
                message=(
                    "Import requires prior curriculum spec for semantic lineage validation "
                    "when curriculum_version > 1"
                ),
                path="/lineage",
            )
        )
    if semantic_issues:
        raise CurriculumImportError(stage="semantic_validation", issues=semantic_issues)

    normalized = normalize_curriculum_spec(parsed_spec)
    return CurriculumValidationResult(normalized_spec=normalized, warnings=semantic_warnings)


def normalize_curriculum_spec(spec: dict[str, Any]) -> dict[str, Any]:
    normalized = _normalize_value(spec, parent_key=None)
    if not isinstance(normalized, dict):
        raise ValueError("normalize_curriculum_spec requires object payload")
    return normalized


def export_curriculum_spec(spec: dict[str, Any], *, document_format: DocumentFormat) -> str:
    normalized = normalize_curriculum_spec(spec)
    if document_format == "json":
        return json.dumps(normalized, indent=2, ensure_ascii=True) + "\n"
    if document_format == "yaml":
        return yaml.safe_dump(
            normalized,
            sort_keys=False,
            allow_unicode=False,
            default_flow_style=False,
        )
    raise ValueError(f"Unsupported document format '{document_format}'")


def round_trip_normalized_curriculum_spec(spec: dict[str, Any], *, document_format: DocumentFormat) -> bool:
    normalized = normalize_curriculum_spec(spec)
    exported = export_curriculum_spec(normalized, document_format=document_format)
    reparsed = parse_curriculum_spec_document(exported, document_format=document_format)
    return normalize_curriculum_spec(reparsed) == normalized


def _normalize_value(value: Any, *, parent_key: str | None) -> Any:
    if isinstance(value, dict):
        normalized_items: dict[str, Any] = {}
        for key in sorted(value):
            normalized_items[key] = _normalize_value(value[key], parent_key=key)
        return normalized_items
    if isinstance(value, list):
        return [_normalize_value(item, parent_key=parent_key) for item in value]
    if isinstance(value, str):
        trimmed = value.strip()
        if parent_key in _CANONICAL_ID_KEYS:
            return trimmed
        return value
    return value

