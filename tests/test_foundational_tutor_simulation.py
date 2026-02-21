from __future__ import annotations

import json
import os
import ssl
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

import certifi
import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings
from app.llm import StubLLMService
from app.lock import SessionTurnLock
from app.main import app
from app.runtime_ops import RuntimeOpsController
from app.schemas import TurnBrief
from app.sse import SSEBroker

TEST_API_KEY = "test-api-key"
TEST_USER_ID = UUID("00000000-0000-0000-0000-000000000123")
TEST_DOMAIN_ID = UUID("20000000-0000-0000-0000-000000000002")
TEST_OBJECTIVE_ID = UUID("10000000-0000-0000-0000-000000000001")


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


@dataclass
class _HarnessState:
    sequence_no: int = 0
    mastery: float = 0.0
    commits: list[dict[str, Any]] = field(default_factory=list)
    tutor_messages: list[str] = field(default_factory=list)


def _extract_tutor_chunks(stream_body: str) -> str:
    chunks: list[str] = []
    current_event: str | None = None
    for raw_line in stream_body.splitlines():
        line = raw_line.strip()
        if line.startswith("event: "):
            current_event = line[len("event: ") :].strip()
            continue
        if line.startswith("data: ") and current_event == "tutor_chunk":
            chunks.append(line[len("data: ") :])
    return " ".join(part for part in chunks if part).strip()


def _run_submit_turn(client: TestClient, *, session_id: UUID, message: str) -> str:
    with client.stream(
        "POST",
        "/submit",
        headers={"x-api-key": TEST_API_KEY},
        json={"session_id": str(session_id), "message": message},
    ) as response:
        body = "".join(response.iter_text())
    assert response.status_code == 200
    assert "event: tutor_chunk" in body
    assert "event: tutor_complete" in body
    return body


def _stub_learner_reply(*, tutor_message: str, turn_index: int) -> str:
    if turn_index == 0:
        return "Can you explain inference with a simple example?"
    if "example" in tutor_message.lower():
        return "Inference uses evidence to support a conclusion in one clear sentence."
    return "Inference is connecting clues to the most likely conclusion."


def _openai_learner_reply(tutor_message: str) -> str:
    api_key = (os.getenv("LIVE_LEARNER_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("LIVE_LEARNER_OPENAI_API_KEY (or OPENAI_API_KEY) is required for llm_live test")

    base_url = (os.getenv("LIVE_LEARNER_OPENAI_BASE_URL") or "https://api.openai.com/v1").strip()
    model = (os.getenv("LIVE_LEARNER_OPENAI_MODEL") or "gpt-4.1-mini").strip()
    timeout_seconds = float(os.getenv("LIVE_LEARNER_OPENAI_TIMEOUT_SECONDS", "20"))
    url = urljoin(base_url.rstrip("/") + "/", "chat/completions")
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are impersonating a human learner in a tutoring chat. "
                    "Reply with exactly 1-2 plain sentences, no bullet points, no markdown. "
                    "Do not ask a question. Use first-person learner voice."
                ),
            },
            {
                "role": "user",
                "content": (
                    "Tutor message:\n"
                    f"{tutor_message}\n\n"
                    "Write the learner's next reply."
                ),
            },
        ],
        "temperature": 0.0,
    }
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    ssl_context = ssl.create_default_context(cafile=certifi.where())
    try:
        with urlopen(request, timeout=timeout_seconds, context=ssl_context) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        raise RuntimeError(f"OpenAI learner simulation request failed: HTTP {exc.code}") from None
    except URLError as exc:
        raise RuntimeError(f"OpenAI learner simulation request failed: {exc.reason}") from None
    envelope = json.loads(body)
    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("OpenAI learner simulation response missing choices")
    content = choices[0].get("message", {}).get("content")
    if isinstance(content, list):
        text = "".join(
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        ).strip()
    else:
        text = str(content or "").strip()
    if not text:
        raise RuntimeError("OpenAI learner simulation returned empty content")
    return text.replace("?", ".")


