from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from app.canonical_projection import project
from app.runtime_arbitration import generate_legal_candidates, rank_legal_candidates

ReplayMode = Literal["strict", "audit"]


@dataclass(frozen=True, slots=True)
class ReplayDiagnostic:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class ReplayResult:
    status: Literal["ok", "error"]
    code: str | None = None
    deterministic_equivalence_asserted: bool = True
    legality_ok: bool | None = None
    reconstructed_view: dict[str, Any] | None = None
    diagnostics: list[ReplayDiagnostic] = field(default_factory=list)


def _extract_navigator_trace_block(decision_trace: dict[str, Any]) -> dict[str, Any] | None:
    resolution = decision_trace.get("resolution")
    if not isinstance(resolution, dict):
        return None
    extensions = resolution.get("extensions")
    if not isinstance(extensions, dict):
        return None
    for key in ("navigator", "navigator_arbitration"):
        candidate = extensions.get(key)
        if isinstance(candidate, dict):
            return candidate
    return None


def _nodes_from_ranked(ranked_candidates: Any) -> list[str] | None:
    if not isinstance(ranked_candidates, list):
        return None
    out: list[str] = []
    for item in ranked_candidates:
        if not isinstance(item, dict):
            return None
        node_id = item.get("node_id")
        if not isinstance(node_id, str):
            return None
        out.append(node_id)
    return out


