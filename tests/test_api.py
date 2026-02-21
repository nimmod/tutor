from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.canonical_runtime import RuntimeContractError
from app.llm import StubLLMService
from app.lock import SessionTurnLock
from app.runtime_ops import RuntimeOpsController
from app.main import app, events
from app.schemas import LearnerProfile, SessionStateResponse, TurnBrief
from app.sse import SSEBroker
from app import main

TEST_API_KEY = "test-api-key"
TEST_USER_ID = UUID("00000000-0000-0000-0000-000000000123")


async def _fake_resolve_content_unavailable(*_args, **_kwargs):
    return {
        "status": "content_unavailable",
        "source": "content_unavailable",
        "content_unit": None,
        "resolution": {
            "source": "content_unavailable",
            "requested_locale": "en-US",
            "requested_readability_profile": "default_13",
            "resolved_locale": None,
            "resolved_readability_profile": None,
            "cross_language_fallback": False,
            "attempts": [],
        },
    }


class _DummyAcquire:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _DummyPool:
    def acquire(self):
        return _DummyAcquire()


class _DummyDB:
    def __init__(self) -> None:
        self._pool = _DummyPool()

    def require_pool(self):
        return self._pool


@pytest.fixture
def configured_app(monkeypatch):
    @asynccontextmanager
    async def _noop_lifespan(_):
        yield

    monkeypatch.setattr(app.router, "lifespan_context", _noop_lifespan, raising=False)

    app.state.db = _DummyDB()
    app.state.settings = Settings(
        database_url="postgresql://unused",
        admin_token="test-admin",
        llm_provider="stub",
    )
    app.state.llm = StubLLMService()
    app.state.locks = SessionTurnLock()
    app.state.broker = SSEBroker()
    app.state.ops_controller = RuntimeOpsController()

    async def fake_get_user_by_api_key(_pool, api_key: str):
        if api_key == TEST_API_KEY:
            return {"id": TEST_USER_ID, "display_name": "Test User"}
        return None

    monkeypatch.setattr(main.store, "get_user_by_api_key", fake_get_user_by_api_key)
    return app


def test_submit_rejects_when_session_not_ready(configured_app, monkeypatch) -> None:
    session_id = uuid4()

    async def fake_fetch_session(_conn, _session_id):
        return {"status": "EVALUATING", "user_id": TEST_USER_ID}

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)

    with TestClient(configured_app) as client:
        response = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "answer"},
        )

    assert response.status_code == 409
    assert response.json()["detail"] == "Session status is not READY"


def test_root_prefers_vue_build_when_available(configured_app, monkeypatch, tmp_path) -> None:
    legacy = tmp_path / "legacy.html"
    vue = tmp_path / "vue.html"
    legacy.write_text("LEGACY UI", encoding="utf-8")
    vue.write_text("VUE UI", encoding="utf-8")

    monkeypatch.setattr(main, "LEGACY_INDEX_PATH", legacy)
    monkeypatch.setattr(main, "VUE_INDEX_PATH", vue)

    with TestClient(configured_app) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert "VUE UI" in response.text


def test_legacy_route_always_serves_legacy_ui(configured_app, monkeypatch, tmp_path) -> None:
    legacy = tmp_path / "legacy.html"
    vue = tmp_path / "vue.html"
    legacy.write_text("LEGACY UI", encoding="utf-8")
    vue.write_text("VUE UI", encoding="utf-8")

    monkeypatch.setattr(main, "LEGACY_INDEX_PATH", legacy)
    monkeypatch.setattr(main, "VUE_INDEX_PATH", vue)

    with TestClient(configured_app) as client:
        response = client.get("/legacy")

    assert response.status_code == 200
    assert "LEGACY UI" in response.text


def test_submit_streams_expected_events(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    domain_id = UUID("20000000-0000-0000-0000-000000000002")
    concept_id = UUID("10000000-0000-0000-0000-000000000001")

    async def fake_fetch_session(_conn, _session_id):
        return {
            "status": "READY",
            "user_id": TEST_USER_ID,
            "domain_id": domain_id,
            "active_mode": "DIAGNOSTIC",
            "objective_concept_id": concept_id,
        }

    async def fake_append_dialogue_turn(_pool, _session_id, _role, _content):
        return None

    async def fake_build_turn_brief(_pool, _session_id, fatigue_signal):
        return TurnBrief(
            age_band="adult",
            current_objective=concept_id,
            active_mode="DIAGNOSTIC",
            mastery_snapshot={str(concept_id): 0.5},
            recent_errors=[],
            scaffolding_level=2 if fatigue_signal else 1,
            fatigue_level=0.8 if fatigue_signal else 0.1,
            recent_dialogue=[],
        )

    async def fake_set_session_status(_pool, _session_id, _status):
        return None

    async def fake_apply_background_updates(*_args, **_kwargs):
        return None

    async def fake_fetch_timeline_last_sequence_no(_pool, *, learner_id, curriculum_id):
        assert learner_id == str(TEST_USER_ID)
        assert curriculum_id == str(domain_id)
        return 7

    async def fake_fetch_runtime_curriculum_spec(_pool, *, domain_id):
        return {
            "spec_version": "0.1.1",
            "curriculum_id": str(domain_id),
            "curriculum_version": 1,
            "name": "Test Domain",
            "nodes": [
                {"id": str(concept_id), "kind": "knowledge", "label": "Objective"},
            ],
            "edges": [],
        }

    captured_trace: dict[str, object] = {}
    captured_content_context: dict[str, object] = {}
    captured_telemetry: list[dict[str, object]] = []

    async def fake_commit_tutor_turn(
        _pool,
        *,
        turn_id: str,
        learner_id: str,
        curriculum_id: str,
        current_curriculum_version: int,
        as_of: str,
        response_payload: dict[str, object],
        events_to_append: list[dict[str, object]],
        decision_trace: dict[str, object],
    ):
        captured_trace["turn_id"] = turn_id
        captured_trace["learner_id"] = learner_id
        captured_trace["curriculum_id"] = curriculum_id
        captured_trace["current_curriculum_version"] = current_curriculum_version
        captured_trace["as_of"] = as_of
        captured_trace["response_payload"] = response_payload
        captured_trace["events_to_append"] = events_to_append
        captured_trace["trace_payload"] = decision_trace
        return {"turn_id": turn_id, "response": response_payload, "events": events_to_append, "trace": decision_trace}

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "append_dialogue_turn", fake_append_dialogue_turn)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)
    monkeypatch.setattr(main.store, "resolve_content_unit", _fake_resolve_content_unavailable)
    monkeypatch.setattr(main.store, "set_session_status", fake_set_session_status)
    monkeypatch.setattr(main.store, "apply_background_updates", fake_apply_background_updates)
    monkeypatch.setattr(main.store, "fetch_runtime_curriculum_spec", fake_fetch_runtime_curriculum_spec)
    async def fake_resolve_content_unit(*_args, **_kwargs):
        return {
            "status": "ok",
            "source": "published",
            "content_unit": {
                "content_unit_id": "content-1",
                "curriculum_version": 1,
                "node_id": str(concept_id),
                "mode": "learn",
                "locale": "en-US",
                "readability_profile": "default_13",
                "content_version": 3,
                "body": {"explanation_blocks": [{"id": "b1", "text": "Use transitive inference."}]},
                "integrity": {"canonical_hash": "hash-1"},
                "provenance": {"generation_policy_version": "gen-v1"},
            },
            "resolution": {
                "cross_language_fallback": False,
                "attempts": [],
            },
        }
    monkeypatch.setattr(main.store, "resolve_content_unit", fake_resolve_content_unit)

    def fake_generate_tutor_response(_mode, turn_brief, _message, _signal):
        contract = turn_brief.response_contract or {}
        captured_content_context["value"] = contract.get("content_context")
        return "Use the provided content."

    monkeypatch.setattr(configured_app.state.llm, "generate_tutor_response", fake_generate_tutor_response)
    monkeypatch.setattr(main, "fetch_timeline_last_sequence_no", fake_fetch_timeline_last_sequence_no)
    monkeypatch.setattr(main, "commit_tutor_turn", fake_commit_tutor_turn)
    async def fake_record_runtime_turn_telemetry(_pool, **kwargs):
        captured_telemetry.append(dict(kwargs))
    monkeypatch.setattr(main.store, "record_runtime_turn_telemetry", fake_record_runtime_turn_telemetry)

    with TestClient(configured_app) as client:
        with client.stream(
            "POST",
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "Explain inference with an example."},
        ) as response:
            body = "".join(response.iter_text())

    assert response.status_code == 200
    assert "event: tutor_chunk" in body
    assert "event: tutor_complete" in body
    assert "event: status_update" in body
    # SSE frames must not contain bare payload lines (each line must be prefixed).
    for line in body.splitlines():
        if not line:
            continue
        assert line.startswith(("event:", "data:", ":"))
    assert "data: EVALUATING" in body
    trace_payload = captured_trace.get("trace_payload")
    assert isinstance(trace_payload, dict)
    assert trace_payload.get("view_basis", {}).get("last_event_sequence_no") == 7
    nav_ext = (
        trace_payload.get("resolution", {})
        .get("extensions", {})
        .get("navigator", {})
    )
    assert nav_ext.get("selection_source") in {"agent", "deterministic_fallback"}
    assert isinstance(nav_ext.get("deterministic_ranked_candidates"), list)
    assert nav_ext.get("fallback_policy", {}).get("admission_tag") == "replay_integrity"
    safety_retry = trace_payload.get("safety_retry")
    assert isinstance(safety_retry, dict)
    assert safety_retry.get("attempts") == 0
    assert safety_retry.get("final_pass") is True
    assert trace_payload.get("content_resolution", {}).get("content_unit_id") == "content-1"
    assert trace_payload.get("content_resolution", {}).get("source") == "published"
    content_context = captured_content_context.get("value")
    assert isinstance(content_context, dict)
    assert content_context.get("content_unit_id") == "content-1"
    assert content_context.get("content_source") == "published"
    events_to_append = captured_trace.get("events_to_append")
    assert isinstance(events_to_append, list)
    assert len(captured_telemetry) == 1
    telemetry_payload = captured_telemetry[0]
    assert telemetry_payload.get("status") == "response"
    assert telemetry_payload.get("mode") in {"learn", "practice", "check", "reflect", "bridge"}
    assert isinstance(telemetry_payload.get("turn_latency_ms"), int)
    agent_latencies = telemetry_payload.get("agent_latencies")
    assert isinstance(agent_latencies, dict)
    assert "navigator" in agent_latencies


