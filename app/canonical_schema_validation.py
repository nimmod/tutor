from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator, FormatChecker

DocumentType = Literal["curriculum_spec", "learner_timeline", "learner_view", "decision_trace"]

SCHEMA_FILES: dict[DocumentType, str] = {
    "curriculum_spec": "curriculum_spec.schema.json",
    "learner_timeline": "learner_timeline.schema.json",
    "learner_view": "learner_view.schema.json",
    "decision_trace": "decision_trace.schema.json",
}

ROOT_DIR = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT_DIR / "schema"
_FORMAT_CHECKER = FormatChecker()
_KIND_ANY = "*"

_RELATION_ALGEBRA: dict[str, tuple[set[str], set[str]]] = {
    "requires": ({"knowledge", "skill"}, {"knowledge", "skill"}),
    "assessed_by": ({"knowledge", "skill"}, {"exercise"}),
    "practices": ({"exercise"}, {"knowledge", "skill"}),
    "comprises": ({"milestone"}, {"knowledge", "skill"}),
    "supports": ({_KIND_ANY}, {_KIND_ANY}),
}


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str
    path: str


@dataclass(frozen=True, slots=True)
class ValidationResult:
    errors: list[ValidationIssue]
    warnings: list[ValidationIssue]

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_structural(document_type: DocumentType, payload: dict[str, Any]) -> ValidationResult:
    validator = _schema_validator(document_type)
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    for err in sorted(validator.iter_errors(payload), key=lambda e: (list(e.path), e.message)):
        errors.append(
            ValidationIssue(
                code="SCHEMA_VALIDATION_ERROR",
                message=err.message,
                path=_json_path(err.path),
            )
        )

    if document_type == "curriculum_spec":
        errors.extend(_validate_curriculum_refs(payload))
    elif document_type == "learner_timeline":
        timeline_errors, timeline_warnings = _validate_timeline_integrity(payload)
        errors.extend(timeline_errors)
        warnings.extend(timeline_warnings)
    elif document_type == "decision_trace":
        errors.extend(_validate_trace_basis(payload, max_event_sequence_no=None))

    return ValidationResult(errors=errors, warnings=warnings)


def validate_curriculum_semantic(
    payload: dict[str, Any], *, prior_spec: dict[str, Any] | None = None
) -> ValidationResult:
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    nodes = payload.get("nodes")
    edges = payload.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return ValidationResult(errors=errors, warnings=warnings)

    node_kind_by_id: dict[str, str] = {}
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        kind = node.get("kind")
        if isinstance(node_id, str) and isinstance(kind, str):
            node_kind_by_id[node_id] = kind

    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            continue
        relation = edge.get("relation")
        src = edge.get("source")
        tgt = edge.get("target")
        if not isinstance(relation, str) or not isinstance(src, str) or not isinstance(tgt, str):
            continue
        allowed = _RELATION_ALGEBRA.get(relation)
        if not allowed:
            continue
        src_kind = node_kind_by_id.get(src)
        tgt_kind = node_kind_by_id.get(tgt)
        if src_kind is None or tgt_kind is None:
            continue
        allowed_src, allowed_tgt = allowed
        src_ok = _KIND_ANY in allowed_src or src_kind in allowed_src
        tgt_ok = _KIND_ANY in allowed_tgt or tgt_kind in allowed_tgt
        if not (src_ok and tgt_ok):
            errors.append(
                ValidationIssue(
                    code="RELATION_ALGEBRA_VIOLATION",
                    message=(
                        f"Edge relation '{relation}' does not allow "
                        f"({src_kind} -> {tgt_kind}) kind pairing"
                    ),
                    path=f"/edges/{idx}",
                )
            )

    errors.extend(_validate_acyclic_subgraph(edges, relation="requires", code="REQUIRES_CYCLE"))
    errors.extend(_validate_acyclic_subgraph(edges, relation="comprises", code="COMPRISES_CYCLE"))

    comprises_sources = {
        edge.get("source")
        for edge in edges
        if isinstance(edge, dict) and edge.get("relation") == "comprises" and isinstance(edge.get("source"), str)
    }
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        kind = node.get("kind")
        if kind == "milestone" and isinstance(node_id, str) and node_id not in comprises_sources:
            errors.append(
                ValidationIssue(
                    code="MILESTONE_WITHOUT_COMPRISES",
                    message="Milestone nodes must have at least one comprises edge",
                    path=f"/nodes/{idx}",
                )
            )

    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        kind = node.get("kind")
        if kind != "exercise" or not isinstance(node_id, str):
            continue
        has_link = False
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            relation = edge.get("relation")
            src = edge.get("source")
            tgt = edge.get("target")
            if relation == "assessed_by" and tgt == node_id:
                has_link = True
                break
            if relation == "practices" and src == node_id:
                has_link = True
                break
        if not has_link:
            errors.append(
                ValidationIssue(
                    code="EXERCISE_WITHOUT_PEDAGOGICAL_EDGE",
                    message="Exercise nodes must have at least one assessed_by or practices edge",
                    path=f"/nodes/{idx}",
                )
            )

    edge_index = [edge if isinstance(edge, dict) else {} for edge in edges]
    for idx, edge in enumerate(edge_index):
        if edge.get("relation") != "assessed_by":
            continue
        assessed_node = edge.get("source")
        exercise_node = edge.get("target")
        if not isinstance(assessed_node, str) or not isinstance(exercise_node, str):
            continue
        has_pedagogical_link = False
        for peer in edge_index:
            relation = peer.get("relation")
            src = peer.get("source")
            tgt = peer.get("target")
            if src == exercise_node and tgt == assessed_node and relation in {"practices", "supports"}:
                has_pedagogical_link = True
                break
        if not has_pedagogical_link:
            warnings.append(
                ValidationIssue(
                    code="PEDAGOGY_WEAK_LINK",
                    message=(
                        "assessed_by edge has no matching practices/supports linkage "
                        "from the exercise to the same target node"
                    ),
                    path=f"/edges/{idx}",
                )
            )

    if prior_spec is not None:
        lineage_result = validate_lineage_semantic(payload, prior_spec=prior_spec)
        errors.extend(lineage_result.errors)
        warnings.extend(lineage_result.warnings)

    return ValidationResult(errors=errors, warnings=warnings)


