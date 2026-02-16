from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid5

import asyncpg

from app.engine import (
    OUTCOME_SCORE,
    DiagnosticSnapshot,
    apply_decay,
    apply_ema,
    difficulty_action,
    should_exit_diagnostic,
)
from app.schemas import EvaluationResult, LearnerProfile, SessionStateResponse, SubjectSummary, TurnBrief

AGE_BAND_OPTIONS = {"child", "teen", "adult"}
ABILITY_LEVEL_OPTIONS = {"foundational", "intermediate", "advanced"}
WRITING_FLUENCY_OPTIONS = {"emerging", "developing", "proficient", "advanced"}
DEFAULT_TRACK_NAME = "Foundations"
DEFAULT_TRACK_DESCRIPTION = "Implicit default track for single-track sessions."

PREREQ_MASTERY_THRESHOLD = 0.7
CONCEPT_MASTERY_TARGET = 0.75

def _seed_concept_id(subject_id: UUID, concept_key: str) -> UUID:
    return uuid5(subject_id, concept_key)


async def _ensure_default_track(conn: asyncpg.Connection, domain_id: UUID) -> UUID:
    track_id = await conn.fetchval(
        """
        INSERT INTO tracks (domain_id, name, description)
        VALUES ($1, $2, $3)
        ON CONFLICT (domain_id, name)
        DO UPDATE SET description = EXCLUDED.description
        RETURNING id
        """,
        domain_id,
        DEFAULT_TRACK_NAME,
        DEFAULT_TRACK_DESCRIPTION,
    )
    if track_id is None:
        raise RuntimeError("Could not resolve default track")
    return UUID(str(track_id))


def _normalize_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


def _compose_subject_context(
    definition: str | None,
    scope_kind: str | None,
    source_notes: str | None,
    context_notes: str | None,
) -> str | None:
    parts: list[str] = []
    if definition:
        parts.append(f"Definition: {definition}")
    if scope_kind:
        parts.append(f"Scope: {scope_kind}")
    if source_notes:
        parts.append(f"Sources: {source_notes}")
    if context_notes:
        parts.append(f"Notes: {context_notes}")
    if not parts:
        return None
    return "\n".join(parts)


def _normalize_cognitive_style(value: Any) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        return "mixed"
    return normalized


def _profile_from_values(age_band: str | None, preferences: dict[str, Any]) -> LearnerProfile:
    raw_age_band = (age_band or "").strip().lower()
    normalized_age_band = raw_age_band if raw_age_band in AGE_BAND_OPTIONS else "adult"

    raw_ability = str(preferences.get("ability_level", "")).strip().lower()
    ability_level = raw_ability if raw_ability in ABILITY_LEVEL_OPTIONS else "intermediate"

    raw_writing = str(preferences.get("writing_fluency", "")).strip().lower()
    writing_fluency = raw_writing if raw_writing in WRITING_FLUENCY_OPTIONS else "developing"

    cognitive_style = _normalize_cognitive_style(preferences.get("cognitive_style"))

    return LearnerProfile(
        age_band=normalized_age_band,
        ability_level=ability_level,
        writing_fluency=writing_fluency,
        cognitive_style=cognitive_style,
    )


async def _upsert_subject_context(
    conn: asyncpg.Connection,
    *,
    user_id: UUID,
    subject_id: UUID,
    definition: str | None,
    scope_kind: str | None,
    source_notes: str | None,
    context_notes: str | None,
) -> None:
    await conn.execute(
        """
        INSERT INTO subject_user_context (
            user_id,
            subject_id,
            definition,
            scope_kind,
            source_notes,
            context_notes,
            updated_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, NOW())
        ON CONFLICT (user_id, subject_id)
        DO UPDATE SET
            definition = EXCLUDED.definition,
            scope_kind = EXCLUDED.scope_kind,
            source_notes = EXCLUDED.source_notes,
            context_notes = EXCLUDED.context_notes,
            updated_at = NOW()
        """,
        user_id,
        subject_id,
        definition,
        scope_kind,
        source_notes,
        context_notes,
    )


async def _load_subject_summary(
    conn: asyncpg.Connection,
    *,
    user_id: UUID,
    subject_id: UUID,
) -> SubjectSummary | None:
    row = await conn.fetchrow(
        """
        SELECT
            s.id AS subject_id,
            s.name,
            s.parent_subject_id,
            p.name AS parent_name,
            ctx.definition,
            ctx.scope_kind,
            ctx.source_notes,
            ctx.context_notes,
            s.is_default,
            s.is_user_defined,
            CASE
                WHEN s.parent_subject_id IS NULL THEN TRUE
                WHEN parent_progress.status = 'COMPLETED' THEN TRUE
                ELSE FALSE
            END AS is_unlocked,
            CASE
                WHEN self_progress.status = 'COMPLETED' THEN TRUE
                ELSE FALSE
            END AS is_completed
        FROM subject_catalog AS s
        LEFT JOIN subject_catalog AS p
            ON p.id = s.parent_subject_id
        LEFT JOIN learner_subject_progress AS self_progress
            ON self_progress.user_id = $1
           AND self_progress.subject_id = s.id
        LEFT JOIN learner_subject_progress AS parent_progress
            ON parent_progress.user_id = $1
           AND parent_progress.subject_id = s.parent_subject_id
        LEFT JOIN subject_user_context AS ctx
            ON ctx.user_id = $1
           AND ctx.subject_id = s.id
        WHERE s.id = $2
          AND s.is_active = TRUE
          AND (s.created_by_user_id IS NULL OR s.created_by_user_id = $1)
        """,
        user_id,
        subject_id,
    )
    if row is None:
        return None
    return SubjectSummary(
        subject_id=row["subject_id"],
        name=row["name"],
        parent_subject_id=row["parent_subject_id"],
        parent_name=row["parent_name"],
        definition=row["definition"],
        scope_kind=row["scope_kind"],
        source_notes=row["source_notes"],
        context_notes=row["context_notes"],
        is_default=bool(row["is_default"]),
        is_user_defined=bool(row["is_user_defined"]),
        is_unlocked=bool(row["is_unlocked"]),
        is_completed=bool(row["is_completed"]),
    )