def test_submit_omits_content_context_when_content_unavailable(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    domain_id = UUID("20000000-0000-0000-0000-000000000002")
    concept_id = UUID("10000000-0000-0000-0000-000000000001")
    captured_contract: dict[str, object] = {}

    async def fake_fetch_session(_conn, _session_id):
        return {
            "status": "READY",
            "user_id": TEST_USER_ID,
            "domain_id": domain_id,
            "active_mode": "DIAGNOSTIC",
            "objective_concept_id": concept_id,
        }

    async def fake_append_dialogue_turn(_pool, _session_id, _role, _content):
        return None

    async def fake_build_turn_brief(_pool, _session_id, fatigue_signal):
        return TurnBrief(
            age_band="adult",
            current_objective=concept_id,
            active_mode="DIAGNOSTIC",
            mastery_snapshot={str(concept_id): 0.5},
            recent_errors=[],
            scaffolding_level=2 if fatigue_signal else 1,
            fatigue_level=0.8 if fatigue_signal else 0.1,
            recent_dialogue=[],
        )

    async def fake_set_session_status(_pool, _session_id, _status):
        return None

    async def fake_apply_background_updates(*_args, **_kwargs):
        return None

    async def fake_set_session_tutor_plan(
        _pool,
        *,
        session_id,
        action=None,
        subtopic=None,
        rationale=None,
    ):
        return {"session_id": session_id, "action": action, "subtopic": subtopic, "rationale": rationale}

    async def fake_fetch_timeline_last_sequence_no(_pool, *, learner_id, curriculum_id):
        return 7

    async def fake_fetch_runtime_curriculum_spec(_pool, *, domain_id):
        return {
            "spec_version": "0.1.1",
            "curriculum_id": str(domain_id),
            "curriculum_version": 1,
            "name": "Test Domain",
            "nodes": [
                {"id": str(concept_id), "kind": "knowledge", "label": "Objective"},
            ],
            "edges": [],
        }

    def fake_generate_tutor_response(_mode, turn_brief, _message, _signal):
        captured_contract["value"] = dict(turn_brief.response_contract or {})
        return "No content context expected."

    async def fake_commit_tutor_turn(
        _pool,
        *,
        turn_id: str,
        learner_id: str,
        curriculum_id: str,
        current_curriculum_version: int,
        as_of: str,
        response_payload: dict[str, object],
        events_to_append: list[dict[str, object]],
        decision_trace: dict[str, object],
    ):
        return {"turn_id": turn_id, "response": response_payload, "events": events_to_append, "trace": decision_trace}

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "append_dialogue_turn", fake_append_dialogue_turn)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)
    monkeypatch.setattr(main.store, "set_session_status", fake_set_session_status)
    monkeypatch.setattr(main.store, "set_session_tutor_plan", fake_set_session_tutor_plan)
    monkeypatch.setattr(main.store, "apply_background_updates", fake_apply_background_updates)
    monkeypatch.setattr(main.store, "fetch_runtime_curriculum_spec", fake_fetch_runtime_curriculum_spec)
    monkeypatch.setattr(main.store, "resolve_content_unit", _fake_resolve_content_unavailable)
    monkeypatch.setattr(configured_app.state.llm, "generate_tutor_response", fake_generate_tutor_response)
    monkeypatch.setattr(main, "fetch_timeline_last_sequence_no", fake_fetch_timeline_last_sequence_no)
    monkeypatch.setattr(main, "commit_tutor_turn", fake_commit_tutor_turn)

    with TestClient(configured_app) as client:
        response = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "Explain inference with an example."},
        )

    assert response.status_code == 200
    contract = captured_contract.get("value")
    assert isinstance(contract, dict)
    assert "content_context" not in contract


def test_submit_returns_503_and_releases_lock_on_strict_llm_failure(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    concept_id = UUID("10000000-0000-0000-0000-000000000001")

    class _StrictFailingLLM:
        strict_failures = True

        def classify_intent(self, _message: str, _signal: str | None) -> str:
            return "SUBMIT_ANSWER"

        def select_mode(self, _turn_brief, _message: str, _signal: str | None) -> str:
            return "DIAGNOSTIC"

        def plan_turn(self, _mode: str, _turn_brief, _message: str, _signal: str | None):
            raise RuntimeError("provider offline")

        def generate_tutor_response(self, _mode: str, _turn_brief, _message: str, _signal: str | None) -> str:
            raise AssertionError("should not be called")

        def evaluate_turn(self, *args, **kwargs):
            raise AssertionError("should not be called")

    configured_app.state.llm = _StrictFailingLLM()

    async def fake_fetch_session(_conn, _session_id):
        return {
            "status": "READY",
            "user_id": TEST_USER_ID,
            "active_mode": "DIAGNOSTIC",
            "objective_concept_id": concept_id,
        }

    async def fake_append_dialogue_turn(_pool, _session_id, _role, _content):
        return None

    async def fake_build_turn_brief(_pool, _session_id, fatigue_signal):
        return TurnBrief(
            age_band="adult",
            current_objective=concept_id,
            active_mode="DIAGNOSTIC",
            mastery_snapshot={str(concept_id): 0.5},
            recent_errors=[],
            scaffolding_level=2 if fatigue_signal else 1,
            fatigue_level=0.8 if fatigue_signal else 0.1,
            recent_dialogue=[],
        )

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "append_dialogue_turn", fake_append_dialogue_turn)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)

    with TestClient(configured_app) as client:
        first = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "first"},
        )
        second = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "second"},
        )

    assert first.status_code == 503
    assert first.json()["detail"] == "Tutor generation failed while strict LLM mode is enabled."
    assert second.status_code == 503


def test_submit_maps_no_legal_move_to_tutor_turn_error(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    domain_id = UUID("20000000-0000-0000-0000-000000000002")
    concept_id = UUID("10000000-0000-0000-0000-000000000001")

    async def fake_fetch_session(_conn, _session_id):
        return {
            "status": "READY",
            "user_id": TEST_USER_ID,
            "domain_id": domain_id,
            "active_mode": "DIAGNOSTIC",
            "objective_concept_id": concept_id,
        }

    async def fake_append_dialogue_turn(_pool, _session_id, _role, _content):
        return None

    async def fake_build_turn_brief(_pool, _session_id, fatigue_signal):
        return TurnBrief(
            age_band="adult",
            current_objective=concept_id,
            active_mode="DIAGNOSTIC",
            mastery_snapshot={str(concept_id): 0.5},
            recent_errors=[],
            scaffolding_level=2 if fatigue_signal else 1,
            fatigue_level=0.8 if fatigue_signal else 0.1,
            recent_dialogue=[],
        )

    async def fake_fetch_runtime_curriculum_spec(_pool, *, domain_id):
        return {
            "spec_version": "0.1.1",
            "curriculum_id": str(domain_id),
            "curriculum_version": 1,
            "name": "Test Domain",
            "nodes": [
                {"id": str(concept_id), "kind": "knowledge", "label": "Objective"},
            ],
            "edges": [],
        }

    def fake_arbitrate_navigator_selection(*, spec, learner_view, navigator_response, requested_node=None):
        raise RuntimeContractError(code="NO_LEGAL_MOVE", message="No legal candidates available for current learner state")

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "append_dialogue_turn", fake_append_dialogue_turn)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)
    monkeypatch.setattr(main.store, "fetch_runtime_curriculum_spec", fake_fetch_runtime_curriculum_spec)
    monkeypatch.setattr(main.store, "resolve_content_unit", _fake_resolve_content_unavailable)
    monkeypatch.setattr(main, "arbitrate_navigator_selection", fake_arbitrate_navigator_selection)

    with TestClient(configured_app) as client:
        first = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "first"},
        )
        second = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "second"},
        )

    assert first.status_code == 409
    detail = first.json()["detail"]
    assert detail["code"] == "no_legal_move"
    assert detail["retryable"] is True
    assert second.status_code == 409


def test_submit_maps_safety_blocked_to_tutor_turn_error(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    domain_id = UUID("20000000-0000-0000-0000-000000000002")
    concept_id = UUID("10000000-0000-0000-0000-000000000001")

    async def fake_fetch_session(_conn, _session_id):
        return {
            "status": "READY",
            "user_id": TEST_USER_ID,
            "domain_id": domain_id,
            "active_mode": "DIAGNOSTIC",
            "objective_concept_id": concept_id,
        }

    async def fake_append_dialogue_turn(_pool, _session_id, _role, _content):
        return None

    async def fake_build_turn_brief(_pool, _session_id, fatigue_signal):
        return TurnBrief(
            age_band="adult",
            current_objective=concept_id,
            active_mode="DIAGNOSTIC",
            mastery_snapshot={str(concept_id): 0.5},
            recent_errors=[],
            scaffolding_level=2 if fatigue_signal else 1,
            fatigue_level=0.8 if fatigue_signal else 0.1,
            recent_dialogue=[],
        )

    async def fake_fetch_runtime_curriculum_spec(_pool, *, domain_id):
        return {
            "spec_version": "0.1.1",
            "curriculum_id": str(domain_id),
            "curriculum_version": 1,
            "name": "Test Domain",
            "nodes": [
                {"id": str(concept_id), "kind": "knowledge", "label": "Objective"},
            ],
            "edges": [],
        }

    async def fake_fetch_timeline_last_sequence_no(_pool, *, learner_id, curriculum_id):
        return 0

    async def fake_run_safety_rewrite_loop(*, initial_draft, evaluate_safety, rewrite_draft, max_rewrites=2):
        return {
            "final_draft": None,
            "safety_retry": {
                "attempts": 2,
                "failure_reasons": ["unsafe_language"],
                "final_pass": False,
            },
            "error": {
                "code": "safety_blocked",
                "message": "Safety policy rejected all rewrite attempts",
                "safe_fallback_message": "I cannot send that response safely. Let's try a safer phrasing.",
                "retryable": False,
            },
        }

    async def fake_commit_tutor_turn(*args, **kwargs):
        raise AssertionError("commit_tutor_turn should not be called when safety blocks output")

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "append_dialogue_turn", fake_append_dialogue_turn)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)
    monkeypatch.setattr(main.store, "fetch_runtime_curriculum_spec", fake_fetch_runtime_curriculum_spec)
    monkeypatch.setattr(main.store, "resolve_content_unit", _fake_resolve_content_unavailable)
    monkeypatch.setattr(main, "fetch_timeline_last_sequence_no", fake_fetch_timeline_last_sequence_no)
    monkeypatch.setattr(main, "run_safety_rewrite_loop", fake_run_safety_rewrite_loop)
    monkeypatch.setattr(main, "commit_tutor_turn", fake_commit_tutor_turn)

    with TestClient(configured_app) as client:
        first = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "first"},
        )
        second = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "second"},
        )

    assert first.status_code == 409
    detail = first.json()["detail"]
    assert detail["code"] == "safety_blocked"
    assert detail["retryable"] is False
    assert second.status_code == 409