def validate_lineage_semantic(
    current_spec: dict[str, Any], *, prior_spec: dict[str, Any]
) -> ValidationResult:
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    current_version = current_spec.get("curriculum_version")
    prior_version = prior_spec.get("curriculum_version")
    if not isinstance(current_version, int) or not isinstance(prior_version, int):
        return ValidationResult(errors=errors, warnings=warnings)

    if current_version <= 1:
        return ValidationResult(errors=errors, warnings=warnings)

    lineage = current_spec.get("lineage")
    if not isinstance(lineage, dict):
        return ValidationResult(errors=errors, warnings=warnings)

    from_version = lineage.get("from_curriculum_version")
    if isinstance(from_version, int) and from_version != current_version - 1:
        errors.append(
            ValidationIssue(
                code="LINEAGE_NON_ADJACENT_HOP",
                message="lineage.from_curriculum_version must equal curriculum_version - 1",
                path="/lineage/from_curriculum_version",
            )
        )
    if isinstance(from_version, int) and from_version != prior_version:
        errors.append(
            ValidationIssue(
                code="LINEAGE_PRIOR_VERSION_MISMATCH",
                message="lineage.from_curriculum_version must match provided prior spec version",
                path="/lineage/from_curriculum_version",
            )
        )

    prior_nodes = prior_spec.get("nodes")
    current_nodes = current_spec.get("nodes")
    mappings = lineage.get("mappings")
    if not isinstance(prior_nodes, list) or not isinstance(current_nodes, list) or not isinstance(mappings, list):
        return ValidationResult(errors=errors, warnings=warnings)

    prior_ids = {
        node.get("id")
        for node in prior_nodes
        if isinstance(node, dict) and isinstance(node.get("id"), str) and node.get("id")
    }
    current_ids = {
        node.get("id")
        for node in current_nodes
        if isinstance(node, dict) and isinstance(node.get("id"), str) and node.get("id")
    }

    mapped_from: dict[str, int] = {}

    for idx, mapping in enumerate(mappings):
        if not isinstance(mapping, dict):
            continue
        mtype = mapping.get("type")
        if not isinstance(mtype, str):
            continue

        from_ids, from_path = _mapping_from_ids(mapping)
        to_ids, to_path = _mapping_to_ids(mapping)

        if from_ids is None:
            errors.append(
                ValidationIssue(
                    code="LINEAGE_INVALID_MAPPING_FROM",
                    message="Mapping 'from' field is invalid for mapping type",
                    path=f"/lineage/mappings/{idx}{from_path}",
                )
            )
            continue
        if to_ids is None:
            errors.append(
                ValidationIssue(
                    code="LINEAGE_INVALID_MAPPING_TO",
                    message="Mapping 'to' field is invalid for mapping type",
                    path=f"/lineage/mappings/{idx}{to_path}",
                )
            )
            continue

        for from_id in from_ids:
            if from_id not in prior_ids:
                errors.append(
                    ValidationIssue(
                        code="LINEAGE_FROM_NODE_NOT_IN_PRIOR",
                        message=f"Mapping source node '{from_id}' does not exist in prior spec",
                        path=f"/lineage/mappings/{idx}/from",
                    )
                )
            prev_idx = mapped_from.get(from_id)
            if prev_idx is not None:
                errors.append(
                    ValidationIssue(
                        code="LINEAGE_DUPLICATE_FROM_MAPPING",
                        message=f"Prior node '{from_id}' is mapped more than once",
                        path=f"/lineage/mappings/{idx}/from",
                    )
                )
            else:
                mapped_from[from_id] = idx

        if mtype == "unchanged":
            if len(from_ids) != 1 or len(to_ids) != 1 or from_ids[0] != to_ids[0]:
                errors.append(
                    ValidationIssue(
                        code="LINEAGE_UNCHANGED_ID_MUST_MATCH",
                        message="unchanged mapping must preserve identical node id",
                        path=f"/lineage/mappings/{idx}",
                    )
                )

        for to_id in to_ids:
            if to_id not in current_ids:
                errors.append(
                    ValidationIssue(
                        code="LINEAGE_TO_NODE_NOT_IN_CURRENT",
                        message=f"Mapping target node '{to_id}' does not exist in current spec",
                        path=f"/lineage/mappings/{idx}/to",
                    )
                )

        if mtype == "retired" and to_ids:
            errors.append(
                ValidationIssue(
                    code="LINEAGE_RETIRED_MUST_HAVE_EMPTY_TO",
                    message="retired mapping must have an empty 'to' list",
                    path=f"/lineage/mappings/{idx}/to",
                )
            )

    # Completeness: every prior node must resolve via explicit mapping or implicit unchanged carry-forward.
    for prior_id in sorted(prior_ids):
        if prior_id in mapped_from:
            continue
        if prior_id in current_ids:
            continue  # implicit unchanged-id carry-forward
        errors.append(
            ValidationIssue(
                code="LINEAGE_MISSING_PRIOR_NODE_RESOLUTION",
                message=(
                    f"Prior node '{prior_id}' is neither explicitly mapped nor implicitly unchanged. "
                    "Use an explicit retired mapping for intentional removal."
                ),
                path="/lineage/mappings",
            )
        )

    return ValidationResult(errors=errors, warnings=warnings)