async def list_subjects_for_user(pool: asyncpg.Pool, user_id: UUID) -> list[SubjectSummary]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                s.id AS subject_id,
                s.name,
                s.parent_subject_id,
                p.name AS parent_name,
                ctx.definition,
                ctx.scope_kind,
                ctx.source_notes,
                ctx.context_notes,
                s.is_default,
                s.is_user_defined,
                CASE
                    WHEN s.parent_subject_id IS NULL THEN TRUE
                    WHEN parent_progress.status = 'COMPLETED' THEN TRUE
                    ELSE FALSE
                END AS is_unlocked,
                CASE
                    WHEN self_progress.status = 'COMPLETED' THEN TRUE
                    ELSE FALSE
                END AS is_completed
            FROM subject_catalog AS s
            LEFT JOIN subject_catalog AS p
                ON p.id = s.parent_subject_id
            LEFT JOIN learner_subject_progress AS self_progress
                ON self_progress.user_id = $1
               AND self_progress.subject_id = s.id
            LEFT JOIN learner_subject_progress AS parent_progress
                ON parent_progress.user_id = $1
               AND parent_progress.subject_id = s.parent_subject_id
            LEFT JOIN subject_user_context AS ctx
                ON ctx.user_id = $1
               AND ctx.subject_id = s.id
            WHERE s.is_active = TRUE
              AND (s.created_by_user_id IS NULL OR s.created_by_user_id = $1)
            ORDER BY s.is_default DESC, s.name ASC
            """,
            user_id,
        )
    return [
        SubjectSummary(
            subject_id=row["subject_id"],
            name=row["name"],
            parent_subject_id=row["parent_subject_id"],
            parent_name=row["parent_name"],
            definition=row["definition"],
            scope_kind=row["scope_kind"],
            source_notes=row["source_notes"],
            context_notes=row["context_notes"],
            is_default=bool(row["is_default"]),
            is_user_defined=bool(row["is_user_defined"]),
            is_unlocked=bool(row["is_unlocked"]),
            is_completed=bool(row["is_completed"]),
        )
        for row in rows
    ]


async def _resolve_subject_seed(
    conn: asyncpg.Connection,
    user_id: UUID,
    subject: str | None,
) -> tuple[asyncpg.Record, list[asyncpg.Record], list[asyncpg.Record]]:
    requested = (subject or "").strip()
    if requested:
        subject_row = await conn.fetchrow(
            """
            SELECT s.id, s.name, s.parent_subject_id, parent.name AS parent_name
            FROM subject_catalog AS s
            LEFT JOIN subject_catalog AS parent
                ON parent.id = s.parent_subject_id
            WHERE s.is_active = TRUE
              AND lower(s.name) = lower($1)
              AND (s.created_by_user_id IS NULL OR s.created_by_user_id = $2)
            LIMIT 1
            """,
            requested,
            user_id,
        )
        if subject_row is None:
            raise ValueError(f"Unknown subject: {requested}")
    else:
        subject_row = await conn.fetchrow(
            """
            SELECT
                s.id,
                s.name,
                s.parent_subject_id,
                parent.name AS parent_name,
                CASE
                    WHEN s.parent_subject_id IS NULL THEN TRUE
                    WHEN parent_progress.status = 'COMPLETED' THEN TRUE
                    ELSE FALSE
                END AS is_unlocked
            FROM subject_catalog AS s
            LEFT JOIN subject_catalog AS parent
                ON parent.id = s.parent_subject_id
            LEFT JOIN learner_subject_progress AS parent_progress
                ON parent_progress.user_id = $1
               AND parent_progress.subject_id = s.parent_subject_id
            WHERE s.is_active = TRUE
              AND (s.created_by_user_id IS NULL OR s.created_by_user_id = $1)
            ORDER BY
                CASE
                    WHEN s.parent_subject_id IS NULL THEN 0
                    WHEN parent_progress.status = 'COMPLETED' THEN 0
                    ELSE 1
                END ASC,
                s.is_default DESC,
                s.name ASC
            LIMIT 1
            """,
            user_id,
        )
        if subject_row is None:
            raise ValueError("No active subjects configured")

    parent_id = subject_row["parent_subject_id"]
    if parent_id is not None:
        parent_status = await conn.fetchval(
            """
            SELECT status
            FROM learner_subject_progress
            WHERE user_id = $1
              AND subject_id = $2
            """,
            user_id,
            parent_id,
        )
        if parent_status != "COMPLETED":
            parent_name = subject_row["parent_name"] or "parent subject"
            raise ValueError(f"Subject {subject_row['name']} is locked; complete {parent_name} first")

    concepts = await conn.fetch(
        """
        SELECT concept_key, name, difficulty, abstraction_level
        FROM subject_seed_concepts
        WHERE subject_id = $1
        ORDER BY difficulty ASC, abstraction_level ASC, concept_key ASC
        """,
        subject_row["id"],
    )
    if not concepts:
        raise ValueError(f"Subject {subject_row['name']} has no concepts configured")

    edges = await conn.fetch(
        """
        SELECT parent_key, child_key
        FROM subject_seed_edges
        WHERE subject_id = $1
        ORDER BY parent_key ASC, child_key ASC
        """,
        subject_row["id"],
    )
    return subject_row, list(concepts), list(edges)


async def create_user(pool: asyncpg.Pool, display_name: str) -> dict[str, Any]:
    normalized_name = display_name.strip() or "Learner"
    async with pool.acquire() as conn:
        for _ in range(5):
            api_key = secrets.token_urlsafe(32)
            try:
                row = await conn.fetchrow(
                    """
                    INSERT INTO users (display_name, api_key)
                    VALUES ($1, $2)
                    RETURNING id, display_name, api_key
                    """,
                    normalized_name,
                    api_key,
                )
                return dict(row)
            except asyncpg.UniqueViolationError:
                continue
    raise RuntimeError("Could not allocate a unique api key")


async def get_user_by_api_key(pool: asyncpg.Pool, api_key: str) -> asyncpg.Record | None:
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            """
            SELECT id, display_name
            FROM users
            WHERE api_key = $1
            """,
            api_key,
        )


async def _resolve_parent_subject(
    conn: asyncpg.Connection,
    *,
    user_id: UUID,
    parent_subject_id: UUID | None,
    parent_subject_name: str | None,
) -> tuple[UUID | None, str | None]:
    if parent_subject_id is None and (parent_subject_name is None or not parent_subject_name.strip()):
        return None, None

    if parent_subject_id is not None:
        row = await conn.fetchrow(
            """
            SELECT id, name
            FROM subject_catalog
            WHERE id = $1
              AND is_active = TRUE
              AND (created_by_user_id IS NULL OR created_by_user_id = $2)
            """,
            parent_subject_id,
            user_id,
        )
        if row is None:
            raise ValueError("Parent subject not found")
        if parent_subject_name and str(row["name"]).lower() != parent_subject_name.strip().lower():
            raise ValueError("Parent subject id/name mismatch")
        return UUID(str(row["id"])), str(row["name"])

    assert parent_subject_name is not None
    row = await conn.fetchrow(
        """
        SELECT id, name
        FROM subject_catalog
        WHERE lower(name) = lower($1)
          AND is_active = TRUE
          AND (created_by_user_id IS NULL OR created_by_user_id = $2)
        LIMIT 1
        """,
        parent_subject_name.strip(),
        user_id,
    )
    if row is None:
        raise ValueError(f"Parent subject not found: {parent_subject_name.strip()}")
    return UUID(str(row["id"])), str(row["name"])


async def create_subject(
    pool: asyncpg.Pool,
    user_id: UUID,
    name: str,
    parent_subject_id: UUID | None = None,
    parent_subject_name: str | None = None,
    definition: str | None = None,
    scope_kind: str | None = None,
    source_notes: str | None = None,
    context_notes: str | None = None,
) -> SubjectSummary:
    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("Subject name is required")
    normalized_definition = _normalize_optional_text(definition)
    normalized_scope_kind = _normalize_optional_text(scope_kind)
    normalized_source_notes = _normalize_optional_text(source_notes)
    normalized_context_notes = _normalize_optional_text(context_notes)
    context_was_supplied = any(
        value is not None for value in (definition, scope_kind, source_notes, context_notes)
    )

    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                existing_subject = await conn.fetchrow(
                    """
                    SELECT id, name, parent_subject_id, created_by_user_id, is_user_defined, is_active
                    FROM subject_catalog
                    WHERE lower(name) = lower($1)
                      AND (created_by_user_id IS NULL OR created_by_user_id = $2)
                    ORDER BY
                        is_active DESC,
                        CASE
                            WHEN created_by_user_id IS NULL THEN 0
                            ELSE 1
                        END ASC
                    LIMIT 1
                    """,
                    normalized_name,
                    user_id,
                )

                resolved_parent_id, _resolved_parent_name = await _resolve_parent_subject(
                    conn,
                    user_id=user_id,
                    parent_subject_id=parent_subject_id,
                    parent_subject_name=parent_subject_name,
                )

                if existing_subject is not None:
                    existing_name = str(existing_subject["name"])
                    existing_owner = existing_subject["created_by_user_id"]
                    existing_user_defined = bool(existing_subject["is_user_defined"])
                    existing_active = bool(existing_subject["is_active"])

                    if existing_active:
                        raise ValueError(f"Subject already exists: {existing_name}")

                    if existing_user_defined and existing_owner == user_id:
                        subject_row = await conn.fetchrow(
                            """
                            UPDATE subject_catalog
                            SET parent_subject_id = $2,
                                created_by_user_id = $3,
                                is_user_defined = TRUE,
                                is_default = FALSE,
                                is_active = TRUE
                            WHERE id = $1
                            RETURNING id, name, parent_subject_id, is_default, is_user_defined
                            """,
                            existing_subject["id"],
                            resolved_parent_id,
                            user_id,
                        )
                    else:
                        raise ValueError(f"Subject already exists: {existing_name}")
                else:
                    subject_row = await conn.fetchrow(
                        """
                        INSERT INTO subject_catalog (
                            name,
                            parent_subject_id,
                            created_by_user_id,
                            is_user_defined,
                            is_default,
                            is_active
                        )
                        VALUES ($1, $2, $3, TRUE, FALSE, TRUE)
                        RETURNING id, name, parent_subject_id, is_default, is_user_defined
                        """,
                        normalized_name,
                        resolved_parent_id,
                        user_id,
                    )
                if subject_row is None:
                    raise RuntimeError("Could not create subject")

                subject_id = UUID(str(subject_row["id"]))
                seed_rows = [
                    ("core_foundations", f"{normalized_name}: Core Foundations", 1, 1),
                    ("historical_development", f"{normalized_name}: Historical Development", 2, 2),
                    ("regional_perspectives", f"{normalized_name}: Regional Perspectives", 3, 3),
                ]
                for concept_key, concept_name, difficulty, abstraction_level in seed_rows:
                    await conn.execute(
                        """
                        INSERT INTO subject_seed_concepts (
                            subject_id, concept_key, name, difficulty, abstraction_level
                        )
                        VALUES ($1, $2, $3, $4, $5)
                        ON CONFLICT (subject_id, concept_key) DO NOTHING
                        """,
                        subject_id,
                        concept_key,
                        concept_name,
                        difficulty,
                        abstraction_level,
                    )

                await conn.execute(
                    """
                    INSERT INTO subject_seed_edges (subject_id, parent_key, child_key)
                    VALUES
                        ($1, 'core_foundations', 'historical_development'),
                        ($1, 'historical_development', 'regional_perspectives')
                    ON CONFLICT (subject_id, parent_key, child_key) DO NOTHING
                    """,
                    subject_id,
                )

                await conn.execute(
                    """
                    INSERT INTO learner_subject_progress (user_id, subject_id, status, mastery)
                    VALUES ($1, $2, 'NOT_STARTED', 0.0)
                    ON CONFLICT (user_id, subject_id) DO NOTHING
                    """,
                    user_id,
                    subject_id,
                )
                if context_was_supplied:
                    await _upsert_subject_context(
                        conn,
                        user_id=user_id,
                        subject_id=subject_id,
                        definition=normalized_definition,
                        scope_kind=normalized_scope_kind,
                        source_notes=normalized_source_notes,
                        context_notes=normalized_context_notes,
                    )

                summary = await _load_subject_summary(conn, user_id=user_id, subject_id=subject_id)
                if summary is None:
                    raise RuntimeError("Could not load subject summary after create")
                return summary
    except asyncpg.UniqueViolationError as exc:
        raise ValueError(f"Subject already exists: {normalized_name}") from exc


async def delete_subject(pool: asyncpg.Pool, user_id: UUID, subject_id: UUID) -> list[UUID]:
    async with pool.acquire() as conn:
        async with conn.transaction():
            target = await conn.fetchrow(
                """
                SELECT id, name, created_by_user_id, is_user_defined, is_active
                FROM subject_catalog
                WHERE id = $1
                """,
                subject_id,
            )
            if target is None or not bool(target["is_active"]):
                raise ValueError("Subject not found")

            if not bool(target["is_user_defined"]) or target["created_by_user_id"] != user_id:
                raise ValueError("Only your user-defined subjects can be deleted")

            blocked_descendant = await conn.fetchrow(
                """
                WITH RECURSIVE descendants AS (
                    SELECT id, parent_subject_id, created_by_user_id, is_user_defined, is_active
                    FROM subject_catalog
                    WHERE id = $1
                    UNION ALL
                    SELECT c.id, c.parent_subject_id, c.created_by_user_id, c.is_user_defined, c.is_active
                    FROM subject_catalog AS c
                    JOIN descendants AS d
                      ON c.parent_subject_id = d.id
                    WHERE c.is_active = TRUE
                )
                SELECT id
                FROM descendants
                WHERE id <> $1
                  AND (
                    is_user_defined = FALSE
                    OR created_by_user_id IS DISTINCT FROM $2
                  )
                LIMIT 1
                """,
                subject_id,
                user_id,
            )
            if blocked_descendant is not None:
                raise ValueError("Cannot delete subject because it has descendants owned by another source")

            rows = await conn.fetch(
                """
                WITH RECURSIVE descendants AS (
                    SELECT id
                    FROM subject_catalog
                    WHERE id = $1
                      AND is_active = TRUE
                    UNION ALL
                    SELECT c.id
                    FROM subject_catalog AS c
                    JOIN descendants AS d
                      ON c.parent_subject_id = d.id
                    WHERE c.is_active = TRUE
                )
                UPDATE subject_catalog AS s
                SET is_active = FALSE
                WHERE s.id IN (SELECT id FROM descendants)
                RETURNING s.id
                """,
                subject_id,
            )
            return [UUID(str(row["id"])) for row in rows]


async def update_subject_context(
    pool: asyncpg.Pool,
    user_id: UUID,
    subject_id: UUID,
    definition: str | None,
    scope_kind: str | None,
    source_notes: str | None,
    context_notes: str | None,
) -> SubjectSummary:
    normalized_definition = _normalize_optional_text(definition)
    normalized_scope_kind = _normalize_optional_text(scope_kind)
    normalized_source_notes = _normalize_optional_text(source_notes)
    normalized_context_notes = _normalize_optional_text(context_notes)

    async with pool.acquire() as conn:
        async with conn.transaction():
            subject = await conn.fetchrow(
                """
                SELECT id
                FROM subject_catalog
                WHERE id = $1
                  AND is_active = TRUE
                  AND (created_by_user_id IS NULL OR created_by_user_id = $2)
                """,
                subject_id,
                user_id,
            )
            if subject is None:
                raise ValueError("Subject not found")

            await _upsert_subject_context(
                conn,
                user_id=user_id,
                subject_id=subject_id,
                definition=normalized_definition,
                scope_kind=normalized_scope_kind,
                source_notes=normalized_source_notes,
                context_notes=normalized_context_notes,
            )

            summary = await _load_subject_summary(conn, user_id=user_id, subject_id=subject_id)
            if summary is None:
                raise RuntimeError("Could not load subject summary after context update")
            return summary


async def bootstrap_default_session(
    pool: asyncpg.Pool,
    user_id: UUID,
    subject: str | None = None,
) -> dict[str, UUID]:
    async with pool.acquire() as conn:
        async with conn.transaction():
            subject_row, concept_rows, edge_rows = await _resolve_subject_seed(conn, user_id, subject)
            subject_name = str(subject_row["name"])
            subject_id = UUID(str(subject_row["id"]))

            domain_id = await conn.fetchval(
                """
                INSERT INTO domains (name)
                VALUES ($1)
                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
                RETURNING id
                """,
                subject_name,
            )
            default_track_id = await _ensure_default_track(conn, domain_id)
            concept_ids: dict[str, UUID] = {}
            for row in concept_rows:
                concept_key = str(row["concept_key"])
                concept_id = _seed_concept_id(subject_id, concept_key)
                concept_ids[concept_key] = concept_id
                await conn.execute(
                    """
                    INSERT INTO concepts (id, domain_id, track_id, name, difficulty, abstraction_level)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    ON CONFLICT (id)
                    DO UPDATE SET track_id = COALESCE(concepts.track_id, EXCLUDED.track_id)
                    """,
                    concept_id,
                    domain_id,
                    default_track_id,
                    row["name"],
                    row["difficulty"],
                    row["abstraction_level"],
                )

            for row in edge_rows:
                parent_key = str(row["parent_key"])
                child_key = str(row["child_key"])
                parent_id = concept_ids.get(parent_key)
                child_id = concept_ids.get(child_key)
                if parent_id is None or child_id is None:
                    raise ValueError(
                        f"Subject {subject_name} has invalid edge {parent_key}->{child_key}"
                    )
                await conn.execute(
                    """
                    INSERT INTO concept_edges (parent_id, child_id)
                    VALUES ($1, $2)
                    ON CONFLICT (parent_id, child_id) DO NOTHING
                    """,
                    parent_id,
                    child_id,
                )

            await conn.execute(
                """
                INSERT INTO learner_state (user_id, domain_id)
                VALUES ($1, $2)
                ON CONFLICT (user_id, domain_id) DO NOTHING
                """,
                user_id,
                domain_id,
            )

            await conn.execute(
                """
                INSERT INTO learner_subject_progress (user_id, subject_id, status, mastery)
                VALUES ($1, $2, 'IN_PROGRESS', 0.0)
                ON CONFLICT (user_id, subject_id)
                DO UPDATE
                SET status = CASE
                                WHEN learner_subject_progress.status = 'COMPLETED' THEN 'COMPLETED'
                                ELSE 'IN_PROGRESS'
                             END,
                    updated_at = NOW()
                """,
                user_id,
                subject_id,
            )

            first_key = str(concept_rows[0]["concept_key"])
            objective_concept = concept_ids[first_key]
            session_id = await conn.fetchval(
                """
                INSERT INTO session_state (user_id, domain_id, objective_concept_id)
                VALUES ($1, $2, $3)
                ON CONFLICT (user_id, domain_id)
                DO UPDATE SET updated_at = NOW()
                RETURNING session_id
                """,
                user_id,
                domain_id,
                objective_concept,
            )
            return {
                "session_id": session_id,
                "user_id": user_id,
                "domain_id": domain_id,
            }


async def fetch_session(conn: asyncpg.Connection, session_id: UUID) -> asyncpg.Record | None:
    return await conn.fetchrow(
        """
        SELECT
            session_id,
            user_id,
            domain_id,
            status,
            active_mode,
            objective_concept_id,
            version,
            diagnostic_task_count,
            last_tutor_action,
            last_tutor_subtopic,
            last_tutor_rationale
        FROM session_state
        WHERE session_id = $1
        """,
        session_id,
    )


async def set_session_tutor_plan(
    pool: asyncpg.Pool,
    *,
    session_id: UUID,
    action: str | None,
    subtopic: str | None,
    rationale: str | None,
) -> None:
    # Best-effort: plan is for UI/debugging. Keep within a single UPDATE.
    normalized_action = (action or "").strip().upper() or None
    normalized_subtopic = subtopic.strip() if isinstance(subtopic, str) and subtopic.strip() else None
    normalized_rationale = rationale.strip() if isinstance(rationale, str) and rationale.strip() else None

    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE session_state
            SET last_tutor_action = $2,
                last_tutor_subtopic = $3,
                last_tutor_rationale = $4,
                updated_at = NOW()
            WHERE session_id = $1
            """,
            session_id,
            normalized_action,
            normalized_subtopic,
            normalized_rationale,
        )