def test_submit_persists_safety_retry_metadata_in_single_trace(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    domain_id = UUID("20000000-0000-0000-0000-000000000002")
    concept_id = UUID("10000000-0000-0000-0000-000000000001")
    captured_trace: dict[str, object] = {}

    async def fake_fetch_session(_conn, _session_id):
        return {
            "status": "READY",
            "user_id": TEST_USER_ID,
            "domain_id": domain_id,
            "active_mode": "DIAGNOSTIC",
            "objective_concept_id": concept_id,
        }

    async def fake_append_dialogue_turn(_pool, _session_id, _role, _content):
        return None

    async def fake_build_turn_brief(_pool, _session_id, fatigue_signal):
        return TurnBrief(
            age_band="adult",
            current_objective=concept_id,
            active_mode="DIAGNOSTIC",
            mastery_snapshot={str(concept_id): 0.5},
            recent_errors=[],
            scaffolding_level=2 if fatigue_signal else 1,
            fatigue_level=0.8 if fatigue_signal else 0.1,
            recent_dialogue=[],
        )

    async def fake_set_session_status(_pool, _session_id, _status):
        return None

    async def fake_apply_background_updates(*_args, **_kwargs):
        return None

    async def fake_fetch_runtime_curriculum_spec(_pool, *, domain_id):
        return {
            "spec_version": "0.1.1",
            "curriculum_id": str(domain_id),
            "curriculum_version": 1,
            "name": "Test Domain",
            "nodes": [
                {"id": str(concept_id), "kind": "knowledge", "label": "Objective"},
            ],
            "edges": [],
        }

    async def fake_fetch_timeline_last_sequence_no(_pool, *, learner_id, curriculum_id):
        return 7

    async def fake_run_safety_rewrite_loop(*, initial_draft, evaluate_safety, rewrite_draft, max_rewrites=2):
        rewritten = dict(initial_draft)
        rewritten["learner_message"] = ["Safe rewrite applied."]
        rewritten["explicit_next_action"] = "Continue"
        rewritten["options"] = ["Continue", "Ask for hint"]
        return {
            "final_draft": rewritten,
            "safety_retry": {
                "attempts": 1,
                "failure_reasons": ["unsafe_language"],
                "final_pass": True,
            },
        }

    async def fake_commit_tutor_turn(
        _pool,
        *,
        turn_id: str,
        learner_id: str,
        curriculum_id: str,
        current_curriculum_version: int,
        as_of: str,
        response_payload: dict[str, object],
        events_to_append: list[dict[str, object]],
        decision_trace: dict[str, object],
    ):
        captured_trace["trace_payload"] = decision_trace
        return {"turn_id": turn_id, "response": response_payload, "events": events_to_append, "trace": decision_trace}

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "append_dialogue_turn", fake_append_dialogue_turn)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)
    monkeypatch.setattr(main.store, "set_session_status", fake_set_session_status)
    monkeypatch.setattr(main.store, "apply_background_updates", fake_apply_background_updates)
    monkeypatch.setattr(main.store, "fetch_runtime_curriculum_spec", fake_fetch_runtime_curriculum_spec)
    monkeypatch.setattr(main.store, "resolve_content_unit", _fake_resolve_content_unavailable)
    monkeypatch.setattr(main, "fetch_timeline_last_sequence_no", fake_fetch_timeline_last_sequence_no)
    monkeypatch.setattr(main, "run_safety_rewrite_loop", fake_run_safety_rewrite_loop)
    monkeypatch.setattr(main, "commit_tutor_turn", fake_commit_tutor_turn)

    with TestClient(configured_app) as client:
        with client.stream(
            "POST",
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "unsafe_language example"},
        ) as response:
            _ = "".join(response.iter_text())

    assert response.status_code == 200
    trace_payload = captured_trace.get("trace_payload")
    assert isinstance(trace_payload, dict)
    safety_retry = trace_payload.get("safety_retry")
    assert safety_retry == {
        "attempts": 1,
        "failure_reasons": ["unsafe_language"],
        "final_pass": True,
    }


@pytest.mark.asyncio
async def test_events_stream_receives_published_status(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    async def fake_fetch_session(_conn, _session_id):
        return {"user_id": TEST_USER_ID}
    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)

    response = await events(session_id=session_id, api_key=TEST_API_KEY, x_api_key=None)
    iterator = response.body_iterator

    first_chunk = asyncio.create_task(iterator.__anext__())
    await asyncio.sleep(0)
    await configured_app.state.broker.publish(str(session_id), "status_update", "READY")
    payload = await asyncio.wait_for(first_chunk, timeout=1)

    assert "event: status_update" in payload
    assert "data: READY" in payload

    await iterator.aclose()


def test_submit_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.post("/submit", json={"session_id": str(uuid4()), "message": "x"})
    assert response.status_code == 401


def test_bootstrap_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.post("/session/bootstrap")
    assert response.status_code == 401


def test_bootstrap_forwards_subject(configured_app, monkeypatch) -> None:
    captured: dict[str, object] = {}
    session_id = uuid4()
    domain_id = uuid4()

    async def fake_bootstrap_default_session(_pool, user_id, subject=None):
        captured["user_id"] = user_id
        captured["subject"] = subject
        return {"session_id": session_id, "user_id": user_id, "domain_id": domain_id}

    async def fake_ensure_bootstrap_tutor_message(_pool, _llm, _session_id):
        return "Opening prompt"

    monkeypatch.setattr(main.store, "bootstrap_default_session", fake_bootstrap_default_session)
    monkeypatch.setattr(main, "_ensure_bootstrap_tutor_message", fake_ensure_bootstrap_tutor_message)

    with TestClient(configured_app) as client:
        response = client.post(
            "/session/bootstrap",
            headers={"x-api-key": TEST_API_KEY},
            json={"subject": "Algebra Foundations"},
        )

    assert response.status_code == 200
    assert captured["user_id"] == TEST_USER_ID
    assert captured["subject"] == "Algebra Foundations"
    assert response.json()["session_id"] == str(session_id)
    assert response.json()["tutor_message"] == "Opening prompt"


def test_bootstrap_returns_400_for_unknown_subject(configured_app, monkeypatch) -> None:
    async def fake_bootstrap_default_session(_pool, user_id, subject=None):
        raise ValueError(f"Unknown subject: {subject}")

    monkeypatch.setattr(main.store, "bootstrap_default_session", fake_bootstrap_default_session)

    with TestClient(configured_app) as client:
        response = client.post(
            "/session/bootstrap",
            headers={"x-api-key": TEST_API_KEY},
            json={"subject": "Does Not Exist"},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown subject: Does Not Exist"


def test_subjects_endpoint_returns_catalog(configured_app, monkeypatch) -> None:
    async def fake_list_subjects_for_user(_pool, _user_id):
        return [
            {
                "subject_id": UUID("00000000-0000-0000-0000-000000000777"),
                "name": "General Reasoning",
                "parent_subject_id": None,
                "parent_name": None,
                "is_default": True,
                "is_user_defined": False,
                "is_unlocked": True,
                "is_completed": False,
            }
        ]

    monkeypatch.setattr(main.store, "list_subjects_for_user", fake_list_subjects_for_user)

    with TestClient(configured_app) as client:
        response = client.get("/subjects", headers={"x-api-key": TEST_API_KEY})

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["subjects"]) == 1
    assert payload["subjects"][0]["name"] == "General Reasoning"
    assert payload["subjects"][0]["is_unlocked"] is True


def test_subjects_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get("/subjects")
    assert response.status_code == 401


