from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app import canonical_runtime
from app.canonical_runtime import (
    RuntimeContractError,
    annotate_stagnation_replan_trace,
    annotate_safety_retry_trace,
    commit_tutor_turn,
    extract_governance_latitude_signals,
    handle_bridge_execution_signal,
    map_bridge_planning_error_to_tutor_error,
    run_safety_rewrite_loop,
    validate_navigator_trace_extension,
    validate_agent_request_batch,
    validate_agent_request_envelope,
    validate_agent_response_envelope,
    validate_event_intents,
    validate_tutor_turn_response_contract,
)


def _view_basis() -> dict:
    return {
        "curriculum_version": 1,
        "last_event_sequence_no": 3,
        "as_of": "2026-02-20T10:00:00Z",
        "projection_version": "1.0.0",
        "scoring_model_version": "1.0.1",
    }


def _request_envelope() -> dict:
    return {
        "turn_id": "turn-1",
        "request_id": "req-1",
        "agent": "navigator",
        "issued_at": "2026-02-20T10:00:00Z",
        "learner_id": "u-1",
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "as_of": "2026-02-20T10:00:00Z",
        "view_basis": _view_basis(),
        "time_budget_ms": 500,
        "payload": {
            "learner_view": {"nodes": {}},
            "learner_input": "next",
            "max_candidates": 3,
        },
    }


def _response_envelope() -> dict:
    return {
        "turn_id": "turn-1",
        "request_id": "req-1",
        "agent": "navigator",
        "status": "ok",
        "completed_at": "2026-02-20T10:00:01Z",
        "latency_ms": 120,
        "payload": {
            "candidates": [
                {"node_id": "n-1", "confidence": 0.7, "rationale": "best-next"},
            ],
            "deterministic_ranked_candidates": [
                {"node_id": "n-1", "score": 0.7},
            ],
        },
        "trace_patch": {},
    }


def test_validate_event_intents_accepts_0_to_2_allowed_types() -> None:
    intents = [
        {"event_type": "attempt", "node_id": "n-1", "evidence": {"score": 0.8}},
        {"event_type": "reflection", "node_id": "n-1", "evidence": {"raw": {"self_score": 0.7}}},
    ]
    parsed = validate_event_intents(intents)
    assert len(parsed) == 2


def test_validate_event_intents_rejects_more_than_two() -> None:
    with pytest.raises(RuntimeContractError, match="EVENT_INTENTS_TOO_MANY"):
        validate_event_intents(
            [
                {"event_type": "attempt", "node_id": "n"},
                {"event_type": "hint", "node_id": "n"},
                {"event_type": "skip", "node_id": "n"},
            ]
        )


def test_validate_tutor_turn_response_requires_explicit_action_in_options() -> None:
    with pytest.raises(RuntimeContractError, match="EXPLICIT_NEXT_ACTION_NOT_IN_OPTIONS"):
        validate_tutor_turn_response_contract(
            {
                "mode": "learn",
                "selected_node": "n-1",
                "learner_message": ["hello"],
                "explicit_next_action": "do-x",
                "options": ["do-y"],
            }
        )


def test_validate_agent_request_envelope_enforces_as_of_and_view_basis() -> None:
    envelope = _request_envelope()
    envelope["view_basis"]["as_of"] = "2026-02-20T11:00:00Z"
    with pytest.raises(RuntimeContractError, match="AS_OF_MISMATCH"):
        validate_agent_request_envelope(envelope)


def test_validate_agent_request_envelope_rejects_invalid_agent_payload() -> None:
    envelope = _request_envelope()
    envelope["payload"] = {"learner_input": "next"}
    with pytest.raises(RuntimeContractError, match="payload.learner_view is required"):
        validate_agent_request_envelope(envelope)


def test_validate_agent_request_envelope_accepts_pedagogy_content_context() -> None:
    envelope = _request_envelope()
    envelope["agent"] = "pedagogy"
    envelope["payload"] = {
        "learner_view": {"nodes": {}},
        "selected_node": "n-1",
        "mode": "learn",
        "learner_input": "next",
        "cognitive_profile": "mixed",
        "content_context": {
            "content_unit_id": "content-1",
            "content_version": 2,
            "content_body": {"explanation_blocks": [{"id": "b1", "text": "x"}]},
            "content_source": "published",
        },
    }
    parsed = validate_agent_request_envelope(envelope)
    assert parsed["agent"] == "pedagogy"


