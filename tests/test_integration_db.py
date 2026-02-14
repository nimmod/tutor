from __future__ import annotations

import os
import time
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from app.main import app
from app import store

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def force_stub_llm(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "stub")
    monkeypatch.setenv("ADMIN_TOKEN", "integration-admin")


@pytest.fixture(scope="session")
def database_url() -> str:
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        pytest.skip("DATABASE_URL not set; skipping integration tests")
    return value


@pytest_asyncio.fixture
async def db_pool(database_url: str):
    try:
        pool = await asyncpg.create_pool(dsn=database_url, min_size=1, max_size=4)
    except Exception as exc:  # pragma: no cover - environment-dependent
        pytest.skip(f"Could not connect to Postgres: {exc}")

    schema_sql = Path("sql/001_init.sql").read_text(encoding="utf-8")
    async with pool.acquire() as conn:
        await conn.execute(schema_sql)
        await conn.execute(
            """
            TRUNCATE TABLE
              dialogue_turns,
              retrieval_queue,
              attempts,
              session_state,
              learner_state,
              concept_edges,
              concepts,
              domains,
              users
            RESTART IDENTITY CASCADE
            """
        )

    try:
        yield pool
    finally:
        await pool.close()


@pytest.fixture
def client(db_pool):
    with TestClient(app) as test_client:
        yield test_client


def _wait_ready(test_client: TestClient, session_id: str, timeout_s: float = 3.0) -> dict:
    start = time.time()
    while (time.time() - start) < timeout_s:
        response = test_client.get(
            f"/session/{session_id}/state",
            headers={"x-api-key": _api_key(test_client)},
        )
        assert response.status_code == 200
        state = response.json()
        if state["status"] == "READY":
            return state
        time.sleep(0.05)
    raise AssertionError("session did not return to READY in time")


def _submit_stream(test_client: TestClient, payload: dict) -> str:
    with test_client.stream(
        "POST",
        "/submit",
        headers={"x-api-key": _api_key(test_client)},
        json=payload,
    ) as response:
        assert response.status_code == 200
        return "".join(response.iter_text())


def _api_key(test_client: TestClient) -> str:
    value = getattr(test_client, "_api_key", None)
    assert isinstance(value, str)
    return value


def _register_user(test_client: TestClient, name: str = "Integration User") -> str:
    response = test_client.post("/auth/register", json={"display_name": name})
    assert response.status_code == 200
    api_key = response.json()["api_key"]
    setattr(test_client, "_api_key", api_key)
    return api_key


def test_learning_turn_updates_mastery_and_version(client: TestClient) -> None:
    _register_user(client)
    bootstrap = client.post(
        "/session/bootstrap",
        headers={"x-api-key": _api_key(client)},
        json={"subject": "Algebra Foundations"},
    )
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]

    initial = client.get(
        f"/session/{session_id}/state",
        headers={"x-api-key": _api_key(client)},
    ).json()
    assert initial["domain_name"] == "Algebra Foundations"

    stream_body = _submit_stream(
        client,
        {
            "session_id": session_id,
            "message": "This answer is intentionally long so the evaluator marks it successful and updates mastery.",
        },
    )
    assert "event: tutor_chunk" in stream_body
    assert "event: tutor_complete" in stream_body
    assert "data: EVALUATING" in stream_body

    updated = _wait_ready(client, session_id)
    assert updated["version"] > initial["version"]
    assert updated["objective_mastery"] > initial["objective_mastery"]


def test_fatigue_turn_does_not_change_mastery(client: TestClient) -> None:
    _register_user(client)
    bootstrap = client.post("/session/bootstrap", headers={"x-api-key": _api_key(client)})
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]

    _submit_stream(
        client,
        {
            "session_id": session_id,
            "message": "Establish baseline mastery before sending fatigue signal with a learning turn.",
        },
    )
    learned = _wait_ready(client, session_id)

    fatigue_body = _submit_stream(
        client,
        {
            "session_id": session_id,
            "message": "",
            "signal": "FATIGUE",
        },
    )
    assert "data: EVALUATING" in fatigue_body

    after_fatigue = _wait_ready(client, session_id)
    assert after_fatigue["objective_mastery"] == learned["objective_mastery"]
    assert after_fatigue["version"] > learned["version"]