def test_create_subject_success(configured_app, monkeypatch) -> None:
    async def fake_create_subject(
        _pool,
        user_id,
        name,
        parent_subject_id=None,
        parent_subject_name=None,
        definition=None,
        scope_kind=None,
        source_notes=None,
        context_notes=None,
    ):
        assert user_id == TEST_USER_ID
        assert name == "Early Buddhism"
        assert parent_subject_name == "General Reasoning"
        assert definition == "Early Buddhist schools and teachings."
        assert scope_kind == "Thought and history"
        assert source_notes == "Use early Pali canon and archaeology."
        assert context_notes == "Prioritize timelines and doctrinal shifts."
        return {
            "subject_id": UUID("00000000-0000-0000-0000-000000000778"),
            "name": "Early Buddhism",
            "parent_subject_id": UUID("00000000-0000-0000-0000-000000000777"),
            "parent_name": "General Reasoning",
            "definition": definition,
            "scope_kind": scope_kind,
            "source_notes": source_notes,
            "context_notes": context_notes,
            "is_default": False,
            "is_user_defined": True,
            "is_unlocked": True,
            "is_completed": False,
        }

    monkeypatch.setattr(main.store, "create_subject", fake_create_subject)

    with TestClient(configured_app) as client:
        response = client.post(
            "/subjects",
            headers={"x-api-key": TEST_API_KEY},
            json={
                "name": "Early Buddhism",
                "parent_subject_name": "General Reasoning",
                "definition": "Early Buddhist schools and teachings.",
                "scope_kind": "Thought and history",
                "source_notes": "Use early Pali canon and archaeology.",
                "context_notes": "Prioritize timelines and doctrinal shifts.",
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["subject"]["name"] == "Early Buddhism"
    assert payload["subject"]["is_user_defined"] is True


def test_create_subject_returns_400_on_validation_error(configured_app, monkeypatch) -> None:
    async def fake_create_subject(
        _pool,
        user_id,
        name,
        parent_subject_id=None,
        parent_subject_name=None,
        definition=None,
        scope_kind=None,
        source_notes=None,
        context_notes=None,
    ):
        raise ValueError("Subject already exists: Early Buddhism")

    monkeypatch.setattr(main.store, "create_subject", fake_create_subject)

    with TestClient(configured_app) as client:
        response = client.post(
            "/subjects",
            headers={"x-api-key": TEST_API_KEY},
            json={"name": "Early Buddhism"},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Subject already exists: Early Buddhism"


def test_create_subject_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.post("/subjects", json={"name": "Early Buddhism"})
    assert response.status_code == 401


def test_delete_subject_success(configured_app, monkeypatch) -> None:
    subject_id = UUID("00000000-0000-0000-0000-000000000778")
    child_id = UUID("00000000-0000-0000-0000-000000000779")

    async def fake_delete_subject(_pool, user_id, subject_id):
        assert user_id == TEST_USER_ID
        assert subject_id == UUID("00000000-0000-0000-0000-000000000778")
        return [subject_id, child_id]

    monkeypatch.setattr(main.store, "delete_subject", fake_delete_subject)

    with TestClient(configured_app) as client:
        response = client.delete(f"/subjects/{subject_id}", headers={"x-api-key": TEST_API_KEY})

    assert response.status_code == 200
    assert response.json() == {"deleted_subject_ids": [str(subject_id), str(child_id)]}


def test_update_subject_context_success(configured_app, monkeypatch) -> None:
    subject_id = UUID("00000000-0000-0000-0000-000000000778")

    async def fake_update_subject_context(
        _pool,
        user_id,
        subject_id,
        definition,
        scope_kind,
        source_notes,
        context_notes,
    ):
        assert user_id == TEST_USER_ID
        assert definition == "Early Buddhist schools and teachings."
        assert scope_kind == "Thought and history"
        assert source_notes == "Use early Pali canon and archaeology."
        assert context_notes == "Prioritize timelines and doctrinal shifts."
        return {
            "subject_id": subject_id,
            "name": "Early Buddhism",
            "parent_subject_id": None,
            "parent_name": None,
            "definition": definition,
            "scope_kind": scope_kind,
            "source_notes": source_notes,
            "context_notes": context_notes,
            "is_default": False,
            "is_user_defined": True,
            "is_unlocked": True,
            "is_completed": False,
        }

    monkeypatch.setattr(main.store, "update_subject_context", fake_update_subject_context)

    with TestClient(configured_app) as client:
        response = client.patch(
            f"/subjects/{subject_id}/context",
            headers={"x-api-key": TEST_API_KEY},
            json={
                "definition": "Early Buddhist schools and teachings.",
                "scope_kind": "Thought and history",
                "source_notes": "Use early Pali canon and archaeology.",
                "context_notes": "Prioritize timelines and doctrinal shifts.",
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["subject"]["name"] == "Early Buddhism"
    assert payload["subject"]["scope_kind"] == "Thought and history"


def test_update_subject_context_returns_400(configured_app, monkeypatch) -> None:
    subject_id = UUID("00000000-0000-0000-0000-000000000778")

    async def fake_update_subject_context(
        _pool,
        user_id,
        subject_id,
        definition,
        scope_kind,
        source_notes,
        context_notes,
    ):
        raise ValueError("Subject not found")

    monkeypatch.setattr(main.store, "update_subject_context", fake_update_subject_context)

    with TestClient(configured_app) as client:
        response = client.patch(
            f"/subjects/{subject_id}/context",
            headers={"x-api-key": TEST_API_KEY},
            json={"definition": "anything"},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Subject not found"


def test_update_subject_context_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.patch(
            f"/subjects/{uuid4()}/context",
            json={"definition": "anything"},
        )
    assert response.status_code == 401


def test_delete_subject_returns_400_on_validation_error(configured_app, monkeypatch) -> None:
    subject_id = UUID("00000000-0000-0000-0000-000000000778")

    async def fake_delete_subject(_pool, user_id, subject_id):
        raise ValueError("Only your user-defined subjects can be deleted")

    monkeypatch.setattr(main.store, "delete_subject", fake_delete_subject)

    with TestClient(configured_app) as client:
        response = client.delete(f"/subjects/{subject_id}", headers={"x-api-key": TEST_API_KEY})

    assert response.status_code == 400
    assert response.json()["detail"] == "Only your user-defined subjects can be deleted"


def test_delete_subject_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.delete(f"/subjects/{uuid4()}")
    assert response.status_code == 401


def test_get_profile_success(configured_app, monkeypatch) -> None:
    session_id = UUID("00000000-0000-0000-0000-000000000801")
    domain_id = UUID("00000000-0000-0000-0000-000000000901")

    async def fake_fetch_learner_profile(_pool, user_id, session_id):
        assert user_id == TEST_USER_ID
        assert session_id == UUID("00000000-0000-0000-0000-000000000801")
        return {
            "session_id": session_id,
            "domain_id": domain_id,
            "profile": {
                "age_band": "adult",
                "ability_level": "intermediate",
                "writing_fluency": "developing",
                "cognitive_style": "mixed",
            },
        }

    monkeypatch.setattr(main.store, "fetch_learner_profile", fake_fetch_learner_profile)

    with TestClient(configured_app) as client:
        response = client.get(
            f"/profile?session_id={session_id}",
            headers={"x-api-key": TEST_API_KEY},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["session_id"] == str(session_id)
    assert payload["domain_id"] == str(domain_id)
    assert payload["profile"]["ability_level"] == "intermediate"


def test_get_profile_returns_404(configured_app, monkeypatch) -> None:
    async def fake_fetch_learner_profile(_pool, user_id, session_id):
        raise ValueError("Session not found")

    monkeypatch.setattr(main.store, "fetch_learner_profile", fake_fetch_learner_profile)

    with TestClient(configured_app) as client:
        response = client.get(
            f"/profile?session_id={uuid4()}",
            headers={"x-api-key": TEST_API_KEY},
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Session not found"


def test_get_profile_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get(f"/profile?session_id={uuid4()}")
    assert response.status_code == 401


def test_patch_profile_success(configured_app, monkeypatch) -> None:
    session_id = UUID("00000000-0000-0000-0000-000000000802")
    domain_id = UUID("00000000-0000-0000-0000-000000000902")

    async def fake_update_learner_profile(
        _pool,
        user_id,
        session_id,
        age_band=None,
        ability_level=None,
        writing_fluency=None,
        cognitive_style=None,
    ):
        assert user_id == TEST_USER_ID
        assert age_band == "teen"
        assert ability_level == "advanced"
        assert writing_fluency == "proficient"
        assert cognitive_style == "story-first learner"
        return {
            "session_id": session_id,
            "domain_id": domain_id,
            "profile": {
                "age_band": age_band,
                "ability_level": ability_level,
                "writing_fluency": writing_fluency,
                "cognitive_style": cognitive_style,
            },
        }

    monkeypatch.setattr(main.store, "update_learner_profile", fake_update_learner_profile)

    with TestClient(configured_app) as client:
        response = client.patch(
            f"/profile?session_id={session_id}",
            headers={"x-api-key": TEST_API_KEY},
            json={
                "age_band": "teen",
                "ability_level": "advanced",
                "writing_fluency": "proficient",
                "cognitive_style": "story-first learner",
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["session_id"] == str(session_id)
    assert payload["domain_id"] == str(domain_id)
    assert payload["profile"]["age_band"] == "teen"


def test_patch_profile_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.patch(
            f"/profile?session_id={uuid4()}",
            json={"age_band": "adult"},
        )
    assert response.status_code == 401


def test_patch_profile_rejects_invalid_enum(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.patch(
            f"/profile?session_id={uuid4()}",
            headers={"x-api-key": TEST_API_KEY},
            json={"ability_level": "guru"},
        )
    assert response.status_code == 422


def test_session_state_denies_non_owner(configured_app, monkeypatch) -> None:
    session_id = uuid4()

    async def fake_fetch_session(_conn, _session_id):
        return {"user_id": UUID("00000000-0000-0000-0000-000000000999")}

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)

    with TestClient(configured_app) as client:
        response = client.get(
            f"/session/{session_id}/state",
            headers={"x-api-key": TEST_API_KEY},
        )
    assert response.status_code == 404


def test_session_state_includes_writing_target(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    domain_id = UUID("10000000-0000-0000-0000-000000000004")
    objective_id = UUID("10000000-0000-0000-0000-000000000005")

    async def fake_fetch_session(_conn, _session_id):
        return {"user_id": TEST_USER_ID, "active_mode": "CONCEPTUAL"}

    async def fake_fetch_state_response(_pool, _session_id):
        return SessionStateResponse(
            session_id=session_id,
            user_id=TEST_USER_ID,
            domain_id=domain_id,
            domain_name="General Reasoning",
            status="READY",
            active_mode="CONCEPTUAL",
            objective_concept_id=objective_id,
            objective_concept_name="Inference",
            objective_mastery=0.5,
            prerequisite_masteries=[0.4],
            retrieval_indicator="No due review",
            version=3,
        )

    async def fake_build_turn_brief(_pool, _session_id, fatigue_signal):
        return TurnBrief(
            age_band="adult",
            ability_level="intermediate",
            writing_fluency="developing",
            cognitive_style="mixed",
            current_objective=objective_id,
            active_mode="CONCEPTUAL",
            mastery_snapshot={str(objective_id): 0.5},
            recent_outcomes=["PARTIAL", "SUCCESS"],
            recent_errors=[],
            scaffolding_level=1,
            fatigue_level=0.2,
            recent_dialogue=[],
        )

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "fetch_state_response", fake_fetch_state_response)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)

    with TestClient(configured_app) as client:
        response = client.get(
            f"/session/{session_id}/state",
            headers={"x-api-key": TEST_API_KEY},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["writing_target"]["demand_level"] in {"L1", "L2", "L3", "L4"}
    assert payload["writing_target"]["response_type"]


def test_session_pipeline_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get(f"/session/{uuid4()}/pipeline")
    assert response.status_code == 401


def test_session_pipeline_returns_snapshot_for_owner(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    domain_id = UUID("30000000-0000-0000-0000-000000000003")

    async def fake_fetch_session(_pool, _session_id):
        return {"user_id": TEST_USER_ID, "domain_id": domain_id}

    async def fake_fetch_timeline_pipeline_snapshot(_pool, *, learner_id, curriculum_id, limit):
        assert learner_id == str(TEST_USER_ID)
        assert curriculum_id == str(domain_id)
        assert limit == 25
        return {
            "learner_id": learner_id,
            "curriculum_id": curriculum_id,
            "timeline_exists": True,
            "current_curriculum_version": 1,
            "events": [
                {
                    "sequence_no": 11,
                    "event_id": "evt-11",
                    "created_at": datetime.now(UTC),
                    "payload": {"event_type": "attempt", "node_id": "limits"},
                }
            ],
            "traces": [
                {
                    "trace_id": "tr-11",
                    "created_at": datetime.now(UTC),
                    "payload": {
                        "resolution": {
                            "chosen_node": "limits",
                            "extensions": {"navigator": {"selection_source": "agent"}},
                        }
                    },
                }
            ],
            "latest_response": {
                "turn_id": "turn-11",
                "created_at": datetime.now(UTC),
                "payload": {"mode": "learn", "selected_node": "limits"},
            },
        }

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(
        main.store,
        "fetch_timeline_pipeline_snapshot",
        fake_fetch_timeline_pipeline_snapshot,
    )

    with TestClient(configured_app) as client:
        response = client.get(
            f"/session/{session_id}/pipeline?limit=25",
            headers={"x-api-key": TEST_API_KEY},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["timeline_exists"] is True
    assert payload["events"][0]["event_id"] == "evt-11"
    assert payload["traces"][0]["trace_id"] == "tr-11"
    assert payload["latest_response"]["turn_id"] == "turn-11"


def test_admin_recover_rejects_without_token(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.post("/admin/recover", json={"older_than_seconds": 90})

    assert response.status_code == 403
    assert response.json()["detail"] == "Invalid admin token"


def test_auth_register_returns_api_key(configured_app, monkeypatch) -> None:
    async def fake_create_user(_pool, display_name: str):
        return {"id": TEST_USER_ID, "display_name": display_name, "api_key": "new-key"}

    monkeypatch.setattr(main.store, "create_user", fake_create_user)

    with TestClient(configured_app) as client:
        response = client.post("/auth/register", json={"display_name": "Alice"})

    assert response.status_code == 200
    assert response.json() == {
        "user_id": str(TEST_USER_ID),
        "display_name": "Alice",
        "api_key": "new-key",
    }


def test_auth_me_returns_user(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get("/auth/me", headers={"x-api-key": TEST_API_KEY})

    assert response.status_code == 200
    assert response.json() == {
        "user_id": str(TEST_USER_ID),
        "display_name": "Test User",
    }


def test_auth_me_requires_api_key(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get("/auth/me")

    assert response.status_code == 401


def test_auth_users_returns_instance_users(configured_app, monkeypatch) -> None:
    async def fake_list_users(_pool, limit: int = 200):
        return [
            {
                "id": TEST_USER_ID,
                "display_name": "Test User",
                "api_key": "test-api-key",
                "created_at": "2026-02-16T00:00:00+00:00",
            }
        ]

    monkeypatch.setattr(main.store, "list_users", fake_list_users)

    with TestClient(configured_app) as client:
        response = client.get("/auth/users")

    assert response.status_code == 200
    payload = response.json()
    assert "users" in payload
    assert payload["users"][0]["user_id"] == str(TEST_USER_ID)
    assert payload["users"][0]["display_name"] == "Test User"
    assert payload["users"][0]["api_key"] == "test-api-key"


def test_admin_recover_calls_store(configured_app, monkeypatch) -> None:
    called = {}

    async def fake_recover_stuck_sessions(_pool, older_than_seconds: int):
        called["older_than_seconds"] = older_than_seconds
        return 4

    monkeypatch.setattr(main.store, "recover_stuck_sessions", fake_recover_stuck_sessions)

    with TestClient(configured_app) as client:
        response = client.post(
            "/admin/recover",
            headers={"x-admin-token": "test-admin"},
            json={"older_than_seconds": 75},
        )

    assert response.status_code == 200
    assert response.json() == {"recovered": 4, "threshold_seconds": 75}
    assert called["older_than_seconds"] == 75


def test_admin_recover_returns_503_when_not_configured(configured_app) -> None:
    configured_app.state.settings = Settings(database_url="postgresql://unused", admin_token=None)
    with TestClient(configured_app) as client:
        response = client.post(
            "/admin/recover",
            headers={"x-admin-token": "anything"},
            json={"older_than_seconds": 75},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "ADMIN_TOKEN is not configured"


def test_admin_turn_metrics_rejects_without_token(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get("/admin/metrics/turns")

    assert response.status_code == 403
    assert response.json()["detail"] == "Invalid admin token"


def test_admin_turn_metrics_calls_store(configured_app, monkeypatch) -> None:
    called: dict[str, object] = {}

    async def fake_fetch_turn_metrics_summary(_pool, since_hours: int = 168):
        called["since_hours"] = since_hours
        return {
            "since_hours": since_hours,
            "turns": 12,
            "fatigue_turns": 3,
            "avg_learner_chars": 34.5,
            "avg_tutor_chars": 212.0,
            "by_mode": [
                {
                    "mode": "FACTUAL",
                    "turns": 7,
                    "success_count": 4,
                    "partial_count": 2,
                    "fail_count": 1,
                    "success_rate": 0.5714,
                    "avg_learner_chars": 30.0,
                    "avg_tutor_chars": 200.0,
                    "avg_retry_count": 1.2,
                }
            ],
        }

    monkeypatch.setattr(main.store, "fetch_turn_metrics_summary", fake_fetch_turn_metrics_summary)

    with TestClient(configured_app) as client:
        response = client.get(
            "/admin/metrics/turns?since_hours=72",
            headers={"x-admin-token": "test-admin"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert called["since_hours"] == 72
    assert payload["since_hours"] == 72
    assert payload["turns"] == 12
    assert payload["by_mode"][0]["mode"] == "FACTUAL"


def test_admin_runtime_slo_dashboard_rejects_without_token(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get("/admin/metrics/slo")

    assert response.status_code == 403
    assert response.json()["detail"] == "Invalid admin token"


def test_admin_runtime_slo_dashboard_calls_store(configured_app, monkeypatch) -> None:
    called: dict[str, object] = {}

    async def fake_fetch_runtime_slo_dashboard(_pool, since_hours: int = 24 * 28):
        called["since_hours"] = since_hours
        return {
            "since_hours": since_hours,
            "generated_at": "2026-02-20T12:00:00Z",
            "accepted_turns": 100,
            "response_turns": 95,
            "error_turns": 5,
            "turn_success_rate": 95.0,
            "turn_availability": 98.0,
            "turn_latency_p50_ms": 900.0,
            "turn_latency_p95_ms": 3100.0,
            "turn_latency_p99_ms": 6400.0,
            "replay_validation_pass_rate": 100.0,
            "navigator_fallback_rate": 0.2,
            "legality_reject_rate": 0.05,
            "safety_rewrite_rate": 0.1,
            "agent_latency_ms_p95": {"navigator": 220.0},
            "agent_latency_ms_p99": {"navigator": 400.0},
            "threshold_breaches": [],
            "error_budget": {
                "monthly_accepted_turns": 1000,
                "availability_budget_errors": 5.0,
                "success_budget_errors": 10.0,
                "availability_failures_30d": 1,
                "success_failures_30d": 5,
                "availability_consumed_pct": 20.0,
                "success_consumed_pct": 50.0,
                "availability_remaining_pct": 80.0,
                "success_remaining_pct": 50.0,
                "burn_windows": [],
            },
        }

    monkeypatch.setattr(main.store, "fetch_runtime_slo_dashboard", fake_fetch_runtime_slo_dashboard)

    with TestClient(configured_app) as client:
        response = client.get(
            "/admin/metrics/slo?since_hours=240",
            headers={"x-admin-token": "test-admin"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert called["since_hours"] == 240
    assert payload["accepted_turns"] == 100
    assert payload["error_budget"]["monthly_accepted_turns"] == 1000
    assert payload["agent_latency_ms_p95"]["navigator"] == 220.0


def test_admin_governance_latitude_metrics_rejects_without_token(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get("/admin/metrics/governance-latitude")

    assert response.status_code == 403
    assert response.json()["detail"] == "Invalid admin token"


def test_admin_governance_latitude_metrics_calls_store(configured_app, monkeypatch) -> None:
    called: dict[str, object] = {}

    async def fake_fetch_governance_latitude_metrics(
        _pool,
        *,
        since_days: int = 30,
        min_daily_decisions: int = 50,
    ):
        called["since_days"] = since_days
        called["min_daily_decisions"] = min_daily_decisions
        return {
            "since_days": since_days,
            "generated_at": "2026-02-20T12:00:00Z",
            "eligible_decisions": 100,
            "bridge_eligible_decisions": 40,
            "agent_override_events": 3,
            "bridge_agent_selection_events": 12,
            "deterministic_fallback_events": 20,
            "agent_override_rate": 0.03,
            "bridge_agent_selection_rate": 0.3,
            "fallback_selection_rate": 0.2,
            "fallback_dominance_streak": 0,
            "agent_override_rate_low_7d_alert": False,
            "bridge_agent_selection_rate_low_7d_alert": False,
            "fallback_dominance_streak_alert": False,
            "min_daily_decisions": min_daily_decisions,
            "daily": [
                {
                    "day": "2026-02-20",
                    "eligible_decisions": 100,
                    "fallback_events": 20,
                    "fallback_rate": 0.2,
                    "agent_override_rate": 0.03,
                    "bridge_agent_selection_rate": 0.3,
                }
            ],
            "patch_expiry": {
                "tracked_patches": 1,
                "expiring_within_7d": 1,
                "expired": 0,
                "soonest_expiry": "2026-02-23T00:00:00Z",
            },
        }

    monkeypatch.setattr(main.store, "fetch_governance_latitude_metrics", fake_fetch_governance_latitude_metrics)

    with TestClient(configured_app) as client:
        response = client.get(
            "/admin/metrics/governance-latitude?since_days=14&min_daily_decisions=25",
            headers={"x-admin-token": "test-admin"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert called["since_days"] == 14
    assert called["min_daily_decisions"] == 25
    assert payload["eligible_decisions"] == 100
    assert payload["patch_expiry"]["tracked_patches"] == 1


def test_admin_runtime_ops_state_and_set_level(configured_app) -> None:
    with TestClient(configured_app) as client:
        state_response = client.get("/admin/ops/state", headers={"x-admin-token": "test-admin"})
        assert state_response.status_code == 200
        assert state_response.json()["degradation_level"] == 0

        update_response = client.post(
            "/admin/ops/degradation",
            headers={"x-admin-token": "test-admin"},
            json={"level": 2, "reason": "drill mode", "manual_override": True},
        )
        assert update_response.status_code == 200
        payload = update_response.json()
        assert payload["degradation_level"] == 2
        assert payload["manual_override"] is True
        assert payload["last_reason"] == "drill mode"


def test_admin_runtime_ops_evaluate_alerts_applies_auto_degrade(configured_app, monkeypatch) -> None:
    async def fake_fetch_runtime_slo_dashboard(_pool, since_hours: int = 24 * 28):
        return {
            "since_hours": since_hours,
            "generated_at": "2026-02-20T12:00:00Z",
            "accepted_turns": 100,
            "response_turns": 80,
            "error_turns": 20,
            "turn_success_rate": 80.0,
            "turn_availability": 95.0,
            "turn_latency_p50_ms": 1000.0,
            "turn_latency_p95_ms": 4200.0,
            "turn_latency_p99_ms": 12000.0,
            "replay_validation_pass_rate": 96.0,
            "navigator_fallback_rate": 0.3,
            "legality_reject_rate": 0.1,
            "safety_rewrite_rate": 0.2,
            "agent_latency_ms_p95": {"navigator": 350.0},
            "agent_latency_ms_p99": {"navigator": 500.0},
            "threshold_breaches": [],
            "error_budget": {
                "monthly_accepted_turns": 100,
                "availability_budget_errors": 0.5,
                "success_budget_errors": 1.0,
                "availability_failures_30d": 5,
                "success_failures_30d": 20,
                "availability_consumed_pct": 1000.0,
                "success_consumed_pct": 2000.0,
                "availability_remaining_pct": 0.0,
                "success_remaining_pct": 0.0,
                "burn_windows": [
                    {
                        "window_hours": 1,
                        "threshold_consumption_pct": 10.0,
                        "availability_consumed_pct": 50.0,
                        "success_consumed_pct": 70.0,
                        "availability_burn_rate": 5.0,
                        "success_burn_rate": 7.0,
                        "availability_alert": True,
                        "success_alert": True,
                    }
                ],
            },
        }

    monkeypatch.setattr(main.store, "fetch_runtime_slo_dashboard", fake_fetch_runtime_slo_dashboard)

    with TestClient(configured_app) as client:
        response = client.post(
            "/admin/ops/alerts/evaluate",
            headers={"x-admin-token": "test-admin"},
            json={"since_hours": 48, "auto_apply": True},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["alerts_fired"] > 0
    assert payload["page_alerts"] > 0
    assert payload["current_level"] == 3
    assert payload["state"]["degradation_level"] == 3


def test_submit_returns_agent_timeout_when_ops_capacity_exceeded(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    domain_id = UUID("20000000-0000-0000-0000-000000000002")
    concept_id = UUID("10000000-0000-0000-0000-000000000001")

    configured_app.state.ops_controller = RuntimeOpsController(
        initial_level=3,
        inflight_caps={0: 400, 1: 250, 2: 120, 3: 1},
    )
    acquired = asyncio.run(configured_app.state.ops_controller.try_acquire_turn())
    assert acquired is True

    async def fake_fetch_session(_conn, _session_id):
        return {
            "status": "READY",
            "user_id": TEST_USER_ID,
            "domain_id": domain_id,
            "active_mode": "DIAGNOSTIC",
            "objective_concept_id": concept_id,
        }

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)

    with TestClient(configured_app) as client:
        response = client.post(
            "/submit",
            headers={"x-api-key": TEST_API_KEY},
            json={"session_id": str(session_id), "message": "hello"},
        )

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "agent_timeout"
    assert detail["retryable"] is True

    asyncio.run(configured_app.state.ops_controller.release_turn())


def test_admin_shadow_compare_rejects_without_token(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.post("/admin/shadow/compare", json={"compared_turns": []})

    assert response.status_code == 403
    assert response.json()["detail"] == "Invalid admin token"


def test_admin_shadow_compare_persists_artifact_and_returns_gate_inputs(configured_app, monkeypatch) -> None:
    captured_payload: dict[str, object] = {}

    async def fake_persist_migration_artifact(_pool, *, artifact_type: str, payload: dict, batch_key: str | None = None):
        captured_payload["artifact_type"] = artifact_type
        captured_payload["payload"] = payload
        captured_payload["batch_key"] = batch_key
        return {
            "artifact_id": "11111111-1111-1111-1111-111111111111",
            "artifact_type": artifact_type,
            "batch_key": batch_key,
            "payload": payload,
            "created_at": datetime.now(UTC),
        }

    monkeypatch.setattr(main.store, "persist_migration_artifact", fake_persist_migration_artifact)

    request = {
        "batch_key": "shadow-batch-1",
        "observed_window_days": 14,
        "stability_window_days_required": 14,
        "min_sample_size_required": 2,
        "mode_mix_weights": {
            "learn": 0.2,
            "practice": 0.2,
            "check": 0.2,
            "reflect": 0.2,
            "bridge": 0.2,
        },
        "compared_turns": [
            {
                "turn_id": "t1",
                "mode": "learn",
                "legacy": {"selected_node": "a", "safety_blocked": False, "legality_ok": True},
                "new": {"selected_node": "a", "safety_blocked": False, "legality_ok": True},
            },
            {
                "turn_id": "t2",
                "mode": "practice",
                "legacy": {"selected_node": "b", "safety_blocked": False, "legality_ok": True},
                "new": {"selected_node": "c", "safety_blocked": False, "legality_ok": True},
            },
        ],
    }

    with TestClient(configured_app) as client:
        response = client.post(
            "/admin/shadow/compare",
            headers={"x-admin-token": "test-admin"},
            json=request,
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["artifact_id"] == "11111111-1111-1111-1111-111111111111"
    assert payload["compared_turns"] == 2
    assert payload["hard_divergence_count"] == 0
    assert payload["soft_divergence_count"] == 1
    assert payload["switch_eligible"] is False
    assert captured_payload["artifact_type"] == "shadow_comparison_run"
    assert isinstance(captured_payload["payload"], dict)


def test_admin_shadow_runs_returns_summaries(configured_app, monkeypatch) -> None:
    async def fake_list_migration_artifacts(_pool, *, artifact_type: str | None = None, limit: int = 20):
        return [
            {
                "artifact_id": "11111111-1111-1111-1111-111111111111",
                "artifact_type": artifact_type or "shadow_comparison_run",
                "batch_key": "batch-a",
                "created_at": datetime.now(UTC),
                "payload": {
                    "result": {
                        "compared_turns": 100,
                        "hard_divergence_count": 0,
                        "weighted_soft_divergence_rate_pct": 0.2,
                        "switch_eligible": True,
                    }
                },
            }
        ]

    monkeypatch.setattr(main.store, "list_migration_artifacts", fake_list_migration_artifacts)

    with TestClient(configured_app) as client:
        response = client.get(
            "/admin/shadow/runs?limit=5",
            headers={"x-admin-token": "test-admin"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["runs"]) == 1
    run = payload["runs"][0]
    assert run["artifact_id"] == "11111111-1111-1111-1111-111111111111"
    assert run["switch_eligible"] is True
    assert run["compared_turns"] == 100


def test_admin_health_rejects_without_token(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.get("/admin/health")

    assert response.status_code == 403
    assert response.json()["detail"] == "Invalid admin token"


def test_admin_health_reports_ok(configured_app, monkeypatch) -> None:
    async def fake_db_health(_pool):
        return True

    monkeypatch.setattr(main, "_check_database_health", fake_db_health)

    with TestClient(configured_app) as client:
        response = client.get("/admin/health", headers={"x-admin-token": "test-admin"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database_ok"] is True
    assert payload["llm_ok"] is True
    assert payload["llm_provider"] == "stub"


def test_admin_health_reports_degraded_when_db_unhealthy(configured_app, monkeypatch) -> None:
    async def fake_db_health(_pool):
        return False

    monkeypatch.setattr(main, "_check_database_health", fake_db_health)

    with TestClient(configured_app) as client:
        response = client.get("/admin/health", headers={"x-admin-token": "test-admin"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["database_ok"] is False


def test_admin_health_returns_503_when_not_configured(configured_app) -> None:
    configured_app.state.settings = Settings(database_url="postgresql://unused", admin_token=None)

    with TestClient(configured_app) as client:
        response = client.get("/admin/health", headers={"x-admin-token": "anything"})

    assert response.status_code == 503
    assert response.json()["detail"] == "ADMIN_TOKEN is not configured"


def test_admin_health_reports_degraded_for_unknown_provider(configured_app, monkeypatch) -> None:
    async def fake_db_health(_pool):
        return True

    monkeypatch.setattr(main, "_check_database_health", fake_db_health)
    configured_app.state.settings = Settings(
        database_url="postgresql://unused",
        admin_token="test-admin",
        llm_provider="mystery",
    )

    with TestClient(configured_app) as client:
        response = client.get("/admin/health", headers={"x-admin-token": "test-admin"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["llm_ok"] is False
    assert payload["llm_provider"] == "mystery"


def test_admin_health_ollama_probe_path(configured_app, monkeypatch) -> None:
    async def fake_db_health(_pool):
        return True

    monkeypatch.setattr(main, "_check_database_health", fake_db_health)
    monkeypatch.setattr(main, "_check_ollama_health", lambda *_args, **_kwargs: (False, "offline"))
    configured_app.state.settings = Settings(
        database_url="postgresql://unused",
        admin_token="test-admin",
        llm_provider="ollama",
        ollama_base_url="http://127.0.0.1:11434",
        ollama_model="llama3.1:8b",
        ollama_timeout_seconds=1.0,
    )

    with TestClient(configured_app) as client:
        response = client.get("/admin/health", headers={"x-admin-token": "test-admin"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["llm_ok"] is False
    assert payload["llm_detail"] == "offline"


def test_admin_health_openai_probe_path(configured_app, monkeypatch) -> None:
    async def fake_db_health(_pool):
        return True

    monkeypatch.setattr(main, "_check_database_health", fake_db_health)
    monkeypatch.setattr(main, "_check_openai_health", lambda *_args, **_kwargs: (True, "reachable"))
    configured_app.state.settings = Settings(
        database_url="postgresql://unused",
        admin_token="test-admin",
        llm_provider="openai",
        openai_api_key="sk-test",
        openai_base_url="https://api.openai.com/v1",
        openai_model="gpt-4.1-mini",
        openai_timeout_seconds=1.0,
    )

    with TestClient(configured_app) as client:
        response = client.get("/admin/health", headers={"x-admin-token": "test-admin"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["llm_ok"] is True
    assert payload["llm_provider"] == "openai"
    assert payload["llm_detail"] == "reachable"


def test_create_builder_session_initializes_messages(configured_app, monkeypatch) -> None:
    created_session_id = uuid4()
    appended: list[dict[str, str]] = []

    async def fake_fetch_latest_profile_for_user(_pool, *, user_id):
        assert user_id == TEST_USER_ID
        return LearnerProfile(
            age_band="teen",
            ability_level="foundational",
            writing_fluency="emerging",
            cognitive_style="stepwise",
        )

    async def fake_fetch_subject_context_for_builder(_pool, *, user_id, subject):
        assert user_id == TEST_USER_ID
        assert subject == "science_fundamentals"
        return "existing subject context"

    async def fake_create_builder_session(_pool, *, user_id, subject, profile_snapshot, subject_context):
        assert user_id == TEST_USER_ID
        assert subject == "science_fundamentals"
        assert profile_snapshot["age_band"] == "teen"
        assert subject_context == "existing subject context"
        return {
            "session_id": created_session_id,
            "user_id": TEST_USER_ID,
            "subject": subject,
            "current_stage_index": 0,
            "status": "ACTIVE",
            "profile_snapshot": profile_snapshot,
            "subject_context": subject_context,
            "created_at": "2026-02-17T00:00:00Z",
            "updated_at": "2026-02-17T00:00:00Z",
        }

    async def fake_append_builder_message(_pool, *, session_id, role, stage_key, content):
        appended.append(
            {
                "role": role,
                "stage_key": stage_key,
                "content": content,
                "session_id": str(session_id),
            }
        )
        return None

    async def fake_fetch_builder_session(_pool, *, user_id, session_id):
        assert user_id == TEST_USER_ID
        assert str(session_id) == str(created_session_id)
        return {
            "session_id": session_id,
            "user_id": TEST_USER_ID,
            "subject": "science_fundamentals",
            "current_stage_index": 0,
            "status": "ACTIVE",
            "profile_snapshot": {
                "age_band": "teen",
                "ability_level": "foundational",
                "writing_fluency": "emerging",
                "cognitive_style": "stepwise",
            },
            "subject_context": "existing subject context",
            "created_at": "2026-02-17T00:00:00Z",
            "updated_at": "2026-02-17T00:00:00Z",
            "messages": [
                {
                    "id": idx + 1,
                    "role": msg["role"],
                    "stage_key": msg["stage_key"],
                    "content": msg["content"],
                    "created_at": "2026-02-17T00:00:00Z",
                }
                for idx, msg in enumerate(appended)
            ],
            "artifacts": [],
        }

    monkeypatch.setattr(main.store, "fetch_latest_profile_for_user", fake_fetch_latest_profile_for_user)
    monkeypatch.setattr(main.store, "fetch_subject_context_for_builder", fake_fetch_subject_context_for_builder)
    monkeypatch.setattr(main.store, "create_builder_session", fake_create_builder_session)
    monkeypatch.setattr(main.store, "append_builder_message", fake_append_builder_message)
    monkeypatch.setattr(main.store, "fetch_builder_session", fake_fetch_builder_session)
    monkeypatch.setattr(
        main,
        "builder_initial_system_messages",
        lambda **_kwargs: [
            {"role": "system", "stage_key": "intake", "content": "first"},
            {"role": "system", "stage_key": "intake", "content": "second"},
        ],
    )

    with TestClient(configured_app) as client:
        response = client.post(
            "/builder/sessions",
            headers={"x-api-key": TEST_API_KEY},
            json={"subject": "science_fundamentals"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["subject"] == "science_fundamentals"
    assert payload["profile_snapshot"]["age_band"] == "teen"
    assert payload["subject_context"] == "existing subject context"
    assert len(payload["messages"]) == 2
    assert [item["content"] for item in appended] == ["first", "second"]


def test_post_builder_message_creates_artifact_and_agent_message(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    call_counts = {"fetch": 0}
    append_calls: list[dict[str, str]] = []
    build_calls: dict[str, str] = {}

    base_session = {
        "session_id": session_id,
        "user_id": TEST_USER_ID,
        "subject": "science_fundamentals",
        "current_stage_index": 0,
        "status": "ACTIVE",
        "profile_snapshot": {
            "age_band": "teen",
            "ability_level": "foundational",
            "writing_fluency": "emerging",
            "cognitive_style": "stepwise",
        },
        "subject_context": None,
        "created_at": "2026-02-17T00:00:00Z",
        "updated_at": "2026-02-17T00:00:00Z",
        "messages": [],
        "artifacts": [],
    }

    async def fake_fetch_builder_session(_pool, *, user_id, session_id):
        assert user_id == TEST_USER_ID
        assert str(session_id) == str(base_session["session_id"])
        call_counts["fetch"] += 1
        if call_counts["fetch"] == 1:
            return base_session
        return {
            **base_session,
            "messages": [
                {
                    "id": 1,
                    "role": "user",
                    "stage_key": "intake",
                    "content": "Use short words only.",
                    "created_at": "2026-02-17T00:00:00Z",
                },
                {
                    "id": 2,
                    "role": "agent",
                    "stage_key": "intake",
                    "content": "Drafted Intake brief for science_fundamentals (v1). Review the artifact, then choose Approve Step or Request Revision.",
                    "created_at": "2026-02-17T00:00:00Z",
                },
            ],
            "artifacts": [
                {
                    "artifact_id": uuid4(),
                    "stage_key": "intake",
                    "version": 1,
                    "summary": "Intake brief for science_fundamentals",
                    "content": "artifact body",
                    "profile_snapshot": base_session["profile_snapshot"],
                    "created_at": "2026-02-17T00:00:00Z",
                }
            ],
        }

    async def fake_append_builder_message(_pool, *, session_id, role, stage_key, content):
        append_calls.append({"role": role, "stage_key": stage_key, "content": content})
        return None

    async def fake_fetch_latest_artifacts_by_stage(_pool, *, session_id):
        assert str(session_id) == str(base_session["session_id"])
        return {}

    class _FakeBuilderLLM:
        strict_failures = False

        def generate_builder_artifact(
            self,
            *,
            stage_key,
            stage_title,
            stage_description,
            subject,
            profile,
            subject_context,
            user_message,
            stage_messages,
            latest_artifacts,
        ):
            build_calls["stage_key"] = stage_key
            build_calls["stage_title"] = stage_title
            build_calls["subject"] = subject
            build_calls["user_message"] = user_message
            assert profile.age_band == "teen"
            assert subject_context is None
            assert latest_artifacts == {}
            assert isinstance(stage_messages, list)
            return {"summary": "Intake brief for science_fundamentals", "content": "artifact body"}

    configured_app.state.llm = _FakeBuilderLLM()

    def fail_if_fallback_called(*, stage_key, subject, profile, subject_context, user_message, latest_artifacts):
        build_calls["stage_key"] = stage_key
        build_calls["subject"] = subject
        build_calls["user_message"] = user_message
        raise AssertionError("deterministic fallback should not be used when llm generation succeeds")

    async def fake_create_builder_artifact(_pool, *, session_id, stage_key, summary, content, profile_snapshot):
        assert str(session_id) == str(base_session["session_id"])
        assert stage_key == "intake"
        assert summary == "Intake brief for science_fundamentals"
        assert content == "artifact body"
        assert profile_snapshot["age_band"] == "teen"
        return {
            "artifact_id": uuid4(),
            "stage_key": stage_key,
            "version": 1,
            "summary": summary,
            "content": content,
            "profile_snapshot": profile_snapshot,
            "created_at": "2026-02-17T00:00:00Z",
        }

    monkeypatch.setattr(main.store, "fetch_builder_session", fake_fetch_builder_session)
    monkeypatch.setattr(main.store, "append_builder_message", fake_append_builder_message)
    monkeypatch.setattr(main.store, "fetch_latest_artifacts_by_stage", fake_fetch_latest_artifacts_by_stage)
    monkeypatch.setattr(main, "build_builder_artifact", fail_if_fallback_called)
    monkeypatch.setattr(main.store, "create_builder_artifact", fake_create_builder_artifact)

    with TestClient(configured_app) as client:
        response = client.post(
            f"/builder/sessions/{session_id}/message",
            headers={"x-api-key": TEST_API_KEY},
            json={"message": "Use short words only."},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["current_stage_index"] == 0
    assert payload["artifacts"][0]["stage_key"] == "intake"
    assert build_calls["stage_key"] == "intake"
    assert build_calls["stage_title"] == "Intake"
    assert build_calls["subject"] == "science_fundamentals"
    assert build_calls["user_message"] == "Use short words only."
    assert [call["role"] for call in append_calls] == ["user", "agent"]


def test_post_builder_message_falls_back_when_builder_generation_fails(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    fetch_count = {"value": 0}

    class _FailingBuilderLLM:
        strict_failures = False

        def generate_builder_artifact(self, **_kwargs):
            raise RuntimeError("builder provider offline")

    configured_app.state.llm = _FailingBuilderLLM()

    session_payload = {
        "session_id": session_id,
        "user_id": TEST_USER_ID,
        "subject": "science_fundamentals",
        "current_stage_index": 0,
        "status": "ACTIVE",
        "profile_snapshot": {
            "age_band": "teen",
            "ability_level": "foundational",
            "writing_fluency": "emerging",
            "cognitive_style": "stepwise",
        },
        "subject_context": "existing context",
        "created_at": "2026-02-17T00:00:00Z",
        "updated_at": "2026-02-17T00:00:00Z",
        "messages": [],
        "artifacts": [],
    }

    async def fake_fetch_builder_session(_pool, *, user_id, session_id):
        assert user_id == TEST_USER_ID
        fetch_count["value"] += 1
        if fetch_count["value"] == 1:
            return session_payload
        return {
            **session_payload,
            "artifacts": [
                {
                    "artifact_id": uuid4(),
                    "stage_key": "intake",
                    "version": 1,
                    "summary": "Fallback summary",
                    "content": "Fallback content",
                    "profile_snapshot": session_payload["profile_snapshot"],
                    "created_at": "2026-02-17T00:00:00Z",
                }
            ],
        }

    async def fake_append_builder_message(_pool, **_kwargs):
        return None

    async def fake_fetch_latest_artifacts_by_stage(_pool, *, session_id):
        return {}

    async def fake_create_builder_artifact(_pool, *, session_id, stage_key, summary, content, profile_snapshot):
        assert summary == "Fallback summary"
        assert content == "Fallback content"
        return {
            "artifact_id": uuid4(),
            "stage_key": stage_key,
            "version": 1,
            "summary": summary,
            "content": content,
            "profile_snapshot": profile_snapshot,
            "created_at": "2026-02-17T00:00:00Z",
        }

    def fake_build_builder_artifact(*, stage_key, subject, profile, subject_context, user_message, latest_artifacts):
        assert stage_key == "intake"
        assert subject == "science_fundamentals"
        assert profile.age_band == "teen"
        assert subject_context == "existing context"
        assert user_message == "short message"
        assert latest_artifacts == {}
        return "Fallback summary", "Fallback content"

    monkeypatch.setattr(main.store, "fetch_builder_session", fake_fetch_builder_session)
    monkeypatch.setattr(main.store, "append_builder_message", fake_append_builder_message)
    monkeypatch.setattr(main.store, "fetch_latest_artifacts_by_stage", fake_fetch_latest_artifacts_by_stage)
    monkeypatch.setattr(main.store, "create_builder_artifact", fake_create_builder_artifact)
    monkeypatch.setattr(main, "build_builder_artifact", fake_build_builder_artifact)

    with TestClient(configured_app) as client:
        response = client.post(
            f"/builder/sessions/{session_id}/message",
            headers={"x-api-key": TEST_API_KEY},
            json={"message": "short message"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["artifacts"][0]["summary"] == "Fallback summary"


def test_post_builder_message_returns_503_when_builder_generation_fails_in_strict_mode(
    configured_app,
    monkeypatch,
) -> None:
    session_id = uuid4()

    class _FailingStrictBuilderLLM:
        strict_failures = True

        def generate_builder_artifact(self, **_kwargs):
            raise RuntimeError("builder provider offline")

    configured_app.state.llm = _FailingStrictBuilderLLM()

    async def fake_fetch_builder_session(_pool, *, user_id, session_id):
        assert user_id == TEST_USER_ID
        return {
            "session_id": session_id,
            "user_id": TEST_USER_ID,
            "subject": "science_fundamentals",
            "current_stage_index": 0,
            "status": "ACTIVE",
            "profile_snapshot": {},
            "subject_context": None,
            "created_at": "2026-02-17T00:00:00Z",
            "updated_at": "2026-02-17T00:00:00Z",
            "messages": [],
            "artifacts": [],
        }

    async def fake_append_builder_message(_pool, **_kwargs):
        return None

    async def fake_fetch_latest_artifacts_by_stage(_pool, *, session_id):
        return {}

    monkeypatch.setattr(main.store, "fetch_builder_session", fake_fetch_builder_session)
    monkeypatch.setattr(main.store, "append_builder_message", fake_append_builder_message)
    monkeypatch.setattr(main.store, "fetch_latest_artifacts_by_stage", fake_fetch_latest_artifacts_by_stage)

    with TestClient(configured_app) as client:
        response = client.post(
            f"/builder/sessions/{session_id}/message",
            headers={"x-api-key": TEST_API_KEY},
            json={"message": "short message"},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Builder generation failed while strict LLM mode is enabled."


def test_post_builder_message_injects_carry_forward_inputs_for_later_stages(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    fetch_count = {"value": 0}
    created: dict[str, object] = {}

    class _BuilderLLM:
        strict_failures = False

        def generate_builder_artifact(self, **_kwargs):
            return {
                "summary": "Concept map draft",
                "content": "## Stage Goal\nMap core concepts.\n\n## Proposed Output\n1. A\n\n## Acceptance Checks\n1. B\n\n## Next Action\n1. C",
            }

    configured_app.state.llm = _BuilderLLM()

    session_payload = {
        "session_id": session_id,
        "user_id": TEST_USER_ID,
        "subject": "science_fundamentals",
        "current_stage_index": 1,
        "status": "ACTIVE",
        "profile_snapshot": {
            "age_band": "teen",
            "ability_level": "foundational",
            "writing_fluency": "emerging",
            "cognitive_style": "stepwise",
        },
        "subject_context": None,
        "created_at": "2026-02-17T00:00:00Z",
        "updated_at": "2026-02-17T00:00:00Z",
        "messages": [],
        "artifacts": [],
    }

    async def fake_fetch_builder_session(_pool, *, user_id, session_id):
        assert user_id == TEST_USER_ID
        fetch_count["value"] += 1
        if fetch_count["value"] == 1:
            return session_payload
        return {
            **session_payload,
            "messages": [
                {
                    "id": 1,
                    "role": "user",
                    "stage_key": "concept_map",
                    "content": "Use prior intake.",
                    "created_at": "2026-02-17T00:00:00Z",
                }
            ],
            "artifacts": [created],
        }

    async def fake_append_builder_message(_pool, **_kwargs):
        return None

    async def fake_fetch_latest_artifacts_by_stage(_pool, *, session_id):
        return {
            "intake": {
                "artifact_id": uuid4(),
                "stage_key": "intake",
                "version": 1,
                "summary": "Intake summary",
                "content": "Intake body",
                "profile_snapshot": {},
                "created_at": "2026-02-17T00:00:00Z",
            }
        }

    async def fake_create_builder_artifact(_pool, *, session_id, stage_key, summary, content, profile_snapshot):
        assert stage_key == "concept_map"
        assert "## Carried Forward Inputs" in content
        assert "intake v1: Intake summary" in content
        created.update(
            {
                "artifact_id": uuid4(),
                "stage_key": stage_key,
                "version": 1,
                "summary": summary,
                "content": content,
                "profile_snapshot": profile_snapshot,
                "created_at": "2026-02-17T00:00:00Z",
            }
        )
        return created

    monkeypatch.setattr(main.store, "fetch_builder_session", fake_fetch_builder_session)
    monkeypatch.setattr(main.store, "append_builder_message", fake_append_builder_message)
    monkeypatch.setattr(main.store, "fetch_latest_artifacts_by_stage", fake_fetch_latest_artifacts_by_stage)
    monkeypatch.setattr(main.store, "create_builder_artifact", fake_create_builder_artifact)

    with TestClient(configured_app) as client:
        response = client.post(
            f"/builder/sessions/{session_id}/message",
            headers={"x-api-key": TEST_API_KEY},
            json={"message": "Use prior intake."},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["artifacts"][0]["stage_key"] == "concept_map"
    assert "## Carried Forward Inputs" in payload["artifacts"][0]["content"]


def test_delete_builder_session_removes_owned_session(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    called: dict[str, object] = {}

    async def fake_delete_builder_session(_pool, *, user_id, session_id):
        called["user_id"] = user_id
        called["session_id"] = session_id
        return True

    monkeypatch.setattr(main.store, "delete_builder_session", fake_delete_builder_session)

    with TestClient(configured_app) as client:
        response = client.delete(
            f"/builder/sessions/{session_id}",
            headers={"x-api-key": TEST_API_KEY},
        )

    assert response.status_code == 200
    assert response.json() == {"deleted_session_id": str(session_id)}
    assert called["user_id"] == TEST_USER_ID
    assert str(called["session_id"]) == str(session_id)


def test_delete_builder_session_returns_404_when_not_found(configured_app, monkeypatch) -> None:
    session_id = uuid4()

    async def fake_delete_builder_session(_pool, *, user_id, session_id):
        assert user_id == TEST_USER_ID
        return False

    monkeypatch.setattr(main.store, "delete_builder_session", fake_delete_builder_session)

    with TestClient(configured_app) as client:
        response = client.delete(
            f"/builder/sessions/{session_id}",
            headers={"x-api-key": TEST_API_KEY},
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Builder session not found"


def test_builder_decision_requires_artifact_before_approval(configured_app, monkeypatch) -> None:
    session_id = uuid4()

    async def fake_fetch_builder_session(_pool, *, user_id, session_id):
        assert user_id == TEST_USER_ID
        return {
            "session_id": session_id,
            "user_id": TEST_USER_ID,
            "subject": "science_fundamentals",
            "current_stage_index": 0,
            "status": "ACTIVE",
            "profile_snapshot": {},
            "subject_context": None,
            "created_at": "2026-02-17T00:00:00Z",
            "updated_at": "2026-02-17T00:00:00Z",
            "messages": [],
            "artifacts": [],
        }

    async def fake_fetch_latest_artifacts_by_stage(_pool, *, session_id):
        return {}

    monkeypatch.setattr(main.store, "fetch_builder_session", fake_fetch_builder_session)
    monkeypatch.setattr(main.store, "fetch_latest_artifacts_by_stage", fake_fetch_latest_artifacts_by_stage)

    with TestClient(configured_app) as client:
        response = client.post(
            f"/builder/sessions/{session_id}/decision",
            headers={"x-api-key": TEST_API_KEY},
            json={"decision": "APPROVE"},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Generate at least one draft before approval."


def test_admin_curriculum_import_rejects_without_token(configured_app) -> None:
    with TestClient(configured_app) as client:
        response = client.post(
            "/admin/curriculum-specs/import",
            json={
                "document_format": "yaml",
                "document": "spec_version: '0.1.1'\ncurriculum_id: calc-101\ncurriculum_version: 1\nname: Test\nnodes: []\nedges: []\n",
            },
        )
    assert response.status_code == 403


def test_admin_curriculum_import_persists_normalized_spec(configured_app, monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_persist_curriculum_spec(_pool, *, payload, source_format):
        captured["payload"] = payload
        captured["source_format"] = source_format
        return {
            "curriculum_id": payload["curriculum_id"],
            "curriculum_version": payload["curriculum_version"],
            "spec_version": payload["spec_version"],
            "source_format": source_format,
            "payload": payload,
            "imported_at": datetime.now(UTC),
            "already_present": False,
        }

    monkeypatch.setattr(main.store, "persist_curriculum_spec", fake_persist_curriculum_spec)

    doc = """
spec_version: "0.1.1"
curriculum_id: "calc-101"
curriculum_version: 1
name: "Calculus"
nodes:
  - id: "limit-intuition"
    kind: knowledge
    label: "Limit intuition"
  - id: "ex-limit-intuition"
    kind: exercise
    label: "Practice limits"
edges:
  - id: "e1"
    relation: assessed_by
    source: "limit-intuition"
    target: "ex-limit-intuition"
  - id: "e2"
    relation: practices
    source: "ex-limit-intuition"
    target: "limit-intuition"
"""
    with TestClient(configured_app) as client:
        response = client.post(
            "/admin/curriculum-specs/import",
            headers={"x-admin-token": "test-admin"},
            json={"document_format": "yaml", "document": doc},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["curriculum_id"] == "calc-101"
    assert payload["curriculum_version"] == 1
    assert payload["persisted"] is True
    assert payload["already_present"] is False
    assert payload["warnings"] == []
    assert captured["source_format"] == "yaml"
    assert isinstance(captured["payload"], dict)


def test_admin_curriculum_import_requires_prior_for_version_gt_one(configured_app, monkeypatch) -> None:
    async def fake_fetch_curriculum_spec(_pool, *, curriculum_id, curriculum_version):
        return None

    monkeypatch.setattr(main.store, "fetch_curriculum_spec", fake_fetch_curriculum_spec)

    doc = """
spec_version: "0.1.1"
curriculum_id: "calc-101"
curriculum_version: 2
name: "Calculus v2"
lineage:
  from_curriculum_version: 1
  mappings:
    - type: unchanged
      from: "limit-intuition"
      to: ["limit-intuition"]
nodes:
  - id: "limit-intuition"
    kind: knowledge
    label: "Limit intuition"
edges: []
"""
    with TestClient(configured_app) as client:
        response = client.post(
            "/admin/curriculum-specs/import",
            headers={"x-admin-token": "test-admin"},
            json={"document_format": "yaml", "document": doc},
        )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["stage"] == "semantic_validation"
    assert any(issue["code"] == "LINEAGE_PRIOR_SPEC_REQUIRED" for issue in detail["errors"])


def test_admin_curriculum_export_returns_requested_format(configured_app, monkeypatch) -> None:
    async def fake_fetch_curriculum_spec(_pool, *, curriculum_id, curriculum_version):
        assert curriculum_id == "calc-101"
        assert curriculum_version == 1
        return {
            "curriculum_id": "calc-101",
            "curriculum_version": 1,
            "spec_version": "0.1.1",
            "source_format": "yaml",
            "payload": {
                "spec_version": "0.1.1",
                "curriculum_id": "calc-101",
                "curriculum_version": 1,
                "name": "Calculus",
                "nodes": [],
                "edges": [],
            },
            "imported_at": datetime.now(UTC),
        }

    monkeypatch.setattr(main.store, "fetch_curriculum_spec", fake_fetch_curriculum_spec)

    with TestClient(configured_app) as client:
        response = client.get(
            "/admin/curriculum-specs/calc-101/versions/1?document_format=yaml",
            headers={"x-admin-token": "test-admin"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["curriculum_id"] == "calc-101"
    assert payload["document_format"] == "yaml"
    assert "curriculum_id: calc-101" in payload["document"]