async def fetch_learner_profile(
    pool: asyncpg.Pool,
    *,
    user_id: UUID,
    session_id: UUID,
) -> dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT s.session_id, s.domain_id, l.age_band, l.preferences
            FROM session_state AS s
            JOIN learner_state AS l
              ON l.user_id = s.user_id
             AND l.domain_id = s.domain_id
            WHERE s.session_id = $1
              AND s.user_id = $2
            """,
            session_id,
            user_id,
        )
    if row is None:
        raise ValueError("Session not found")

    preferences = _as_dict(row["preferences"])
    profile = _profile_from_values(row["age_band"], preferences)
    return {
        "session_id": row["session_id"],
        "domain_id": row["domain_id"],
        "profile": profile.model_dump(),
    }


async def update_learner_profile(
    pool: asyncpg.Pool,
    *,
    user_id: UUID,
    session_id: UUID,
    age_band: str | None = None,
    ability_level: str | None = None,
    writing_fluency: str | None = None,
    cognitive_style: str | None = None,
) -> dict[str, Any]:
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                SELECT s.session_id, s.domain_id, l.age_band, l.preferences
                FROM session_state AS s
                JOIN learner_state AS l
                  ON l.user_id = s.user_id
                 AND l.domain_id = s.domain_id
                WHERE s.session_id = $1
                  AND s.user_id = $2
                FOR UPDATE
                """,
                session_id,
                user_id,
            )
            if row is None:
                raise ValueError("Session not found")

            preferences = _as_dict(row["preferences"])
            updated_age_band = age_band if age_band is not None else row["age_band"]

            if ability_level is not None:
                preferences["ability_level"] = ability_level
            if writing_fluency is not None:
                preferences["writing_fluency"] = writing_fluency
            if cognitive_style is not None:
                preferences["cognitive_style"] = cognitive_style

            profile = _profile_from_values(updated_age_band, preferences)
            await conn.execute(
                """
                UPDATE learner_state
                SET age_band = $3,
                    preferences = $4::jsonb,
                    updated_at = NOW()
                WHERE user_id = $1
                  AND domain_id = $2
                """,
                user_id,
                row["domain_id"],
                profile.age_band,
                json.dumps(
                    {
                        **preferences,
                        "ability_level": profile.ability_level,
                        "writing_fluency": profile.writing_fluency,
                        "cognitive_style": profile.cognitive_style,
                    }
                ),
            )

    return {
        "session_id": row["session_id"],
        "domain_id": row["domain_id"],
        "profile": profile.model_dump(),
    }