def test_validate_agent_request_envelope_rejects_invalid_pedagogy_content_source() -> None:
    envelope = _request_envelope()
    envelope["agent"] = "pedagogy"
    envelope["payload"] = {
        "learner_view": {"nodes": {}},
        "selected_node": "n-1",
        "mode": "learn",
        "learner_input": "next",
        "cognitive_profile": "mixed",
        "content_context": {
            "content_unit_id": "content-1",
            "content_version": 2,
            "content_body": {"explanation_blocks": [{"id": "b1", "text": "x"}]},
            "content_source": "cross_language_fallback",
        },
    }
    with pytest.raises(RuntimeContractError, match="payload.content_context.content_source"):
        validate_agent_request_envelope(envelope)


def test_validate_agent_response_envelope_matches_request_identity() -> None:
    req = _request_envelope()
    res = _response_envelope()
    parsed = validate_agent_response_envelope(req, res)
    assert parsed["status"] == "ok"


def test_validate_agent_response_envelope_rejects_missing_trace_patch() -> None:
    req = _request_envelope()
    res = _response_envelope()
    res.pop("trace_patch")
    with pytest.raises(RuntimeContractError, match="trace_patch is required"):
        validate_agent_response_envelope(req, res)


def test_validate_agent_batch_requires_unique_request_id_per_turn_agent() -> None:
    env1 = _request_envelope()
    env2 = _request_envelope()
    with pytest.raises(RuntimeContractError, match="REQUEST_ID_NOT_UNIQUE"):
        validate_agent_request_batch(
            [env1, env2],
            turn_as_of="2026-02-20T10:00:00Z",
            expected_view_basis=_view_basis(),
        )


def test_validate_agent_batch_rejects_view_basis_mismatch() -> None:
    env = _request_envelope()
    bad_basis = _view_basis()
    bad_basis["last_event_sequence_no"] = 99
    with pytest.raises(RuntimeContractError, match="VIEW_BASIS_MISMATCH"):
        validate_agent_request_batch(
            [env],
            turn_as_of="2026-02-20T10:00:00Z",
            expected_view_basis=bad_basis,
        )


def test_validate_agent_batch_allows_new_request_id_for_deliberate_reinvocation() -> None:
    env1 = _request_envelope()
    env2 = _request_envelope()
    env2["request_id"] = "req-2"
    parsed = validate_agent_request_batch(
        [env1, env2],
        turn_as_of="2026-02-20T10:00:00Z",
        expected_view_basis=_view_basis(),
    )
    assert [item["request_id"] for item in parsed] == ["req-1", "req-2"]


def test_map_bridge_planning_error_to_runtime_error() -> None:
    mapped = map_bridge_planning_error_to_tutor_error(
        {
            "code": "invalid_goal_retired_or_unavailable",
            "message": "Goal node retired",
            "retryable": False,
        }
    )
    assert mapped["code"] == "goal_unavailable"
    assert mapped["retryable"] is False


@pytest.mark.parametrize(
    ("bridge_code", "expected_code"),
    [
        ("no_legal_move", "no_legal_move"),
        ("bridge_too_long", "bridge_too_long"),
        ("invalid_goal_missing", "internal_error"),
    ],
)
def test_map_bridge_planning_error_supports_all_runtime_codes(bridge_code: str, expected_code: str) -> None:
    mapped = map_bridge_planning_error_to_tutor_error(
        {
            "code": bridge_code,
            "message": "mapped",
            "retryable": True,
        }
    )
    assert mapped["code"] == expected_code
    assert mapped["retryable"] is True


def test_handle_bridge_execution_signal_stagnation_with_replanning_failure() -> None:
    trace = {"trace_id": "tr-1"}
    err = handle_bridge_execution_signal(
        signal={"code": "stagnation", "message": "No progress"},
        decision_trace=trace,
        replanning_error={"code": "bridge_too_long", "message": "Path exceeded max length", "retryable": True},
    )
    assert err is not None
    assert err["code"] == "bridge_too_long"
    bridge_ext = trace["resolution"]["extensions"]["bridge"]
    assert bridge_ext["execution_signal"] == "stagnation"
    assert bridge_ext["replan_triggered"] is True