def test_admin_health_endpoint_reports_ok(client: TestClient) -> None:
    response = client.get("/admin/health", headers={"x-admin-token": "integration-admin"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database_ok"] is True
    assert payload["llm_ok"] is True
    assert payload["llm_provider"] == "stub"


def test_subject_delete_endpoint_deactivates_user_subject_tree(client: TestClient) -> None:
    _register_user(client)
    headers = {"x-api-key": _api_key(client)}

    create_parent = client.post("/subjects", headers=headers, json={"name": "Early Buddhism"})
    assert create_parent.status_code == 200
    parent = create_parent.json()["subject"]

    create_child = client.post(
        "/subjects",
        headers=headers,
        json={"name": "Evolution of Buddhism in the East", "parent_subject_id": parent["subject_id"]},
    )
    assert create_child.status_code == 200

    delete_response = client.delete(f"/subjects/{parent['subject_id']}", headers=headers)
    assert delete_response.status_code == 200
    deleted_subject_ids = delete_response.json()["deleted_subject_ids"]
    assert parent["subject_id"] in deleted_subject_ids
    assert create_child.json()["subject"]["subject_id"] in deleted_subject_ids

    list_response = client.get("/subjects", headers=headers)
    assert list_response.status_code == 200
    names = {subject["name"] for subject in list_response.json()["subjects"]}
    assert "Early Buddhism" not in names
    assert "Evolution of Buddhism in the East" not in names

    bootstrap_deleted = client.post(
        "/session/bootstrap",
        headers=headers,
        json={"subject": "Early Buddhism"},
    )
    assert bootstrap_deleted.status_code == 400
    assert bootstrap_deleted.json()["detail"] == "Unknown subject: Early Buddhism"


def test_subject_delete_endpoint_rejects_default_subject(client: TestClient) -> None:
    _register_user(client)
    headers = {"x-api-key": _api_key(client)}

    list_response = client.get("/subjects", headers=headers)
    assert list_response.status_code == 200
    default_subject = next((s for s in list_response.json()["subjects"] if s["name"] == "General Reasoning"), None)
    assert default_subject is not None

    delete_response = client.delete(f"/subjects/{default_subject['subject_id']}", headers=headers)
    assert delete_response.status_code == 400
    assert delete_response.json()["detail"] == "Only your user-defined subjects can be deleted"


def test_subject_can_be_recreated_after_delete_for_same_user(client: TestClient) -> None:
    _register_user(client)
    headers = {"x-api-key": _api_key(client)}

    create_parent = client.post("/subjects", headers=headers, json={"name": "Early Buddhism"})
    assert create_parent.status_code == 200
    subject_id = create_parent.json()["subject"]["subject_id"]

    delete_response = client.delete(f"/subjects/{subject_id}", headers=headers)
    assert delete_response.status_code == 200

    recreate_parent = client.post("/subjects", headers=headers, json={"name": "Early Buddhism"})
    assert recreate_parent.status_code == 200
    recreated = recreate_parent.json()["subject"]
    assert recreated["name"] == "Early Buddhism"
    assert recreated["subject_id"] == subject_id

    list_response = client.get("/subjects", headers=headers)
    assert list_response.status_code == 200
    names = {subject["name"] for subject in list_response.json()["subjects"]}
    assert "Early Buddhism" in names


def test_two_users_can_create_same_subject_name(client: TestClient) -> None:
    first = client.post("/auth/register", json={"display_name": "User One"})
    assert first.status_code == 200
    first_key = first.json()["api_key"]

    second = client.post("/auth/register", json={"display_name": "User Two"})
    assert second.status_code == 200
    second_key = second.json()["api_key"]

    first_create = client.post(
        "/subjects",
        headers={"x-api-key": first_key},
        json={"name": "Early Buddhism"},
    )
    assert first_create.status_code == 200

    second_create = client.post(
        "/subjects",
        headers={"x-api-key": second_key},
        json={"name": "Early Buddhism"},
    )
    assert second_create.status_code == 200

    first_subject_id = first_create.json()["subject"]["subject_id"]
    second_subject_id = second_create.json()["subject"]["subject_id"]
    assert first_subject_id != second_subject_id


def test_subject_context_persists_and_updates(client: TestClient) -> None:
    _register_user(client)
    headers = {"x-api-key": _api_key(client)}

    create_response = client.post(
        "/subjects",
        headers=headers,
        json={
            "name": "Early Buddhism",
            "definition": "Buddhist movements and teachings from early schools.",
            "scope_kind": "Thought and history",
            "source_notes": "Prefer Pali canon plus archaeology.",
            "context_notes": "Focus on chronology and doctrinal contrast.",
        },
    )
    assert create_response.status_code == 200
    created = create_response.json()["subject"]
    assert created["definition"] == "Buddhist movements and teachings from early schools."
    assert created["scope_kind"] == "Thought and history"

    list_response = client.get("/subjects", headers=headers)
    assert list_response.status_code == 200
    listed = next((s for s in list_response.json()["subjects"] if s["name"] == "Early Buddhism"), None)
    assert listed is not None
    assert listed["source_notes"] == "Prefer Pali canon plus archaeology."

    update_response = client.patch(
        f"/subjects/{created['subject_id']}/context",
        headers=headers,
        json={
            "definition": "Early Buddhist doctrine and institutional history.",
            "scope_kind": "Both",
            "source_notes": "Primary texts, inscriptions, and comparative scholarship.",
            "context_notes": "Track evolution eastward over time.",
        },
    )
    assert update_response.status_code == 200
    updated = update_response.json()["subject"]
    assert updated["definition"] == "Early Buddhist doctrine and institutional history."
    assert updated["scope_kind"] == "Both"
    assert updated["context_notes"] == "Track evolution eastward over time."


@pytest.mark.asyncio
async def test_recover_stuck_sessions(db_pool) -> None:
    user = await store.create_user(db_pool, "Recovery User")
    session = await store.bootstrap_default_session(db_pool, user_id=user["id"])
    session_id = session["session_id"]

    async with db_pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE session_state
            SET status = 'EVALUATING', updated_at = NOW() - INTERVAL '10 minutes'
            WHERE session_id = $1
            """,
            session_id,
        )

    recovered = await store.recover_stuck_sessions(db_pool, older_than_seconds=60)
    assert recovered == 1

    async with db_pool.acquire() as conn:
        status = await conn.fetchval(
            "SELECT status FROM session_state WHERE session_id = $1",
            session_id,
        )
    assert status == "READY"
