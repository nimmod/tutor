from __future__ import annotations

import pytest

from app.canonical_runtime import RuntimeContractError
from app.runtime_arbitration import arbitrate_navigator_selection, generate_legal_candidates


def _spec() -> dict:
    return {
        "nodes": [
            {"id": "intro", "kind": "knowledge"},
            {"id": "core", "kind": "knowledge"},
            {"id": "practice-1", "kind": "exercise"},
            {"id": "milestone-1", "kind": "milestone"},
        ],
        "edges": [
            {"relation": "requires", "source": "intro", "target": "core"},
            {"relation": "requires", "source": "core", "target": "practice-1"},
        ],
    }


def _learner_view(*, intro: float = 0.0, core: float = 0.0, practice: float = 0.0) -> dict:
    return {
        "nodes": {
            "intro": {"mastery": intro, "confidence": 0.7, "forgetting_risk": 0.1, "interest": 0.4},
            "core": {"mastery": core, "confidence": 0.5, "forgetting_risk": 0.2, "interest": 0.6},
            "practice-1": {
                "mastery": practice,
                "confidence": 0.4,
                "forgetting_risk": 0.3,
                "interest": 0.7,
            },
        }
    }


def test_generate_legal_candidates_filters_blocked_nodes() -> None:
    legal = generate_legal_candidates(_spec(), _learner_view(intro=0.69, core=0.0))
    assert legal == ["intro"]


def test_arbitrate_accepts_agent_selection_when_legal() -> None:
    result = arbitrate_navigator_selection(
        spec=_spec(),
        learner_view=_learner_view(intro=0.9, core=0.8, practice=0.0),
        navigator_response={
            "status": "ok",
            "payload": {
                "candidates": [
                    {"node_id": "practice-1", "confidence": 0.9, "rationale": "Learner asked to practice"}
                ]
            },
        },
    )
    assert result["selection_source"] == "agent"
    assert result["selected_node"] == "practice-1"
    assert result["agent_selection"]["accepted"] is True


def test_arbitrate_uses_fallback_on_timeout() -> None:
    result = arbitrate_navigator_selection(
        spec=_spec(),
        learner_view=_learner_view(intro=0.9, core=0.8, practice=0.0),
        navigator_response={"status": "timeout", "payload": {}},
    )
    assert result["selection_source"] == "deterministic_fallback"
    assert result["selected_node"] == result["fallback_selected_node"]
    assert result["agent_selection"]["rejection_reason"] == "timeout"
    assert result["fallback_policy"]["admission_tag"] == "replay_integrity"


def test_arbitrate_uses_fallback_on_abstain() -> None:
    result = arbitrate_navigator_selection(
        spec=_spec(),
        learner_view=_learner_view(intro=0.9, core=0.8, practice=0.0),
        navigator_response={"status": "abstain", "payload": {}},
    )
    assert result["selection_source"] == "deterministic_fallback"
    assert result["selected_node"] in result["legal_candidates"]
    assert result["agent_selection"]["rejection_reason"] == "abstain"


def test_arbitrate_uses_fallback_on_invalid_output() -> None:
    result = arbitrate_navigator_selection(
        spec=_spec(),
        learner_view=_learner_view(intro=0.9, core=0.8, practice=0.0),
        navigator_response={"status": "invalid_output", "payload": {}},
    )
    assert result["selection_source"] == "deterministic_fallback"
    assert result["selected_node"] in result["legal_candidates"]
    assert result["agent_selection"]["rejection_reason"] == "invalid_output"


def test_arbitrate_uses_fallback_on_missing_candidate_for_ok_status() -> None:
    result = arbitrate_navigator_selection(
        spec=_spec(),
        learner_view=_learner_view(intro=0.9, core=0.8, practice=0.0),
        navigator_response={"status": "ok", "payload": {"candidates": []}},
    )
    assert result["selection_source"] == "deterministic_fallback"
    assert result["selected_node"] in result["legal_candidates"]
    assert result["agent_selection"]["rejection_reason"] == "missing_candidate"


def test_arbitrate_uses_fallback_on_illegal_agent_candidate() -> None:
    result = arbitrate_navigator_selection(
        spec=_spec(),
        learner_view=_learner_view(intro=0.69, core=0.0, practice=0.0),
        navigator_response={
            "status": "ok",
            "payload": {"candidates": [{"node_id": "core", "confidence": 0.8}]},
        },
    )
    assert result["selection_source"] == "deterministic_fallback"
    assert result["selected_node"] == "intro"
    assert result["agent_selection"]["rejection_reason"] == "candidate_not_legal"


def test_arbitrate_raises_when_no_legal_move() -> None:
    spec = {"nodes": [{"id": "m", "kind": "milestone"}], "edges": []}
    with pytest.raises(RuntimeContractError, match="NO_LEGAL_MOVE"):
        arbitrate_navigator_selection(
            spec=spec,
            learner_view={"nodes": {}},
            navigator_response=None,
        )