def test_handle_bridge_execution_signal_stagnation_with_successful_replan_returns_none() -> None:
    trace = {"trace_id": "tr-1"}
    err = handle_bridge_execution_signal(
        signal={"code": "stagnation", "message": "No progress"},
        decision_trace=trace,
        replanning_error=None,
    )
    assert err is None
    bridge_ext = trace["resolution"]["extensions"]["bridge"]
    assert bridge_ext["execution_signal"] == "stagnation"
    assert bridge_ext["replan_triggered"] is True


def test_annotate_stagnation_replan_trace_creates_extension_path() -> None:
    trace = {"trace_id": "tr-2"}
    updated = annotate_stagnation_replan_trace(trace)
    assert updated["resolution"]["extensions"]["bridge"]["execution_signal"] == "stagnation"


def test_annotate_safety_retry_trace_records_single_block() -> None:
    trace = {"trace_id": "tr-3"}
    updated = annotate_safety_retry_trace(
        trace,
        attempts=2,
        failure_reasons=["unsafe_language", "age_inappropriate"],
        final_pass=False,
    )
    assert updated["safety_retry"]["attempts"] == 2
    assert updated["safety_retry"]["final_pass"] is False


def test_validate_navigator_trace_extension_accepts_required_fields() -> None:
    trace = {
        "resolution": {
            "extensions": {
                "navigator": {
                    "selected_node": "n-2",
                    "selection_source": "agent",
                    "legal_candidates": ["n-1", "n-2"],
                    "deterministic_ranked_candidates": [
                        {"node_id": "n-1", "score": 0.1},
                        {"node_id": "n-2", "score": 0.2},
                    ],
                    "fallback_policy": {
                        "rule_id": "navigator_fallback_rank_v0",
                        "admission_tag": "replay_integrity",
                    },
                    "agent_selection": {"status": "ok", "accepted": True, "proposed_node": "n-2"},
                }
            }
        }
    }
    parsed = validate_navigator_trace_extension(trace)
    assert parsed is trace


def test_validate_navigator_trace_extension_rejects_bad_admission_tag() -> None:
    trace = {
        "resolution": {
            "extensions": {
                "navigator": {
                    "selected_node": "n-1",
                    "selection_source": "deterministic_fallback",
                    "legal_candidates": ["n-1"],
                    "deterministic_ranked_candidates": [{"node_id": "n-1", "score": 0.0}],
                    "fallback_policy": {"rule_id": "x", "admission_tag": "policy"},
                    "agent_selection": {"status": "timeout", "accepted": False},
                }
            }
        }
    }
    with pytest.raises(RuntimeContractError, match="admission_tag"):
        validate_navigator_trace_extension(trace)


def test_extract_governance_latitude_signals_counts_override_and_fallback() -> None:
    trace = {
        "resolution": {
            "extensions": {
                "navigator": {
                    "selected_node": "n-2",
                    "selection_source": "agent",
                    "deterministic_ranked_candidates": [
                        {"node_id": "n-1", "score": 0.1},
                        {"node_id": "n-2", "score": 0.2},
                    ],
                },
                "bridge": {
                    "step_decisions": [
                        {
                            "selected_node": "b-1",
                            "selection_source": "agent",
                            "deterministic_ranked_candidates": [{"node_id": "b-1", "score": 0.2}],
                        },
                        {
                            "selected_node": "b-2",
                            "selection_source": "deterministic_fallback",
                            "deterministic_ranked_candidates": [{"node_id": "b-2", "score": 0.1}],
                        },
                    ]
                },
            }
        }
    }
    signals = extract_governance_latitude_signals(trace)
    assert signals["eligible_decisions"] == 3
    assert signals["agent_override_events"] == 1
    assert signals["bridge_agent_selection_events"] == 1
    assert signals["deterministic_fallback_events"] == 1