@lru_cache(maxsize=None)
def _schema_validator(document_type: DocumentType) -> Draft202012Validator:
    schema_name = SCHEMA_FILES[document_type]
    schema_path = SCHEMA_DIR / schema_name
    with schema_path.open("r", encoding="utf-8") as f:
        schema = json.load(f)
    return Draft202012Validator(schema, format_checker=_FORMAT_CHECKER)


def _json_path(path_parts: Any) -> str:
    parts = [str(part) for part in path_parts]
    return "/" + "/".join(parts) if parts else "/"


def _mapping_from_ids(mapping: dict[str, Any]) -> tuple[list[str] | None, str]:
    mtype = mapping.get("type")
    raw = mapping.get("from")
    if mtype == "merge":
        if not isinstance(raw, list) or not raw:
            return None, "/from"
        ids = [item for item in raw if isinstance(item, str) and item]
        return (ids if len(ids) == len(raw) else None), "/from"
    if isinstance(raw, str) and raw:
        return [raw], "/from"
    return None, "/from"


def _mapping_to_ids(mapping: dict[str, Any]) -> tuple[list[str] | None, str]:
    mtype = mapping.get("type")
    raw = mapping.get("to")
    if mtype == "merge":
        if isinstance(raw, str) and raw:
            return [raw], "/to"
        return None, "/to"
    if mtype == "retired":
        if isinstance(raw, list):
            ids = [item for item in raw if isinstance(item, str) and item]
            # retired may be [] only
            if ids:
                return ids, "/to"
            return [], "/to"
        return None, "/to"
    if isinstance(raw, list) and raw:
        ids = [item for item in raw if isinstance(item, str) and item]
        return (ids if len(ids) == len(raw) else None), "/to"
    return None, "/to"