async def fetch_state_response(pool: asyncpg.Pool, session_id: UUID) -> SessionStateResponse | None:
    async with pool.acquire() as conn:
        session = await fetch_session(conn, session_id)
        if session is None:
            return None
        domain_name = await conn.fetchval(
            "SELECT name FROM domains WHERE id = $1",
            session["domain_id"],
        )
        objective_name = None
        if session["objective_concept_id"] is not None:
            objective_name = await conn.fetchval(
                "SELECT name FROM concepts WHERE id = $1",
                session["objective_concept_id"],
            )

        learner = await conn.fetchrow(
            """
            SELECT mastery FROM learner_state
            WHERE user_id = $1 AND domain_id = $2
            """,
            session["user_id"],
            session["domain_id"],
        )
        mastery = _as_dict(learner["mastery"] if learner else {})

        objective_id = session["objective_concept_id"]
        objective_mastery = _mastery_value(mastery, objective_id)

        prereq_ids = await conn.fetch(
            """
            SELECT parent_id
            FROM concept_edges
            WHERE child_id = $1
            ORDER BY parent_id
            LIMIT 2
            """,
            objective_id,
        )
        prerequisite_masteries = [_mastery_value(mastery, row["parent_id"]) for row in prereq_ids]

        due_now = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM retrieval_queue
            WHERE user_id = $1 AND due_at <= NOW()
            """,
            session["user_id"],
        )
        due_soon = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM retrieval_queue
            WHERE user_id = $1 AND due_at > NOW() AND due_at <= NOW() + INTERVAL '24 hours'
            """,
            session["user_id"],
        )
        retrieval_indicator = "No due review"
        if due_now and due_now > 0:
            retrieval_indicator = "Review due now"
        elif due_soon and due_soon > 0:
            retrieval_indicator = "Review due soon"

        return SessionStateResponse(
            session_id=session["session_id"],
            user_id=session["user_id"],
            domain_id=session["domain_id"],
            domain_name=domain_name or "Unknown Domain",
            status=session["status"],
            active_mode=session["active_mode"],
            objective_concept_id=objective_id,
            objective_concept_name=objective_name,
            objective_mastery=objective_mastery,
            prerequisite_masteries=prerequisite_masteries,
            retrieval_indicator=retrieval_indicator,
            tutor_action=session.get("last_tutor_action"),
            version=session["version"],
        )


