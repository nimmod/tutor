from __future__ import annotations

from app.canonical_replay import replay_trace


def _spec() -> dict:
    return {
        "spec_version": "0.1.1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "name": "Calculus",
        "nodes": [
            {"id": "k1", "kind": "knowledge", "label": "Limits"},
            {"id": "s1", "kind": "skill", "label": "Compute limits"},
        ],
        "edges": [
            {"id": "e1", "relation": "requires", "source": "k1", "target": "s1"},
        ],
    }


def _events_with_prereq_mastered() -> list[dict]:
    return [
        {
            "event_id": "evt-1",
            "sequence_no": 1,
            "timestamp": "2026-02-20T10:00:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 1.0},
        },
        {
            "event_id": "evt-2",
            "sequence_no": 2,
            "timestamp": "2026-02-20T10:01:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 1.0},
        },
        {
            "event_id": "evt-3",
            "sequence_no": 3,
            "timestamp": "2026-02-20T10:02:00Z",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "curriculum_version_at_event": 1,
            "node_id": "k1",
            "event_type": "attempt",
            "evidence": {"score": 1.0},
        },
    ]


def _trace(*, chosen_node: str, permitted: bool, last_sequence: int, curriculum_version: int = 1) -> dict:
    return {
        "trace_id": "tr-1",
        "timestamp": "2026-02-20T10:03:00Z",
        "learner_id": "u-1",
        "curriculum_id": "calc-101",
        "curriculum_version": curriculum_version,
        "projection_version": "1.0.0",
        "projection_components": {"scoring_model_version": "1.0.1"},
        "view_basis": {
            "curriculum_version": curriculum_version,
            "last_event_sequence_no": last_sequence,
            "as_of": "2026-02-20T10:03:00Z",
        },
        "validation": {"target_node": chosen_node, "permitted": permitted},
        "resolution": {"chosen_node": chosen_node, "strategy": "direct"},
        "proposals": [],
    }


def _trace_with_navigator_extension(
    *,
    chosen_node: str,
    permitted: bool,
    last_sequence: int,
    selection_source: str,
    legal_candidates: list[str],
    ranked_candidates: list[str],
) -> dict:
    trace = _trace(chosen_node=chosen_node, permitted=permitted, last_sequence=last_sequence)
    trace["resolution"]["extensions"] = {
        "navigator": {
            "selected_node": chosen_node,
            "selection_source": selection_source,
            "legal_candidates": legal_candidates,
            "deterministic_ranked_candidates": [{"node_id": node_id, "score": 0.0} for node_id in ranked_candidates],
        }
    }
    return trace


def test_replay_strict_fails_on_version_scope_mismatch() -> None:
    spec = _spec()
    events = _events_with_prereq_mastered()
    trace = _trace(chosen_node="s1", permitted=True, last_sequence=99)
    result = replay_trace(spec=spec, lineage_chain=[], events=events, decision_trace=trace, mode="strict")
    assert result.status == "error"
    assert result.code == "version_scope_mismatch"
    assert result.deterministic_equivalence_asserted is False


def test_replay_audit_mode_warns_and_continues_on_scope_mismatch() -> None:
    spec = _spec()
    events = _events_with_prereq_mastered()
    trace = _trace(chosen_node="s1", permitted=True, last_sequence=99)
    result = replay_trace(spec=spec, lineage_chain=[], events=events, decision_trace=trace, mode="audit")
    assert result.status == "ok"
    assert result.deterministic_equivalence_asserted is False
    assert any(diag.code == "version_scope_mismatch" for diag in result.diagnostics)
    assert result.reconstructed_view is not None


def test_replay_legality_revalidation_reports_blocked_selection() -> None:
    spec = _spec()
    # no events -> prerequisite k1 is not mastered, so s1 should be blocked
    events: list[dict] = []
    trace = _trace(chosen_node="s1", permitted=True, last_sequence=0)
    result = replay_trace(spec=spec, lineage_chain=[], events=events, decision_trace=trace, mode="strict")
    assert result.status == "ok"
    assert result.legality_ok is False
    assert any(diag.code == "LEGALITY_REVALIDATION_MISMATCH" for diag in result.diagnostics)


def test_replay_legality_revalidation_passes_for_legal_selection() -> None:
    spec = _spec()
    events = _events_with_prereq_mastered()
    trace = _trace(chosen_node="s1", permitted=True, last_sequence=3)
    result = replay_trace(spec=spec, lineage_chain=[], events=events, decision_trace=trace, mode="strict")
    assert result.status == "ok"
    assert result.legality_ok is True
    assert result.deterministic_equivalence_asserted is True


def test_replay_revalidates_recorded_navigator_fallback_selection() -> None:
    spec = _spec()
    events = _events_with_prereq_mastered()
    # Reconstructed deterministic top candidate should be k1, so fallback to s1 should mismatch.
    trace = _trace_with_navigator_extension(
        chosen_node="s1",
        permitted=True,
        last_sequence=3,
        selection_source="deterministic_fallback",
        legal_candidates=["k1", "s1"],
        ranked_candidates=["s1", "k1"],
    )
    result = replay_trace(spec=spec, lineage_chain=[], events=events, decision_trace=trace, mode="strict")
    assert result.status == "ok"
    assert any(diag.code == "FALLBACK_SELECTION_MISMATCH" for diag in result.diagnostics)


def test_replay_revalidates_recorded_navigator_agent_selection_legality() -> None:
    spec = _spec()
    events = _events_with_prereq_mastered()
    trace = _trace_with_navigator_extension(
        chosen_node="s1",
        permitted=True,
        last_sequence=3,
        selection_source="agent",
        legal_candidates=["k1", "s1"],
        ranked_candidates=["k1", "s1"],
    )
    result = replay_trace(spec=spec, lineage_chain=[], events=events, decision_trace=trace, mode="strict")
    assert result.status == "ok"
    assert result.legality_ok is True
    assert not any(diag.code == "AGENT_SELECTION_NOT_LEGAL" for diag in result.diagnostics)