@pytest.fixture
def foundational_runtime_app(monkeypatch):
    state = _HarnessState()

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
            return {"id": TEST_USER_ID, "display_name": "Sim User"}
        return None

    async def fake_fetch_session(_conn, _session_id):
        return {
            "status": "READY",
            "user_id": TEST_USER_ID,
            "domain_id": TEST_DOMAIN_ID,
            "active_mode": "DIAGNOSTIC",
            "objective_concept_id": TEST_OBJECTIVE_ID,
        }

    async def fake_append_dialogue_turn(_pool, _session_id, role: str, content: str):
        if role == "tutor":
            state.tutor_messages.append(content)
        return None

    async def fake_build_turn_brief(_pool, _session_id, fatigue_signal: bool):
        return TurnBrief(
            age_band="adult",
            current_objective=TEST_OBJECTIVE_ID,
            active_mode="DIAGNOSTIC",
            mastery_snapshot={str(TEST_OBJECTIVE_ID): state.mastery},
            recent_errors=[],
            scaffolding_level=2 if fatigue_signal else 1,
            fatigue_level=0.7 if fatigue_signal else 0.1,
            recent_dialogue=[],
        )

    async def fake_set_session_tutor_plan(
        _pool,
        *,
        session_id,
        action=None,
        subtopic=None,
        rationale=None,
    ):
        return {"session_id": session_id, "action": action, "subtopic": subtopic, "rationale": rationale}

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
                {"id": str(TEST_OBJECTIVE_ID), "kind": "knowledge", "label": "Inference"},
            ],
            "edges": [],
        }

    async def fake_fetch_timeline_last_sequence_no(_pool, *, learner_id, curriculum_id):
        assert learner_id == str(TEST_USER_ID)
        assert curriculum_id == str(TEST_DOMAIN_ID)
        return state.sequence_no

    async def fake_resolve_content_unit(*_args, **_kwargs):
        return {
            "status": "ok",
            "source": "published",
            "content_unit": {
                "content_unit_id": "content-inference-v1",
                "curriculum_version": 1,
                "node_id": str(TEST_OBJECTIVE_ID),
                "mode": "learn",
                "locale": "en-US",
                "readability_profile": "default_13",
                "content_version": 1,
                "body": {"explanation_blocks": [{"id": "b1", "text": "Inference links clues to conclusions."}]},
                "integrity": {"canonical_hash": "hash-1"},
                "provenance": {"generation_policy_version": "gen-v1"},
            },
            "resolution": {
                "cross_language_fallback": False,
                "attempts": [],
            },
        }

    async def fake_record_runtime_turn_telemetry(_pool, **kwargs):
        return dict(kwargs)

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
        state.commits.append(
            {
                "turn_id": turn_id,
                "learner_id": learner_id,
                "curriculum_id": curriculum_id,
                "current_curriculum_version": current_curriculum_version,
                "as_of": as_of,
                "response_payload": response_payload,
                "events_to_append": events_to_append,
                "decision_trace": decision_trace,
            }
        )
        for event in events_to_append:
            if str(event.get("event_type")) == "attempt":
                state.mastery = min(1.0, state.mastery + 0.2)
        state.sequence_no += len(events_to_append)
        return {"turn_id": turn_id, "events": events_to_append, "trace": decision_trace}

    monkeypatch.setattr(main.store, "get_user_by_api_key", fake_get_user_by_api_key)
    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "append_dialogue_turn", fake_append_dialogue_turn)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)
    monkeypatch.setattr(main.store, "set_session_tutor_plan", fake_set_session_tutor_plan)
    monkeypatch.setattr(main.store, "set_session_status", fake_set_session_status)
    monkeypatch.setattr(main.store, "apply_background_updates", fake_apply_background_updates)
    monkeypatch.setattr(main.store, "fetch_runtime_curriculum_spec", fake_fetch_runtime_curriculum_spec)
    monkeypatch.setattr(main.store, "resolve_content_unit", fake_resolve_content_unit)
    monkeypatch.setattr(main.store, "record_runtime_turn_telemetry", fake_record_runtime_turn_telemetry)
    monkeypatch.setattr(main, "fetch_timeline_last_sequence_no", fake_fetch_timeline_last_sequence_no)
    monkeypatch.setattr(main, "commit_tutor_turn", fake_commit_tutor_turn)
    return app, state


def test_foundational_stub_learner_simulation_validates_submit_contract(foundational_runtime_app) -> None:
    runtime_app, harness = foundational_runtime_app
    session_id = uuid4()
    tutor_text = "Let's start with one clear inference idea."

    with TestClient(runtime_app) as client:
        for turn_index in range(3):
            learner_message = _stub_learner_reply(tutor_message=tutor_text, turn_index=turn_index)
            stream_body = _run_submit_turn(client, session_id=session_id, message=learner_message)
            tutor_text = _extract_tutor_chunks(stream_body)
            assert tutor_text

    assert len(harness.commits) == 3
    assert harness.mastery > 0.0
    for commit in harness.commits:
        payload = commit["response_payload"]
        assert isinstance(payload, dict)
        assert payload["explicit_next_action"] in payload["options"]
        events = commit["events_to_append"]
        assert isinstance(events, list)
        assert len(events) <= 2
        for event in events:
            assert str(event.get("event_type")) in {"attempt", "hint", "skip", "bridge", "reflection"}
        trace = commit["decision_trace"]
        assert isinstance(trace, dict)
        assert trace.get("view_basis", {}).get("as_of")
        assert isinstance(trace.get("view_basis", {}).get("last_event_sequence_no"), int)

    first_turn_types = [str(item.get("event_type")) for item in harness.commits[0]["events_to_append"]]
    assert "hint" in first_turn_types
    all_event_types = {
        str(event.get("event_type"))
        for commit in harness.commits
        for event in commit["events_to_append"]
    }
    assert "attempt" in all_event_types


@pytest.mark.llm_live
def test_foundational_live_llm_learner_simulation_validates_submit_contract(foundational_runtime_app) -> None:
    enabled = (os.getenv("RUN_LIVE_LEARNER_TESTS") or "").strip().lower() in {"1", "true", "yes", "on"}
    if not enabled:
        pytest.skip("Set RUN_LIVE_LEARNER_TESTS=1 to enable live LLM learner simulation tests")

    runtime_app, harness = foundational_runtime_app
    session_id = uuid4()
    tutor_text = "Let's begin by explaining inference simply."

    with TestClient(runtime_app) as client:
        first_stream = _run_submit_turn(
            client,
            session_id=session_id,
            message="Can you teach me inference in a simple way?",
        )
        tutor_text = _extract_tutor_chunks(first_stream)
        assert tutor_text

        for _ in range(2):
            learner_message = _openai_learner_reply(tutor_text)
            assert learner_message
            stream_body = _run_submit_turn(client, session_id=session_id, message=learner_message)
            tutor_text = _extract_tutor_chunks(stream_body)
            assert tutor_text

    assert len(harness.commits) == 3
    assert any(
        str(event.get("event_type")) == "attempt"
        for commit in harness.commits
        for event in commit["events_to_append"]
    )