async def build_turn_brief(
    pool: asyncpg.Pool,
    session_id: UUID,
    fatigue_signal: bool,
) -> TurnBrief:
    async with pool.acquire() as conn:
        session = await fetch_session(conn, session_id)
        if session is None:
            raise ValueError("Session not found")

        learner = await conn.fetchrow(
            """
            SELECT mastery, age_band, preferences
            FROM learner_state
            WHERE user_id = $1 AND domain_id = $2
            """,
            session["user_id"],
            session["domain_id"],
        )
        mastery = _as_dict(learner["mastery"] if learner else {})

        objective_id = session["objective_concept_id"]
        objective_name = None
        if objective_id is not None:
            objective_name = await conn.fetchval(
                "SELECT name FROM concepts WHERE id = $1",
                objective_id,
            )
        prereqs = await conn.fetch(
            """
            SELECT parent_id
            FROM concept_edges
            WHERE child_id = $1
            ORDER BY parent_id
            LIMIT 2
            """,
            objective_id,
        )

        mastery_snapshot: dict[str, float] = {}
        if objective_id:
            mastery_snapshot[str(objective_id)] = _mastery_value(mastery, objective_id)
        for row in prereqs:
            concept_id = row["parent_id"]
            mastery_snapshot[str(concept_id)] = _mastery_value(mastery, concept_id)

        error_rows = await conn.fetch(
            """
            SELECT error_type
            FROM attempts
            WHERE user_id = $1 AND error_type IS NOT NULL
            ORDER BY created_at DESC
            LIMIT 3
            """,
            session["user_id"],
        )
        recent_errors = [row["error_type"] for row in error_rows]

        turns = await conn.fetch(
            """
            SELECT role, content
            FROM dialogue_turns
            WHERE session_id = $1
            ORDER BY created_at DESC
            LIMIT 6
            """,
            session_id,
        )
        turns = list(reversed(turns))[-3:]
        recent_dialogue = [{"role": row["role"], "content": row["content"]} for row in turns]

        recent_rows = await conn.fetch(
            """
            SELECT
                outcome,
                COALESCE(format_adherence_score, 0.5)::float AS format_adherence_score,
                COALESCE(confidence_score, 0.5)::float AS confidence_score,
                COALESCE(low_stamina_guardrail, FALSE) AS low_stamina_guardrail
            FROM attempts
            WHERE user_id = $1
            ORDER BY created_at DESC
            LIMIT 5
            """,
            session["user_id"],
        )
        recent_outcome_values = [str(row["outcome"]) for row in recent_rows]
        recent_format_scores = [float(row["format_adherence_score"]) for row in recent_rows]
        recent_confidence_scores = [float(row["confidence_score"]) for row in recent_rows]
        low_stamina_recent = any(bool(row["low_stamina_guardrail"]) for row in recent_rows)
        fail_count = sum(1 for outcome in recent_outcome_values if outcome == "FAIL")
        fail_rate = (fail_count / len(recent_rows)) if recent_rows else 0.0
        fatigue_level = 0.8 if fatigue_signal else min(1.0, fail_rate * 0.8)

        preferences = _as_dict(learner["preferences"] if learner else {})
        profile = _profile_from_values((learner["age_band"] if learner else None), preferences)
        scaffolding_level = int(preferences.get("scaffolding_level", 1))
        subject_context = None
        domain_name = await conn.fetchval(
            """
            SELECT name
            FROM domains
            WHERE id = $1
            """,
            session["domain_id"],
        )
        if domain_name:
            context_row = await conn.fetchrow(
                """
                SELECT
                    ctx.definition,
                    ctx.scope_kind,
                    ctx.source_notes,
                    ctx.context_notes
                FROM subject_catalog AS s
                LEFT JOIN subject_user_context AS ctx
                    ON ctx.user_id = $1
                   AND ctx.subject_id = s.id
                WHERE s.is_active = TRUE
                  AND lower(s.name) = lower($2)
                  AND (s.created_by_user_id IS NULL OR s.created_by_user_id = $1)
                ORDER BY
                    CASE
                        WHEN s.created_by_user_id = $1 THEN 0
                        ELSE 1
                    END ASC,
                    s.is_default DESC
                LIMIT 1
                """,
                session["user_id"],
                domain_name,
            )
            if context_row is not None:
                subject_context = _compose_subject_context(
                    context_row["definition"],
                    context_row["scope_kind"],
                    context_row["source_notes"],
                    context_row["context_notes"],
                )

        return TurnBrief(
            domain_name=domain_name,
            age_band=profile.age_band,
            ability_level=profile.ability_level,
            writing_fluency=profile.writing_fluency,
            cognitive_style=profile.cognitive_style,
            current_objective=objective_id,
            current_objective_name=objective_name,
            active_mode=session["active_mode"],
            subject_context=subject_context,
            mastery_snapshot=mastery_snapshot,
            recent_outcomes=recent_outcome_values,
            recent_format_scores=recent_format_scores,
            recent_confidence_scores=recent_confidence_scores,
            low_stamina_recent=low_stamina_recent,
            recent_errors=recent_errors,
            scaffolding_level=scaffolding_level,
            fatigue_level=fatigue_level,
            recent_dialogue=recent_dialogue,
        )


