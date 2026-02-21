from __future__ import annotations

import json
from typing import Any
from uuid import UUID
from uuid import uuid4

import asyncpg


def _as_mutable_object(value: dict[str, Any]) -> dict[str, Any]:
    return dict(value)


def _as_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return dict(parsed)
        except Exception:
            return {}
    return {}


def _require_id(payload: dict[str, Any], key: str) -> str:
    raw = payload.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{key} is required")
    return raw.strip()


def _apply_authoritative_event_fields(
    event_payload: dict[str, Any],
    *,
    sequence_no: int,
    learner_id: str,
    curriculum_id: str,
) -> dict[str, Any]:
    payload = _as_mutable_object(event_payload)
    payload.pop("sequence_no", None)  # client-provided sequence_no is non-authoritative
    payload["sequence_no"] = int(sequence_no)
    payload["learner_id"] = learner_id
    payload["curriculum_id"] = curriculum_id
    return payload


def _apply_authoritative_trace_fields(
    trace_payload: dict[str, Any], *, learner_id: str, curriculum_id: str
) -> dict[str, Any]:
    payload = _as_mutable_object(trace_payload)
    payload["learner_id"] = learner_id
    payload["curriculum_id"] = curriculum_id
    return payload


def _apply_authoritative_response_fields(
    response_payload: dict[str, Any], *, learner_id: str, curriculum_id: str
) -> dict[str, Any]:
    payload = _as_mutable_object(response_payload)
    payload["learner_id"] = learner_id
    payload["curriculum_id"] = curriculum_id
    return payload


async def _upsert_timeline(
    conn: asyncpg.Connection,
    *,
    learner_id: str,
    curriculum_id: str,
    current_curriculum_version: int,
) -> UUID:
    timeline_id = await conn.fetchval(
        """
        INSERT INTO learner_timelines (
            learner_id,
            curriculum_id,
            current_curriculum_version,
            updated_at
        )
        VALUES ($1, $2, $3, NOW())
        ON CONFLICT (learner_id, curriculum_id)
        DO UPDATE SET
            current_curriculum_version = GREATEST(
                learner_timelines.current_curriculum_version,
                EXCLUDED.current_curriculum_version
            ),
            updated_at = NOW()
        RETURNING id
        """,
        learner_id,
        curriculum_id,
        current_curriculum_version,
    )
    if timeline_id is None:
        raise RuntimeError("Could not resolve learner timeline")
    return UUID(str(timeline_id))


async def _allocate_sequence_no(conn: asyncpg.Connection, *, timeline_id: UUID) -> int:
    await conn.execute(
        """
        INSERT INTO learner_timeline_counters (timeline_id, next_sequence_no)
        VALUES ($1, 1)
        ON CONFLICT (timeline_id) DO NOTHING
        """,
        timeline_id,
    )
    allocated = await conn.fetchval(
        """
        UPDATE learner_timeline_counters
        SET next_sequence_no = next_sequence_no + 1
        WHERE timeline_id = $1
        RETURNING next_sequence_no - 1
        """,
        timeline_id,
    )
    if allocated is None:
        raise RuntimeError("Could not allocate sequence_no")
    return int(allocated)


async def _insert_event_on_timeline(
    conn: asyncpg.Connection,
    *,
    timeline_id: UUID,
    learner_id: str,
    curriculum_id: str,
    event_payload: dict[str, Any],
) -> dict[str, Any]:
    event_id = _require_id(event_payload, "event_id")
    sequence_no = await _allocate_sequence_no(conn, timeline_id=timeline_id)
    authoritative_payload = _apply_authoritative_event_fields(
        event_payload,
        sequence_no=sequence_no,
        learner_id=learner_id,
        curriculum_id=curriculum_id,
    )
    await conn.execute(
        """
        INSERT INTO learner_events (
            timeline_id,
            sequence_no,
            event_id,
            learner_id,
            curriculum_id,
            payload
        )
        VALUES ($1, $2, $3, $4, $5, $6::jsonb)
        """,
        timeline_id,
        sequence_no,
        event_id,
        learner_id,
        curriculum_id,
        json.dumps(authoritative_payload, separators=(",", ":")),
    )
    return authoritative_payload


async def _insert_trace_on_timeline(
    conn: asyncpg.Connection,
    *,
    timeline_id: UUID,
    learner_id: str,
    curriculum_id: str,
    trace_payload: dict[str, Any],
) -> dict[str, Any]:
    trace_id = _require_id(trace_payload, "trace_id")
    authoritative_payload = _apply_authoritative_trace_fields(
        trace_payload,
        learner_id=learner_id,
        curriculum_id=curriculum_id,
    )
    await conn.execute(
        """
        INSERT INTO learner_traces (
            timeline_id,
            trace_id,
            learner_id,
            curriculum_id,
            payload
        )
        VALUES ($1, $2, $3, $4, $5::jsonb)
        """,
        timeline_id,
        trace_id,
        learner_id,
        curriculum_id,
        json.dumps(authoritative_payload, separators=(",", ":")),
    )
    return authoritative_payload


async def _insert_response_on_timeline(
    conn: asyncpg.Connection,
    *,
    timeline_id: UUID,
    turn_id: str,
    learner_id: str,
    curriculum_id: str,
    response_payload: dict[str, Any],
) -> dict[str, Any]:
    authoritative_payload = _apply_authoritative_response_fields(
        response_payload,
        learner_id=learner_id,
        curriculum_id=curriculum_id,
    )
    await conn.execute(
        """
        INSERT INTO learner_turn_responses (
            timeline_id,
            turn_id,
            learner_id,
            curriculum_id,
            payload
        )
        VALUES ($1, $2, $3, $4, $5::jsonb)
        """,
        timeline_id,
        turn_id,
        learner_id,
        curriculum_id,
        json.dumps(authoritative_payload, separators=(",", ":")),
    )
    return authoritative_payload