@pytest.mark.asyncio
async def test_run_safety_rewrite_loop_succeeds_after_retry() -> None:
    calls = {"count": 0}

    async def evaluate_safety(draft: dict) -> dict:
        calls["count"] += 1
        if calls["count"] == 1:
            return {"permitted": False, "blocking_reasons": ["unsafe_language"]}
        return {"permitted": True, "blocking_reasons": []}

    async def rewrite_draft(draft: dict, reasons: list[str]) -> dict:
        assert "unsafe_language" in reasons
        return {**draft, "learner_message": ["Rewritten safely"]}

    result = await run_safety_rewrite_loop(
        initial_draft={
            "mode": "learn",
            "selected_node": "n-1",
            "learner_message": ["bad"],
            "explicit_next_action": "continue",
            "options": ["continue"],
        },
        evaluate_safety=evaluate_safety,
        rewrite_draft=rewrite_draft,
    )
    assert result["final_draft"]["learner_message"] == ["Rewritten safely"]
    assert result["safety_retry"]["attempts"] == 1
    assert result["safety_retry"]["final_pass"] is True


@pytest.mark.asyncio
async def test_run_safety_rewrite_loop_returns_safety_blocked_after_max_retries() -> None:
    async def evaluate_safety(_: dict) -> dict:
        return {"permitted": False, "blocking_reasons": ["policy_block"]}

    async def rewrite_draft(draft: dict, _: list[str]) -> dict:
        return dict(draft)

    result = await run_safety_rewrite_loop(
        initial_draft={
            "mode": "learn",
            "selected_node": "n-1",
            "learner_message": ["x"],
            "explicit_next_action": "continue",
            "options": ["continue"],
        },
        evaluate_safety=evaluate_safety,
        rewrite_draft=rewrite_draft,
        max_rewrites=2,
    )
    assert result["final_draft"] is None
    assert result["safety_retry"]["attempts"] == 2
    assert result["safety_retry"]["final_pass"] is False
    assert result["error"]["code"] == "safety_blocked"


@pytest.mark.asyncio
async def test_commit_tutor_turn_validates_and_calls_atomic_commit(monkeypatch) -> None:
    fake_commit = AsyncMock(
        return_value={"turn_id": "turn-1", "response": {}, "events": [], "trace": {"trace_id": "tr-1"}}
    )
    monkeypatch.setattr(canonical_runtime, "commit_turn_atomic", fake_commit)

    result = await commit_tutor_turn(
        pool=object(),  # not used because commit is monkeypatched
        turn_id="turn-1",
        learner_id="u-1",
        curriculum_id="calc-101",
        current_curriculum_version=1,
        as_of="2026-02-20T10:00:00Z",
        response_payload={
            "mode": "learn",
            "selected_node": "n-1",
            "learner_message": ["Start here"],
            "explicit_next_action": "continue",
            "options": ["continue", "ask for hint"],
        },
        events_to_append=[],
        decision_trace={
            "trace_id": "tr-1",
            "learner_id": "u-1",
            "curriculum_id": "calc-101",
            "view_basis": {"as_of": "2026-02-20T10:00:00Z"},
        },
    )

    assert result["turn_id"] == "turn-1"
    fake_commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_commit_tutor_turn_rejects_invalid_navigator_trace_extension(monkeypatch) -> None:
    fake_commit = AsyncMock()
    monkeypatch.setattr(canonical_runtime, "commit_turn_atomic", fake_commit)

    with pytest.raises(RuntimeContractError, match="admission_tag"):
        await commit_tutor_turn(
            pool=object(),
            turn_id="turn-2",
            learner_id="u-1",
            curriculum_id="calc-101",
            current_curriculum_version=1,
            as_of="2026-02-20T10:00:00Z",
            response_payload={
                "mode": "learn",
                "selected_node": "n-1",
                "learner_message": ["Start here"],
                "explicit_next_action": "continue",
                "options": ["continue"],
            },
            events_to_append=[],
            decision_trace={
                "trace_id": "tr-2",
                "learner_id": "u-1",
                "curriculum_id": "calc-101",
                "view_basis": {"as_of": "2026-02-20T10:00:00Z"},
                "resolution": {
                    "extensions": {
                        "navigator": {
                            "selected_node": "n-1",
                            "selection_source": "deterministic_fallback",
                            "legal_candidates": ["n-1"],
                            "deterministic_ranked_candidates": [{"node_id": "n-1", "score": 0.0}],
                            "fallback_policy": {"rule_id": "x", "admission_tag": "bad"},
                            "agent_selection": {"status": "timeout", "accepted": False},
                        }
                    }
                },
            },
        )
    fake_commit.assert_not_awaited()
