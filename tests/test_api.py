from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm import StubLLMService
from app.lock import SessionTurnLock
from app.main import app, events
from app.schemas import TurnBrief
from app.sse import SSEBroker
from app import main

TEST_API_KEY = "test-api-key"
TEST_USER_ID = UUID("00000000-0000-0000-0000-000000000123")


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


def test_submit_streams_expected_events(configured_app, monkeypatch) -> None:
    session_id = uuid4()
    concept_id = UUID("10000000-0000-0000-0000-000000000001")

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

    async def fake_set_session_status(_pool, _session_id, _status):
        return None

    async def fake_apply_background_updates(**_kwargs):
        return None

    monkeypatch.setattr(main.store, "fetch_session", fake_fetch_session)
    monkeypatch.setattr(main.store, "append_dialogue_turn", fake_append_dialogue_turn)
    monkeypatch.setattr(main.store, "build_turn_brief", fake_build_turn_brief)
    monkeypatch.setattr(main.store, "set_session_status", fake_set_session_status)
    monkeypatch.setattr(main.store, "apply_background_updates", fake_apply_background_updates)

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
    assert "data: EVALUATING" in body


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