async def append_dialogue_turn(pool: asyncpg.Pool, session_id: UUID, role: str, content: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO dialogue_turns (session_id, role, content)
            VALUES ($1, $2, $3)
            """,
            session_id,
            role,
            content,
        )


async def fetch_latest_tutor_message(pool: asyncpg.Pool, session_id: UUID) -> str | None:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            """
            SELECT content
            FROM dialogue_turns
            WHERE session_id = $1
              AND role = 'tutor'
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            session_id,
        )


async def set_session_status(pool: asyncpg.Pool, session_id: UUID, status: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE session_state
            SET status = $2, updated_at = NOW()
            WHERE session_id = $1
            """,
            session_id,
            status,
        )


async def recover_stuck_sessions(pool: asyncpg.Pool, older_than_seconds: int = 120) -> int:
    async with pool.acquire() as conn:
        count = await conn.fetchval(
            """
            WITH recovered AS (
                UPDATE session_state
                SET status = 'READY', updated_at = NOW()
                WHERE status = 'EVALUATING'
                  AND updated_at < (NOW() - make_interval(secs => $1::int))
                RETURNING session_id
            )
            SELECT COUNT(*)::int FROM recovered
            """,
            max(0, older_than_seconds),
        )
    return int(count or 0)


async def apply_background_updates(
    pool: asyncpg.Pool,
    *,
    session_id: UUID,
    selected_mode: str,
    evaluation: EvaluationResult,
    tutor_plan: dict[str, Any] | None = None,
    mastery_decay_lambda: float,
    mastery_alpha: float,
    skip_mastery_update: bool,
    learner_message_chars: int | None = None,
    tutor_response_chars: int | None = None,
    fatigue_signal: bool = False,
) -> None:
    async with pool.acquire() as conn:
        async with conn.transaction():
            session = await fetch_session(conn, session_id)
            if session is None:
                return

            learner = await conn.fetchrow(
                """
                SELECT mastery, version, age_band, preferences
                FROM learner_state
                WHERE user_id = $1 AND domain_id = $2
                FOR UPDATE
                """,
                session["user_id"],
                session["domain_id"],
            )
            mastery = _as_dict(learner["mastery"] if learner else {})
            learner_preferences = _as_dict(learner["preferences"] if learner else {})
            profile_snapshot = _profile_from_values((learner["age_band"] if learner else None), learner_preferences)
            now = evaluation.scored_at.astimezone(UTC)

            objective_id = session["objective_concept_id"]
            exercised = evaluation.concepts_exercised or ([objective_id] if objective_id else [])

            if not skip_mastery_update:
                outcome_score = OUTCOME_SCORE[evaluation.outcome]
                for concept_id in exercised:
                    old_val, last_updated = _mastery_entry(mastery, concept_id)
                    decayed = apply_decay(old_val, last_updated, now, mastery_decay_lambda)
                    new_mastery = max(0.0, min(1.0, apply_ema(decayed, outcome_score, mastery_alpha)))
                    mastery[str(concept_id)] = {
                        "value": round(new_mastery, 4),
                        "last_updated": now.isoformat(),
                    }
                    await _update_retrieval(conn, session["user_id"], concept_id, evaluation.outcome, now)

            # Advance the session objective when the evaluator recommends it.
            new_objective_id = objective_id
            if objective_id is None:
                new_objective_id = await _select_initial_objective(conn, session["domain_id"], mastery)
            elif (not skip_mastery_update) and evaluation.suggested_next_action == "ADVANCE":
                new_objective_id = await _select_next_objective(
                    conn,
                    domain_id=session["domain_id"],
                    mastery=mastery,
                    current_objective_id=objective_id,
                )

            for concept_id in exercised:
                retry_count = await conn.fetchval(
                    """
                    SELECT COUNT(*)
                    FROM attempts
                    WHERE user_id = $1
                      AND concept_id = $2
                    """,
                    session["user_id"],
                    concept_id,
                )
                retry_count = int(retry_count or 0)
                await conn.execute(
                    """
                    INSERT INTO attempts (
                        user_id,
                        concept_id,
                        session_id,
                        mode,
                        outcome,
                        error_type,
                        correctness_score,
                        format_adherence_score,
                        completeness_score,
                        structure_score,
                        reasoning_clarity_score,
                        evidence_use_score,
                        confidence_score,
                        low_stamina_guardrail,
                        downshift_recommended,
                        age_band_snapshot,
                        ability_level_snapshot,
                        writing_fluency_snapshot,
                        cognitive_style_snapshot,
                        scaffolding_level,
                        latency_ms,
                        learner_message_chars,
                        tutor_response_chars,
                        fatigue_signal,
                        retry_count,
                        tutor_plan_action,
                        tutor_plan_subtopic,
                        tutor_plan_rationale
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6, $7, $8, $9, $10,
                        $11, $12, $13, $14, $15, $16, $17, $18,
                        $19, $20, $21, $22, $23, $24, $25, $26,
                        $27, $28
                    )
                    """,
                    session["user_id"],
                    concept_id,
                    session_id,
                    selected_mode,
                    evaluation.outcome,
                    evaluation.error_type,
                    evaluation.correctness_score,
                    evaluation.format_adherence_score,
                    evaluation.completeness_score,
                    evaluation.structure_score,
                    evaluation.reasoning_clarity_score,
                    evaluation.evidence_use_score,
                    evaluation.confidence_score,
                    evaluation.low_stamina_guardrail,
                    evaluation.downshift_recommended,
                    profile_snapshot.age_band,
                    profile_snapshot.ability_level,
                    profile_snapshot.writing_fluency,
                    profile_snapshot.cognitive_style,
                    1,
                    None,
                    learner_message_chars,
                    tutor_response_chars,
                    fatigue_signal,
                    retry_count,
                    (str(tutor_plan.get("action")).strip().upper() if isinstance(tutor_plan, dict) and tutor_plan.get("action") else None),
                    (str(tutor_plan.get("subtopic")).strip() if isinstance(tutor_plan, dict) and tutor_plan.get("subtopic") else None),
                    (str(tutor_plan.get("rationale")).strip() if isinstance(tutor_plan, dict) and tutor_plan.get("rationale") else None),
                )

            await conn.execute(
                """
                UPDATE learner_state
                SET mastery = $3, version = version + 1, updated_at = NOW()
                WHERE user_id = $1 AND domain_id = $2
                """,
                session["user_id"],
                session["domain_id"],
                json.dumps(mastery),
            )
            await _sync_subject_progress(
                conn,
                user_id=session["user_id"],
                domain_id=session["domain_id"],
                mastery=mastery,
                now=now,
            )

            diagnostic_count = session["diagnostic_task_count"]
            if session["active_mode"] == "DIAGNOSTIC":
                diagnostic_count += 1

            recent_rows = await conn.fetch(
                """
                SELECT a.outcome
                FROM attempts a
                JOIN concepts c ON c.id = a.concept_id
                WHERE a.user_id = $1 AND c.domain_id = $2
                ORDER BY a.created_at DESC
                LIMIT 5
                """,
                session["user_id"],
                session["domain_id"],
            )
            recent_scores = [OUTCOME_SCORE[row["outcome"]] for row in reversed(recent_rows)]
            _ = difficulty_action(recent_scores)

            concept_rows = await conn.fetch(
                """
                SELECT id
                FROM concepts
                WHERE domain_id = $1
                """,
                session["domain_id"],
            )
            concept_masteries = [_mastery_value(mastery, row["id"]) for row in concept_rows]

            new_mode = selected_mode
            if session["active_mode"] == "DIAGNOSTIC":
                if should_exit_diagnostic(
                    DiagnosticSnapshot(
                        recent_scores=recent_scores,
                        consecutive_completed=diagnostic_count,
                        concept_masteries=concept_masteries,
                        max_tasks_reached=diagnostic_count >= 8,
                    )
                ):
                    new_mode = "CONCEPTUAL"
                else:
                    new_mode = "DIAGNOSTIC"

            await conn.execute(
                """
                UPDATE session_state
                SET status = 'READY',
                    active_mode = $2,
                    diagnostic_task_count = $3,
                    objective_concept_id = $4,
                    version = version + 1,
                    updated_at = NOW()
                WHERE session_id = $1
                """,
                session_id,
                new_mode,
                diagnostic_count,
                new_objective_id,
            )


async def fetch_turn_metrics_summary(
    pool: asyncpg.Pool,
    *,
    since_hours: int = 168,
) -> dict[str, Any]:
    normalized_hours = max(1, int(since_hours))
    window_start = datetime.now(UTC) - timedelta(hours=normalized_hours)
    async with pool.acquire() as conn:
        totals = await conn.fetchrow(
            """
            SELECT
                COUNT(*)::int AS turns,
                COUNT(*) FILTER (WHERE fatigue_signal = TRUE)::int AS fatigue_turns,
                COALESCE(AVG(COALESCE(learner_message_chars, 0)), 0)::float AS avg_learner_chars,
                COALESCE(AVG(COALESCE(tutor_response_chars, 0)), 0)::float AS avg_tutor_chars
            FROM attempts
            WHERE created_at >= $1
            """,
            window_start,
        )
        rows = await conn.fetch(
            """
            SELECT
                mode,
                COUNT(*)::int AS turns,
                COUNT(*) FILTER (WHERE outcome = 'SUCCESS')::int AS success_count,
                COUNT(*) FILTER (WHERE outcome = 'PARTIAL')::int AS partial_count,
                COUNT(*) FILTER (WHERE outcome = 'FAIL')::int AS fail_count,
                COALESCE(AVG(COALESCE(learner_message_chars, 0)), 0)::float AS avg_learner_chars,
                COALESCE(AVG(COALESCE(tutor_response_chars, 0)), 0)::float AS avg_tutor_chars,
                COALESCE(AVG(COALESCE(retry_count, 0)), 0)::float AS avg_retry_count
            FROM attempts
            WHERE created_at >= $1
            GROUP BY mode
            ORDER BY turns DESC, mode ASC
            """,
            window_start,
        )
    by_mode: list[dict[str, Any]] = []
    for row in rows:
        turns = int(row["turns"] or 0)
        success_count = int(row["success_count"] or 0)
        success_rate = (success_count / turns) if turns > 0 else 0.0
        by_mode.append(
            {
                "mode": row["mode"],
                "turns": turns,
                "success_count": success_count,
                "partial_count": int(row["partial_count"] or 0),
                "fail_count": int(row["fail_count"] or 0),
                "success_rate": round(success_rate, 4),
                "avg_learner_chars": float(row["avg_learner_chars"] or 0.0),
                "avg_tutor_chars": float(row["avg_tutor_chars"] or 0.0),
                "avg_retry_count": float(row["avg_retry_count"] or 0.0),
            }
        )
    return {
        "since_hours": normalized_hours,
        "turns": int((totals["turns"] if totals else 0) or 0),
        "fatigue_turns": int((totals["fatigue_turns"] if totals else 0) or 0),
        "avg_learner_chars": float((totals["avg_learner_chars"] if totals else 0.0) or 0.0),
        "avg_tutor_chars": float((totals["avg_tutor_chars"] if totals else 0.0) or 0.0),
        "by_mode": by_mode,
    }


async def _sync_subject_progress(
    conn: asyncpg.Connection,
    *,
    user_id: UUID,
    domain_id: UUID,
    mastery: dict[str, Any],
    now: datetime,
) -> None:
    subject_row = await conn.fetchrow(
        """
        SELECT s.id AS subject_id
        FROM subject_catalog AS s
        JOIN domains AS d ON d.name = s.name
        WHERE d.id = $1
        LIMIT 1
        """,
        domain_id,
    )
    if subject_row is None:
        return

    subject_id = subject_row["subject_id"]
    concept_rows = await conn.fetch(
        """
        SELECT id
        FROM concepts
        WHERE domain_id = $1
        """,
        domain_id,
    )
    if concept_rows:
        scores = [_mastery_value(mastery, row["id"]) for row in concept_rows]
        avg_mastery = float(sum(scores) / len(scores))
    else:
        avg_mastery = 0.0

    attempts_count = await conn.fetchval(
        """
        SELECT COUNT(*)
        FROM attempts AS a
        JOIN concepts AS c ON c.id = a.concept_id
        WHERE a.user_id = $1
          AND c.domain_id = $2
        """,
        user_id,
        domain_id,
    )
    attempts_count = int(attempts_count or 0)

    current_status = await conn.fetchval(
        """
        SELECT status
        FROM learner_subject_progress
        WHERE user_id = $1
          AND subject_id = $2
        """,
        user_id,
        subject_id,
    )

    completed_now = avg_mastery >= 0.75 and attempts_count >= 3
    if current_status == "COMPLETED":
        status = "COMPLETED"
    elif completed_now:
        status = "COMPLETED"
    elif attempts_count > 0:
        status = "IN_PROGRESS"
    else:
        status = "NOT_STARTED"
    completed_at_value = now if status == "COMPLETED" else None

    await conn.execute(
        """
        INSERT INTO learner_subject_progress (user_id, subject_id, status, mastery, completed_at, updated_at)
        VALUES (
            $1,
            $2,
            $3,
            $4,
            $5,
            NOW()
        )
        ON CONFLICT (user_id, subject_id)
        DO UPDATE
        SET status = EXCLUDED.status,
            mastery = EXCLUDED.mastery,
            completed_at = CASE
                WHEN EXCLUDED.status = 'COMPLETED'
                    THEN COALESCE(learner_subject_progress.completed_at, EXCLUDED.completed_at)
                ELSE NULL
            END,
            updated_at = NOW()
        """,
        user_id,
        subject_id,
        status,
        avg_mastery,
        completed_at_value,
    )



def _mastery_entry(mastery: dict[str, Any], concept_id: UUID) -> tuple[float, datetime]:
    raw = mastery.get(str(concept_id), {})
    value = float(raw.get("value", 0.5))
    last_updated_str = raw.get("last_updated")
    if last_updated_str:
        parsed = datetime.fromisoformat(last_updated_str)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return value, parsed.astimezone(UTC)
    return value, datetime.now(UTC)



def _mastery_value(mastery: dict[str, Any], concept_id: UUID | None) -> float:
    if concept_id is None:
        return 0.0
    raw = mastery.get(str(concept_id), {})
    return float(raw.get("value", 0.0))


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


async def _fetch_domain_graph(
    conn: asyncpg.Connection,
    domain_id: UUID,
) -> tuple[list[UUID], dict[UUID, set[UUID]], dict[UUID, set[UUID]]]:
    concept_rows = await conn.fetch(
        """
        SELECT id
        FROM concepts
        WHERE domain_id = $1
        ORDER BY created_at ASC, id ASC
        """,
        domain_id,
    )
    ordered_ids = [UUID(str(row["id"])) for row in concept_rows]
    parents: dict[UUID, set[UUID]] = {cid: set() for cid in ordered_ids}
    children: dict[UUID, set[UUID]] = {cid: set() for cid in ordered_ids}
    if not ordered_ids:
        return [], parents, children

    edge_rows = await conn.fetch(
        """
        SELECT e.parent_id, e.child_id
        FROM concept_edges AS e
        JOIN concepts AS p ON p.id = e.parent_id
        JOIN concepts AS c ON c.id = e.child_id
        WHERE p.domain_id = $1
          AND c.domain_id = $1
        """,
        domain_id,
    )
    for row in edge_rows:
        parent_id = UUID(str(row["parent_id"]))
        child_id = UUID(str(row["child_id"]))
        if parent_id in parents and child_id in parents:
            parents[child_id].add(parent_id)
            children[parent_id].add(child_id)
    return ordered_ids, parents, children


def _is_unlocked(
    concept_id: UUID,
    *,
    parents: dict[UUID, set[UUID]],
    mastery: dict[str, Any],
    prereq_threshold: float = PREREQ_MASTERY_THRESHOLD,
) -> bool:
    prereqs = parents.get(concept_id) or set()
    return all(_mastery_value(mastery, prereq_id) >= prereq_threshold for prereq_id in prereqs)


def _choose_next_objective_id(
    *,
    ordered_ids: list[UUID],
    parents: dict[UUID, set[UUID]],
    children: dict[UUID, set[UUID]],
    mastery: dict[str, Any],
    current_objective_id: UUID | None,
    target_mastery: float = CONCEPT_MASTERY_TARGET,
) -> UUID | None:
    if not ordered_ids:
        return None

    index = {cid: idx for idx, cid in enumerate(ordered_ids)}

    unlocked = [cid for cid in ordered_ids if _is_unlocked(cid, parents=parents, mastery=mastery)]
    candidates = [cid for cid in unlocked if _mastery_value(mastery, cid) < target_mastery]
    if not candidates:
        # Everything is above target; keep the current objective if set, otherwise use the first concept.
        return current_objective_id or ordered_ids[0]

    if current_objective_id is not None:
        child_options = [
            cid for cid in children.get(current_objective_id, set()) if cid in candidates
        ]
        if child_options:
            return min(child_options, key=lambda cid: index.get(cid, 10**9))

    return min(candidates, key=lambda cid: (_mastery_value(mastery, cid), index.get(cid, 10**9)))


async def _select_initial_objective(
    conn: asyncpg.Connection,
    domain_id: UUID,
    mastery: dict[str, Any],
) -> UUID | None:
    ordered_ids, parents, children = await _fetch_domain_graph(conn, domain_id)
    return _choose_next_objective_id(
        ordered_ids=ordered_ids,
        parents=parents,
        children=children,
        mastery=mastery,
        current_objective_id=None,
    )


async def _select_next_objective(
    conn: asyncpg.Connection,
    *,
    domain_id: UUID,
    mastery: dict[str, Any],
    current_objective_id: UUID,
) -> UUID:
    ordered_ids, parents, children = await _fetch_domain_graph(conn, domain_id)
    selected = _choose_next_objective_id(
        ordered_ids=ordered_ids,
        parents=parents,
        children=children,
        mastery=mastery,
        current_objective_id=current_objective_id,
    )
    return selected or current_objective_id


async def _update_retrieval(
    conn: asyncpg.Connection,
    user_id: UUID,
    concept_id: UUID,
    outcome: str,
    now: datetime,
) -> None:
    row = await conn.fetchrow(
        """
        SELECT interval, ease
        FROM retrieval_queue
        WHERE user_id = $1 AND concept_id = $2
        """,
        user_id,
        concept_id,
    )
    interval = int(row["interval"]) if row else 1
    ease = float(row["ease"]) if row else 2.5

    if outcome == "SUCCESS":
        interval = max(1, int(round(interval * ease)))
        ease = min(3.0, ease + 0.05)
    elif outcome == "PARTIAL":
        interval = max(1, int(round(interval * 0.75)))
        ease = max(1.3, ease - 0.05)
    else:
        interval = 1
        ease = max(1.3, ease - 0.2)

    due_at = now + timedelta(days=interval)
    await conn.execute(
        """
        INSERT INTO retrieval_queue (user_id, concept_id, due_at, interval, ease)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (user_id, concept_id)
        DO UPDATE SET due_at = EXCLUDED.due_at,
                      interval = EXCLUDED.interval,
                      ease = EXCLUDED.ease
        """,
        user_id,
        concept_id,
        due_at,
        interval,
        ease,
    )