def replay_trace(
    *,
    spec: dict[str, Any],
    lineage_chain: list[dict[str, Any]],
    events: list[dict[str, Any]],
    decision_trace: dict[str, Any],
    mode: ReplayMode = "strict",
) -> ReplayResult:
    if mode not in {"strict", "audit"}:
        raise ValueError("mode must be one of: strict, audit")

    diagnostics: list[ReplayDiagnostic] = []
    basis = decision_trace.get("view_basis") if isinstance(decision_trace, dict) else None
    if not isinstance(basis, dict):
        return ReplayResult(
            status="error",
            code="version_scope_mismatch",
            deterministic_equivalence_asserted=False,
            diagnostics=[
                ReplayDiagnostic(
                    code="version_scope_mismatch",
                    message="Decision trace missing required view_basis for replay reconstruction",
                )
            ],
        )

    trace_curriculum_version = decision_trace.get("curriculum_version")
    basis_curriculum_version = basis.get("curriculum_version")
    basis_last_sequence = basis.get("last_event_sequence_no")
    basis_as_of = basis.get("as_of")

    max_event_sequence = 0
    for event in events:
        if not isinstance(event, dict):
            continue
        seq = event.get("sequence_no")
        if isinstance(seq, int):
            max_event_sequence = max(max_event_sequence, seq)

    mismatch_reasons: list[str] = []
    spec_curriculum_version = spec.get("curriculum_version")
    if (
        isinstance(spec_curriculum_version, int)
        and isinstance(trace_curriculum_version, int)
        and spec_curriculum_version != trace_curriculum_version
    ):
        mismatch_reasons.append("trace curriculum_version does not match replay spec curriculum_version")
    if (
        isinstance(trace_curriculum_version, int)
        and isinstance(basis_curriculum_version, int)
        and trace_curriculum_version != basis_curriculum_version
    ):
        mismatch_reasons.append("view_basis.curriculum_version does not match trace curriculum_version")
    if isinstance(basis_last_sequence, int) and basis_last_sequence > max_event_sequence:
        mismatch_reasons.append("view_basis.last_event_sequence_no exceeds available event prefix")
    if not isinstance(basis_as_of, str):
        mismatch_reasons.append("view_basis.as_of is missing or invalid")

    if mismatch_reasons:
        diagnostics.append(
            ReplayDiagnostic(
                code="version_scope_mismatch",
                message="; ".join(mismatch_reasons),
            )
        )
        if mode == "strict":
            return ReplayResult(
                status="error",
                code="version_scope_mismatch",
                deterministic_equivalence_asserted=False,
                diagnostics=diagnostics,
            )

    safe_last_sequence = (
        int(basis_last_sequence)
        if isinstance(basis_last_sequence, int)
        else max_event_sequence
    )
    if safe_last_sequence > max_event_sequence:
        safe_last_sequence = max_event_sequence

    events_prefix = [
        event
        for event in events
        if isinstance(event, dict)
        and isinstance(event.get("sequence_no"), int)
        and int(event["sequence_no"]) <= safe_last_sequence
    ]

    projection_version = decision_trace.get("projection_version")
    scoring_model_version = None
    projection_components = decision_trace.get("projection_components")
    if isinstance(projection_components, dict):
        candidate = projection_components.get("scoring_model_version")
        if isinstance(candidate, str):
            scoring_model_version = candidate

    view = project(
        spec=spec,
        lineage_chain=lineage_chain,
        events=events_prefix,
        as_of=basis_as_of if isinstance(basis_as_of, str) else "1970-01-01T00:00:00Z",
        projection_version=projection_version if isinstance(projection_version, str) else "1.0.0",
        scoring_model_version=scoring_model_version if isinstance(scoring_model_version, str) else "1.0.1",
    )

    legality_ok = None
    chosen_node = None
    resolution = decision_trace.get("resolution")
    if isinstance(resolution, dict):
        candidate = resolution.get("chosen_node")
        if isinstance(candidate, str):
            chosen_node = candidate

    if isinstance(chosen_node, str):
        node_state = view.get("nodes", {}).get(chosen_node) if isinstance(view.get("nodes"), dict) else None
        if isinstance(node_state, dict):
            disposition = node_state.get("disposition")
            legality_ok = disposition != "blocked"
        else:
            legality_ok = False

        validation = decision_trace.get("validation")
        if isinstance(validation, dict):
            recorded_permitted = validation.get("permitted")
            if isinstance(recorded_permitted, bool) and recorded_permitted != legality_ok:
                diagnostics.append(
                    ReplayDiagnostic(
                        code="LEGALITY_REVALIDATION_MISMATCH",
                        message="Recorded validation.permitted differs from replay legality result",
                    )
                )

    navigator_trace = _extract_navigator_trace_block(decision_trace) if isinstance(decision_trace, dict) else None
    if isinstance(navigator_trace, dict):
        requested_node = navigator_trace.get("requested_node")
        resolved_requested = requested_node if isinstance(requested_node, str) else None
        replay_legal = generate_legal_candidates(spec, view, requested_node=resolved_requested)
        replay_ranked = rank_legal_candidates(replay_legal, view)
        replay_ranked_nodes = [item["node_id"] for item in replay_ranked]
        replay_fallback = replay_ranked_nodes[0] if replay_ranked_nodes else None

        recorded_legal = navigator_trace.get("legal_candidates")
        if isinstance(recorded_legal, list) and all(isinstance(item, str) for item in recorded_legal):
            if list(recorded_legal) != replay_legal:
                diagnostics.append(
                    ReplayDiagnostic(
                        code="LEGAL_CANDIDATE_SET_MISMATCH",
                        message="Recorded legal candidate set differs from replay reconstruction",
                    )
                )

        recorded_ranked_nodes = _nodes_from_ranked(navigator_trace.get("deterministic_ranked_candidates"))
        if isinstance(recorded_ranked_nodes, list):
            if recorded_ranked_nodes != replay_ranked_nodes[: len(recorded_ranked_nodes)]:
                diagnostics.append(
                    ReplayDiagnostic(
                        code="DETERMINISTIC_RANKING_MISMATCH",
                        message="Recorded deterministic ranking differs from replay reconstruction",
                    )
                )

        selected_node = navigator_trace.get("selected_node")
        if not isinstance(selected_node, str):
            selected_node = chosen_node if isinstance(chosen_node, str) else None
        if isinstance(selected_node, str):
            is_legal = selected_node in replay_legal
            legality_ok = is_legal if legality_ok is None else (legality_ok and is_legal)
            if not is_legal:
                diagnostics.append(
                    ReplayDiagnostic(
                        code="AGENT_SELECTION_NOT_LEGAL",
                        message="Recorded selected node is not in replay legal candidate set",
                    )
                )

            selection_source = navigator_trace.get("selection_source")
            if selection_source == "deterministic_fallback" and replay_fallback is not None:
                if selected_node != replay_fallback:
                    diagnostics.append(
                        ReplayDiagnostic(
                            code="FALLBACK_SELECTION_MISMATCH",
                            message="Recorded fallback selection does not match replay deterministic top candidate",
                        )
                    )

    return ReplayResult(
        status="ok",
        code=None,
        deterministic_equivalence_asserted=not mismatch_reasons,
        legality_ok=legality_ok,
        reconstructed_view=view,
        diagnostics=diagnostics,
    )