def _duplicate_positions(items: list[Any], key_name: str) -> dict[str, list[int]]:
    seen: dict[str, list[int]] = {}
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        raw = item.get(key_name)
        if not isinstance(raw, str):
            continue
        seen.setdefault(raw, []).append(idx)
    return {key: positions for key, positions in seen.items() if len(positions) > 1}


def _validate_curriculum_refs(payload: dict[str, Any]) -> list[ValidationIssue]:
    errors: list[ValidationIssue] = []
    nodes = payload.get("nodes")
    edges = payload.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return errors

    node_dupes = _duplicate_positions(nodes, "id")
    for node_id, positions in sorted(node_dupes.items()):
        for pos in positions[1:]:
            errors.append(
                ValidationIssue(
                    code="DUPLICATE_NODE_ID",
                    message=f"Duplicate node id '{node_id}'",
                    path=f"/nodes/{pos}/id",
                )
            )

    edge_dupes = _duplicate_positions(edges, "id")
    for edge_id, positions in sorted(edge_dupes.items()):
        for pos in positions[1:]:
            errors.append(
                ValidationIssue(
                    code="DUPLICATE_EDGE_ID",
                    message=f"Duplicate edge id '{edge_id}'",
                    path=f"/edges/{pos}/id",
                )
            )

    node_ids = {
        node["id"]
        for node in nodes
        if isinstance(node, dict) and isinstance(node.get("id"), str) and node.get("id")
    }
    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            continue
        src = edge.get("source")
        tgt = edge.get("target")
        if isinstance(src, str) and src not in node_ids:
            errors.append(
                ValidationIssue(
                    code="EDGE_SOURCE_NOT_FOUND",
                    message=f"Edge source '{src}' does not reference an existing node id",
                    path=f"/edges/{idx}/source",
                )
            )
        if isinstance(tgt, str) and tgt not in node_ids:
            errors.append(
                ValidationIssue(
                    code="EDGE_TARGET_NOT_FOUND",
                    message=f"Edge target '{tgt}' does not reference an existing node id",
                    path=f"/edges/{idx}/target",
                )
            )
    return errors


def _validate_acyclic_subgraph(
    edges: list[Any], *, relation: str, code: str
) -> list[ValidationIssue]:
    adjacency: dict[str, list[str]] = {}
    relation_edge_index: dict[tuple[str, str], int] = {}
    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            continue
        if edge.get("relation") != relation:
            continue
        src = edge.get("source")
        tgt = edge.get("target")
        if not isinstance(src, str) or not isinstance(tgt, str):
            continue
        adjacency.setdefault(src, []).append(tgt)
        relation_edge_index[(src, tgt)] = idx
    for node in adjacency:
        adjacency[node].sort()

    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []

    def _dfs(node: str) -> tuple[str, str] | None:
        visiting.add(node)
        stack.append(node)
        for nxt in adjacency.get(node, []):
            if nxt in visiting:
                return node, nxt
            if nxt in visited:
                continue
            cycle = _dfs(nxt)
            if cycle is not None:
                return cycle
        visiting.remove(node)
        visited.add(node)
        stack.pop()
        return None

    cycle_edge: tuple[str, str] | None = None
    for node in sorted(adjacency):
        if node in visited:
            continue
        cycle_edge = _dfs(node)
        if cycle_edge is not None:
            break
    if cycle_edge is None:
        return []

    src, tgt = cycle_edge
    idx = relation_edge_index.get((src, tgt), 0)
    return [
        ValidationIssue(
            code=code,
            message=f"{relation} subgraph must be acyclic",
            path=f"/edges/{idx}",
        )
    ]


def _validate_trace_basis(
    trace: dict[str, Any], *, max_event_sequence_no: int | None
) -> list[ValidationIssue]:
    errors: list[ValidationIssue] = []
    if not isinstance(trace, dict):
        return errors

    curriculum_version = trace.get("curriculum_version")
    view_basis = trace.get("view_basis")
    if not isinstance(view_basis, dict):
        return errors

    basis_curriculum_version = view_basis.get("curriculum_version")
    if isinstance(curriculum_version, int) and isinstance(basis_curriculum_version, int):
        if curriculum_version != basis_curriculum_version:
            errors.append(
                ValidationIssue(
                    code="TRACE_VIEW_BASIS_CURRICULUM_MISMATCH",
                    message="view_basis.curriculum_version must equal trace curriculum_version",
                    path="/view_basis/curriculum_version",
                )
            )

    if max_event_sequence_no is not None:
        basis_last_sequence = view_basis.get("last_event_sequence_no")
        if isinstance(basis_last_sequence, int) and basis_last_sequence > max_event_sequence_no:
            errors.append(
                ValidationIssue(
                    code="TRACE_VIEW_BASIS_SEQUENCE_OUT_OF_RANGE",
                    message="view_basis.last_event_sequence_no cannot exceed committed event sequence max",
                    path="/view_basis/last_event_sequence_no",
                )
            )

    return errors