async def append_timeline_event(
    pool: asyncpg.Pool,
    *,
    learner_id: str,
    curriculum_id: str,
    current_curriculum_version: int,
    event_payload: dict[str, Any],
) -> dict[str, Any]:
    async with pool.acquire() as conn:
        async with conn.transaction():
            timeline_id = await _upsert_timeline(
                conn,
                learner_id=learner_id,
                curriculum_id=curriculum_id,
                current_curriculum_version=current_curriculum_version,
            )
            return await _insert_event_on_timeline(
                conn,
                timeline_id=timeline_id,
                learner_id=learner_id,
                curriculum_id=curriculum_id,
                event_payload=event_payload,
            )


async def append_timeline_trace(
    pool: asyncpg.Pool,
    *,
    learner_id: str,
    curriculum_id: str,
    current_curriculum_version: int,
    trace_payload: dict[str, Any],
) -> dict[str, Any]:
    async with pool.acquire() as conn:
        async with conn.transaction():
            timeline_id = await _upsert_timeline(
                conn,
                learner_id=learner_id,
                curriculum_id=curriculum_id,
                current_curriculum_version=current_curriculum_version,
            )
            return await _insert_trace_on_timeline(
                conn,
                timeline_id=timeline_id,
                learner_id=learner_id,
                curriculum_id=curriculum_id,
                trace_payload=trace_payload,
            )


async def fetch_timeline_last_sequence_no(
    pool: asyncpg.Pool,
    *,
    learner_id: str,
    curriculum_id: str,
) -> int:
    async with pool.acquire() as conn:
        value = await conn.fetchval(
            """
            SELECT COALESCE(MAX(e.sequence_no), 0)::int
            FROM learner_timelines AS t
            LEFT JOIN learner_events AS e
              ON e.timeline_id = t.id
            WHERE t.learner_id = $1
              AND t.curriculum_id = $2
            """,
            learner_id,
            curriculum_id,
        )
    return int(value or 0)


async def fetch_timeline_events_prefix(
    pool: asyncpg.Pool,
    *,
    learner_id: str,
    curriculum_id: str,
    through_sequence_no: int | None = None,
) -> list[dict[str, Any]]:
    normalized_learner_id = str(learner_id).strip()
    normalized_curriculum_id = str(curriculum_id).strip()
    if not normalized_learner_id:
        raise ValueError("learner_id is required")
    if not normalized_curriculum_id:
        raise ValueError("curriculum_id is required")

    async with pool.acquire() as conn:
        timeline = await conn.fetchrow(
            """
            SELECT id
            FROM learner_timelines
            WHERE learner_id = $1
              AND curriculum_id = $2
            """,
            normalized_learner_id,
            normalized_curriculum_id,
        )
        if timeline is None:
            return []

        params: list[Any] = [timeline["id"]]
        where_suffix = ""
        if isinstance(through_sequence_no, int):
            where_suffix = " AND sequence_no <= $2"
            params.append(int(through_sequence_no))

        rows = await conn.fetch(
            f"""
            SELECT sequence_no, event_id, payload
            FROM learner_events
            WHERE timeline_id = $1{where_suffix}
            ORDER BY sequence_no ASC
            """
            ,
            *params,
        )

    events: list[dict[str, Any]] = []
    for row in rows:
        payload = _as_object(row["payload"])
        if not isinstance(payload.get("sequence_no"), int):
            payload["sequence_no"] = int(row["sequence_no"])
        if not isinstance(payload.get("event_id"), str):
            payload["event_id"] = str(row["event_id"])
        events.append(payload)
    return events


async def commit_turn_atomic(
    pool: asyncpg.Pool,
    *,
    turn_id: str,
    learner_id: str,
    curriculum_id: str,
    current_curriculum_version: int,
    response_payload: dict[str, Any],
    event_payloads: list[dict[str, Any]],
    trace_payload: dict[str, Any],
) -> dict[str, Any]:
    if not turn_id.strip():
        raise ValueError("turn_id is required")

    async with pool.acquire() as conn:
        async with conn.transaction():
            timeline_id = await _upsert_timeline(
                conn,
                learner_id=learner_id,
                curriculum_id=curriculum_id,
                current_curriculum_version=current_curriculum_version,
            )

            authoritative_events: list[dict[str, Any]] = []
            for idx, event_payload in enumerate(event_payloads):
                mutable = dict(event_payload)
                if not isinstance(mutable.get("event_id"), str) or not mutable.get("event_id"):
                    mutable["event_id"] = f"{turn_id}:evt:{idx + 1}:{uuid4()}"
                authoritative = await _insert_event_on_timeline(
                    conn,
                    timeline_id=timeline_id,
                    learner_id=learner_id,
                    curriculum_id=curriculum_id,
                    event_payload=mutable,
                )
                authoritative_events.append(authoritative)

            mutable_trace = dict(trace_payload)
            if not isinstance(mutable_trace.get("trace_id"), str) or not mutable_trace.get("trace_id"):
                mutable_trace["trace_id"] = f"{turn_id}:trace:{uuid4()}"
            authoritative_trace = await _insert_trace_on_timeline(
                conn,
                timeline_id=timeline_id,
                learner_id=learner_id,
                curriculum_id=curriculum_id,
                trace_payload=mutable_trace,
            )

            authoritative_response = await _insert_response_on_timeline(
                conn,
                timeline_id=timeline_id,
                turn_id=turn_id,
                learner_id=learner_id,
                curriculum_id=curriculum_id,
                response_payload=response_payload,
            )

            return {
                "turn_id": turn_id,
                "response": authoritative_response,
                "events": authoritative_events,
                "trace": authoritative_trace,
            }
