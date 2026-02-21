from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from app.timeline_store import (
    _apply_authoritative_event_fields,
    append_timeline_event,
    append_timeline_trace,
    commit_turn_atomic,
)


class _FakeTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeConnection:
    def __init__(self) -> None:
        self.timeline_id = uuid4()
        self.next_sequence = 1
        self.executed: list[tuple[str, tuple[object, ...]]] = []

    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction()

    async def fetchval(self, query: str, *args):
        if "INSERT INTO learner_timelines" in query and "RETURNING id" in query:
            return self.timeline_id
        if "UPDATE learner_timeline_counters" in query and "RETURNING next_sequence_no - 1" in query:
            value = self.next_sequence
            self.next_sequence += 1
            return value
        raise AssertionError(f"Unexpected fetchval query: {query}")

    async def execute(self, query: str, *args):
        self.executed.append((query, args))
        return "OK"


class _FakeAcquire:
    def __init__(self, conn: _FakeConnection) -> None:
        self.conn = conn

    async def __aenter__(self) -> _FakeConnection:
        return self.conn

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakePool:
    def __init__(self, conn: _FakeConnection) -> None:
        self.conn = conn

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.conn)


def test_authoritative_event_fields_override_client_sequence_and_identity() -> None:
    payload = {
        "event_id": "evt-1",
        "sequence_no": 999,
        "learner_id": "wrong",
        "curriculum_id": "wrong",
        "event_type": "attempt",
    }
    patched = _apply_authoritative_event_fields(
        payload, sequence_no=7, learner_id="u-1", curriculum_id="calc-101"
    )
    assert patched["sequence_no"] == 7
    assert patched["learner_id"] == "u-1"
    assert patched["curriculum_id"] == "calc-101"


@pytest.mark.asyncio
async def test_append_timeline_event_allocates_sequence_server_side() -> None:
    conn = _FakeConnection()
    pool = _FakePool(conn)

    first = await append_timeline_event(
        pool,
        learner_id="u-1",
        curriculum_id="calc-101",
        current_curriculum_version=3,
        event_payload={
            "event_id": "evt-1",
            "sequence_no": 999,
            "event_type": "attempt",
            "node_id": "n-1",
            "evidence": {"score": 0.8},
        },
    )
    second = await append_timeline_event(
        pool,
        learner_id="u-1",
        curriculum_id="calc-101",
        current_curriculum_version=3,
        event_payload={
            "event_id": "evt-2",
            "event_type": "attempt",
            "node_id": "n-2",
            "evidence": {"score": 0.6},
        },
    )

    assert first["sequence_no"] == 1
    assert second["sequence_no"] == 2
    assert first["learner_id"] == "u-1"
    assert second["curriculum_id"] == "calc-101"


@pytest.mark.asyncio
async def test_append_timeline_trace_sets_authoritative_identity_fields() -> None:
    conn = _FakeConnection()
    pool = _FakePool(conn)

    trace = await append_timeline_trace(
        pool,
        learner_id="u-42",
        curriculum_id="bio-201",
        current_curriculum_version=2,
        trace_payload={
            "trace_id": "tr-1",
            "learner_id": "wrong",
            "curriculum_id": "wrong",
            "view_basis": {"curriculum_version": 2, "last_event_sequence_no": 1, "as_of": "2026-02-20T00:00:00Z"},
        },
    )
    assert trace["trace_id"] == "tr-1"
    assert trace["learner_id"] == "u-42"
    assert trace["curriculum_id"] == "bio-201"


@pytest.mark.asyncio
async def test_append_timeline_event_requires_event_id() -> None:
    conn = _FakeConnection()
    pool = _FakePool(conn)
    with pytest.raises(ValueError, match="event_id is required"):
        await append_timeline_event(
            pool,
            learner_id="u-1",
            curriculum_id="calc-101",
            current_curriculum_version=1,
            event_payload={"event_type": "attempt"},
        )


@pytest.mark.asyncio
async def test_commit_turn_atomic_persists_response_events_and_trace() -> None:
    conn = _FakeConnection()
    pool = _FakePool(conn)
    committed = await commit_turn_atomic(
        pool,
        turn_id="turn-1",
        learner_id="u-1",
        curriculum_id="calc-101",
        current_curriculum_version=1,
        response_payload={
            "mode": "practice",
            "selected_node": "n-1",
            "learner_message": ["step 1"],
            "explicit_next_action": "continue",
            "options": ["continue"],
        },
        event_payloads=[
            {"event_id": "evt-1", "event_type": "attempt", "node_id": "n-1", "evidence": {"score": 0.9}},
            {"event_type": "hint", "node_id": "n-1", "evidence": {}},
        ],
        trace_payload={"trace_id": "tr-1", "view_basis": {"as_of": "2026-02-20T10:00:00Z"}},
    )
    assert committed["turn_id"] == "turn-1"
    assert len(committed["events"]) == 2
    assert committed["events"][0]["sequence_no"] == 1
    assert committed["events"][1]["sequence_no"] == 2
    assert committed["trace"]["trace_id"] == "tr-1"
    assert committed["response"]["learner_id"] == "u-1"


@pytest.mark.asyncio
async def test_commit_turn_atomic_requires_turn_id() -> None:
    conn = _FakeConnection()
    pool = _FakePool(conn)
    with pytest.raises(ValueError, match="turn_id is required"):
        await commit_turn_atomic(
            pool,
            turn_id="",
            learner_id="u-1",
            curriculum_id="calc-101",
            current_curriculum_version=1,
            response_payload={"mode": "learn"},
            event_payloads=[],
            trace_payload={"trace_id": "tr-1"},
        )