def _validate_timeline_integrity(
    payload: dict[str, Any],
) -> tuple[list[ValidationIssue], list[ValidationIssue]]:
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    learner_id = payload.get("learner_id")
    curriculum_id = payload.get("curriculum_id")
    events = payload.get("events")
    traces = payload.get("traces")
    if not isinstance(events, list) or not isinstance(traces, list):
        return errors, warnings

    event_dupes = _duplicate_positions(events, "event_id")
    for event_id, positions in sorted(event_dupes.items()):
        for pos in positions[1:]:
            errors.append(
                ValidationIssue(
                    code="DUPLICATE_EVENT_ID",
                    message=f"Duplicate event id '{event_id}'",
                    path=f"/events/{pos}/event_id",
                )
            )

    sequence_seen: dict[int, int] = {}
    max_sequence_no = 0
    for idx, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        sequence_no = event.get("sequence_no")
        if isinstance(sequence_no, int):
            max_sequence_no = max(max_sequence_no, sequence_no)
            if sequence_no in sequence_seen:
                errors.append(
                    ValidationIssue(
                        code="DUPLICATE_SEQUENCE_NO",
                        message=f"Duplicate sequence_no '{sequence_no}' in timeline",
                        path=f"/events/{idx}/sequence_no",
                    )
                )
            else:
                sequence_seen[sequence_no] = idx

        if isinstance(learner_id, str) and event.get("learner_id") != learner_id:
            errors.append(
                ValidationIssue(
                    code="EVENT_LEARNER_ID_MISMATCH",
                    message="Event learner_id must match owning LearnerTimeline learner_id",
                    path=f"/events/{idx}/learner_id",
                )
            )
        if isinstance(curriculum_id, str) and event.get("curriculum_id") != curriculum_id:
            errors.append(
                ValidationIssue(
                    code="EVENT_CURRICULUM_ID_MISMATCH",
                    message="Event curriculum_id must match owning LearnerTimeline curriculum_id",
                    path=f"/events/{idx}/curriculum_id",
                )
            )

        evidence = event.get("evidence")
        if isinstance(evidence, dict) and "raw" in evidence:
            try:
                raw_size = len(json.dumps(evidence["raw"], separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
            except (TypeError, ValueError):
                raw_size = 0
            if raw_size > 8192:
                errors.append(
                    ValidationIssue(
                        code="EVENT_RAW_TOO_LARGE",
                        message="Event evidence.raw payload exceeds 8KB",
                        path=f"/events/{idx}/evidence/raw",
                    )
                )

    trace_dupes = _duplicate_positions(traces, "trace_id")
    for trace_id, positions in sorted(trace_dupes.items()):
        for pos in positions[1:]:
            errors.append(
                ValidationIssue(
                    code="DUPLICATE_TRACE_ID",
                    message=f"Duplicate trace id '{trace_id}'",
                    path=f"/traces/{pos}/trace_id",
                )
            )

    for idx, trace in enumerate(traces):
        if not isinstance(trace, dict):
            continue

        if isinstance(learner_id, str) and trace.get("learner_id") != learner_id:
            errors.append(
                ValidationIssue(
                    code="TRACE_LEARNER_ID_MISMATCH",
                    message="Trace learner_id must match owning LearnerTimeline learner_id",
                    path=f"/traces/{idx}/learner_id",
                )
            )
        if isinstance(curriculum_id, str) and trace.get("curriculum_id") != curriculum_id:
            errors.append(
                ValidationIssue(
                    code="TRACE_CURRICULUM_ID_MISMATCH",
                    message="Trace curriculum_id must match owning LearnerTimeline curriculum_id",
                    path=f"/traces/{idx}/curriculum_id",
                )
            )
        for issue in _validate_trace_basis(trace, max_event_sequence_no=max_sequence_no):
            errors.append(
                ValidationIssue(
                    code=issue.code,
                    message=issue.message,
                    path=f"/traces/{idx}{issue.path}",
                )
            )

    return errors, warnings
