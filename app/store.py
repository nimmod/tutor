from __future__ import annotations

import hashlib
import json
import math
import secrets
from datetime import UTC, datetime, timedelta
from collections.abc import Awaitable, Callable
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
CONTENT_MODES = {"learn", "practice", "check", "reflect", "bridge"}
CONTENT_STATUSES = {"draft", "validated", "approved", "published", "retired"}
CONTENT_CHECK_TYPES = {"mcq", "short_answer", "numeric", "proof_skeleton"}
CONTENT_CHECK_INTENTS = {"assess", "reflect", "bridge_support"}
CONTENT_LOW_LOAD_TYPES = {"mcq", "short_answer", "numeric"}
DEFAULT_CONTENT_LOCALE = "en-US"
DEFAULT_CONTENT_READABILITY_PROFILE = "default_13"
CURRICULUM_SPEC_FORMATS = {"json", "yaml"}
AB_SERVING_ELIGIBLE_MODES = {"learn", "practice", "reflect"}
MANDATORY_HUMAN_REVIEW_MODES = {"check", "bridge"}
HUMAN_REVIEW_ELIGIBLE_MODES = {"learn", "practice", "reflect"}
AUTO_AUDIT_SAMPLE_PERCENT = 10
TURN_SUCCESS_SLO_PERCENT = 99.0
TURN_AVAILABILITY_SLO_PERCENT = 99.5
TURN_LATENCY_P95_SLO_MS = 3500.0
TURN_LATENCY_P99_SLO_MS = 7000.0
REPLAY_VALIDATION_PASS_SLO_PERCENT = 99.9
AVAILABILITY_BUDGET_FRACTION = 0.005
SUCCESS_BUDGET_FRACTION = 0.01
BURN_WINDOWS: tuple[tuple[int, float], ...] = (
    (1, 10.0),
    (6, 25.0),
    (72, 50.0),
)
AGENT_P95_SLO_MS: dict[str, float] = {
    "learner_modeler": 200.0,
    "navigator": 250.0,
    "bridge_planner": 600.0,
    "pedagogy": 2200.0,
    "assessor": 450.0,
    "safety_policy": 350.0,
    "response_editor": 300.0,
}
GOVERNANCE_MIN_DAILY_DECISIONS = 50
CONTENT_UNIT_SELECT_COLUMNS = """
    content_unit_id,
    curriculum_id,
    curriculum_version,
    node_id,
    mode,
    locale,
    readability_profile,
    content_version,
    status,
    body,
    metadata,
    provenance,
    integrity,
    created_at,
    updated_at,
    published_at,
    retired_at
"""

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


def _require_content_str(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required")
    return value.strip()


def _require_content_dict(value: Any, *, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def _require_content_list(value: Any, *, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")
    return value


def _validate_content_check(check: Any, *, index: int) -> None:
    payload = _require_content_dict(check, field=f"body.checks[{index}]")
    _require_content_str(payload.get("check_id"), field=f"body.checks[{index}].check_id")
    check_type = _require_content_str(payload.get("type"), field=f"body.checks[{index}].type")
    if check_type not in CONTENT_CHECK_TYPES:
        raise ValueError(f"body.checks[{index}].type '{check_type}' is not supported")
    intent = str(payload.get("intent", "assess")).strip() or "assess"
    if intent not in CONTENT_CHECK_INTENTS:
        raise ValueError(f"body.checks[{index}].intent '{intent}' is not supported")
    _require_content_str(payload.get("prompt"), field=f"body.checks[{index}].prompt")

    estimated_seconds = payload.get("estimated_seconds")
    if not isinstance(estimated_seconds, int) or estimated_seconds <= 0:
        raise ValueError(f"body.checks[{index}].estimated_seconds must be a positive integer")

    expected_answer = _require_content_dict(
        payload.get("expected_answer"),
        field=f"body.checks[{index}].expected_answer",
    )
    rubric = _require_content_dict(payload.get("rubric"), field=f"body.checks[{index}].rubric")
    criteria = _require_content_list(rubric.get("criteria"), field=f"body.checks[{index}].rubric.criteria")
    for criteria_idx, criterion in enumerate(criteria):
        criterion_payload = _require_content_dict(
            criterion,
            field=f"body.checks[{index}].rubric.criteria[{criteria_idx}]",
        )
        _require_content_str(
            criterion_payload.get("label"),
            field=f"body.checks[{index}].rubric.criteria[{criteria_idx}].label",
        )
        max_points = criterion_payload.get("max_points")
        if not isinstance(max_points, int) or max_points < 1:
            raise ValueError(
                f"body.checks[{index}].rubric.criteria[{criteria_idx}].max_points must be >= 1"
            )
        _require_content_str(
            criterion_payload.get("guidance"),
            field=f"body.checks[{index}].rubric.criteria[{criteria_idx}].guidance",
        )

    if check_type == "mcq":
        options = _require_content_list(payload.get("options"), field=f"body.checks[{index}].options")
        if len(options) < 2:
            raise ValueError(f"body.checks[{index}].options must include at least 2 options for mcq")
        for option_idx, option in enumerate(options):
            _require_content_str(option, field=f"body.checks[{index}].options[{option_idx}]")
        mcq = _require_content_dict(expected_answer.get("mcq"), field=f"body.checks[{index}].expected_answer.mcq")
        correct_index = mcq.get("correct_option_index")
        if not isinstance(correct_index, int) or correct_index < 0 or correct_index >= len(options):
            raise ValueError(
                f"body.checks[{index}].expected_answer.mcq.correct_option_index must reference options"
            )
        return

    if check_type == "short_answer":
        short_answer = _require_content_dict(
            expected_answer.get("short_answer"),
            field=f"body.checks[{index}].expected_answer.short_answer",
        )
        patterns = _require_content_list(
            short_answer.get("accepted_patterns"),
            field=f"body.checks[{index}].expected_answer.short_answer.accepted_patterns",
        )
        if not patterns:
            raise ValueError(
                f"body.checks[{index}].expected_answer.short_answer.accepted_patterns must be non-empty"
            )
        for pattern_idx, pattern in enumerate(patterns):
            _require_content_str(
                pattern,
                field=(
                    f"body.checks[{index}].expected_answer.short_answer.accepted_patterns[{pattern_idx}]"
                ),
            )
        case_sensitive = short_answer.get("case_sensitive")
        if not isinstance(case_sensitive, bool):
            raise ValueError(
                f"body.checks[{index}].expected_answer.short_answer.case_sensitive must be boolean"
            )
        return

    if check_type == "numeric":
        numeric = _require_content_dict(
            expected_answer.get("numeric"),
            field=f"body.checks[{index}].expected_answer.numeric",
        )
        numeric_fields = ("target", "min", "max", "tolerance")
        for key in numeric_fields:
            value = numeric.get(key)
            if value is not None and not isinstance(value, (int, float)):
                raise ValueError(f"body.checks[{index}].expected_answer.numeric.{key} must be numeric")
        return

    proof = _require_content_dict(
        expected_answer.get("proof_skeleton"),
        field=f"body.checks[{index}].expected_answer.proof_skeleton",
    )
    required_steps = _require_content_list(
        proof.get("required_steps"),
        field=f"body.checks[{index}].expected_answer.proof_skeleton.required_steps",
    )
    if not required_steps:
        raise ValueError(
            f"body.checks[{index}].expected_answer.proof_skeleton.required_steps must be non-empty"
        )
    for step_idx, step in enumerate(required_steps):
        _require_content_str(
            step,
            field=f"body.checks[{index}].expected_answer.proof_skeleton.required_steps[{step_idx}]",
        )
    optional_steps = proof.get("optional_steps")
    if optional_steps is not None:
        optional_list = _require_content_list(
            optional_steps,
            field=f"body.checks[{index}].expected_answer.proof_skeleton.optional_steps",
        )
        for step_idx, step in enumerate(optional_list):
            _require_content_str(
                step,
                field=f"body.checks[{index}].expected_answer.proof_skeleton.optional_steps[{step_idx}]",
            )


def _validate_content_mode_minimums(body: dict[str, Any], *, mode: str) -> None:
    checks = body.get("checks") if isinstance(body.get("checks"), list) else []
    hints = body.get("hints") if isinstance(body.get("hints"), list) else []
    misconceptions = (
        body.get("misconceptions") if isinstance(body.get("misconceptions"), list) else []
    )
    explanation_blocks = (
        body.get("explanation_blocks") if isinstance(body.get("explanation_blocks"), list) else []
    )

    if mode == "learn":
        if len(explanation_blocks) < 1:
            raise ValueError("learn mode requires at least one explanation block")
        if len(hints) < 1 and len(misconceptions) < 1:
            raise ValueError("learn mode requires at least one hint or misconception")
        return

    if mode == "practice":
        if len(checks) < 1:
            raise ValueError("practice mode requires at least one check")
        if len(hints) < 1:
            raise ValueError("practice mode requires at least one hint")
        return

    if mode == "check":
        if len(checks) < 1:
            raise ValueError("check mode requires at least one check")
        return

    if mode == "reflect":
        for check in checks:
            if not isinstance(check, dict):
                continue
            if check.get("type") == "short_answer" and str(check.get("intent", "assess")) == "reflect":
                return
        raise ValueError("reflect mode requires at least one short_answer check with intent=reflect")

    bridge_step_note = body.get("bridge_step_note")
    if not isinstance(bridge_step_note, str) or not bridge_step_note.strip():
        raise ValueError("bridge mode requires a non-empty bridge_step_note")
    for check in checks:
        if not isinstance(check, dict):
            continue
        check_type = check.get("type")
        estimated_seconds = check.get("estimated_seconds")
        if (
            isinstance(check_type, str)
            and check_type in CONTENT_LOW_LOAD_TYPES
            and isinstance(estimated_seconds, int)
            and estimated_seconds <= 180
        ):
            return
    raise ValueError("bridge mode requires at least one low-load check with estimated_seconds <= 180")


def validate_content_unit_payload(
    *,
    curriculum_id: str,
    curriculum_version: int,
    node_id: str,
    mode: str,
    locale: str,
    readability_profile: str,
    body: dict[str, Any],
    metadata: dict[str, Any],
    provenance: dict[str, Any],
    integrity: dict[str, Any],
) -> None:
    _require_content_str(curriculum_id, field="curriculum_id")
    if not isinstance(curriculum_version, int) or curriculum_version < 1:
        raise ValueError("curriculum_version must be an integer >= 1")
    _require_content_str(node_id, field="node_id")
    normalized_mode = _require_content_str(mode, field="mode")
    if normalized_mode not in CONTENT_MODES:
        raise ValueError(f"mode '{normalized_mode}' is not supported")
    _require_content_str(locale, field="locale")
    _require_content_str(readability_profile, field="readability_profile")

    body_payload = _require_content_dict(body, field="body")
    metadata_payload = _require_content_dict(metadata, field="metadata")
    _require_content_dict(provenance, field="provenance")
    integrity_payload = _require_content_dict(integrity, field="integrity")

    for key in ("explanation_blocks", "worked_examples", "checks", "hints", "misconceptions"):
        if key in body_payload:
            _require_content_list(body_payload[key], field=f"body.{key}")
    checks = body_payload.get("checks")
    if isinstance(checks, list):
        for check_idx, check in enumerate(checks):
            _validate_content_check(check, index=check_idx)

    difficulty = metadata_payload.get("difficulty")
    if difficulty is not None:
        if not isinstance(difficulty, (int, float)):
            raise ValueError("metadata.difficulty must be numeric in [0,1]")
        if float(difficulty) < 0.0 or float(difficulty) > 1.0:
            raise ValueError("metadata.difficulty must be in [0,1]")

    _require_content_str(integrity_payload.get("canonical_hash"), field="integrity.canonical_hash")
    _require_content_str(integrity_payload.get("schema_version"), field="integrity.schema_version")
    _validate_content_mode_minimums(body_payload, mode=normalized_mode)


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


async def ensure_content_builder_tables(pool: asyncpg.Pool) -> None:
    statements = [
        """
        CREATE TABLE IF NOT EXISTS content_builder_sessions (
            session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            subject TEXT NOT NULL,
            current_stage_index INT NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'COMPLETE')),
            profile_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            subject_context TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS content_builder_messages (
            id BIGSERIAL PRIMARY KEY,
            session_id UUID NOT NULL REFERENCES content_builder_sessions(session_id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('system', 'user', 'agent')),
            stage_key TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS content_builder_artifacts (
            artifact_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            session_id UUID NOT NULL REFERENCES content_builder_sessions(session_id) ON DELETE CASCADE,
            stage_key TEXT NOT NULL,
            version INT NOT NULL,
            summary TEXT NOT NULL,
            content TEXT NOT NULL,
            profile_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (session_id, stage_key, version)
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_builder_sessions_user_updated
        ON content_builder_sessions(user_id, updated_at DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_builder_messages_session_created
        ON content_builder_messages(session_id, created_at ASC, id ASC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_builder_artifacts_session_stage_version
        ON content_builder_artifacts(session_id, stage_key, version DESC)
        """,
    ]
    async with pool.acquire() as conn:
        for statement in statements:
            await conn.execute(statement)


async def ensure_learning_content_tables(pool: asyncpg.Pool) -> None:
    statements = [
        """
        CREATE TABLE IF NOT EXISTS learning_content_units (
            content_unit_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            curriculum_id TEXT NOT NULL,
            curriculum_version INT NOT NULL CHECK (curriculum_version >= 1),
            node_id TEXT NOT NULL,
            mode TEXT NOT NULL CHECK (mode IN ('learn', 'practice', 'check', 'reflect', 'bridge')),
            locale TEXT NOT NULL DEFAULT 'en-US',
            readability_profile TEXT NOT NULL DEFAULT 'default_13',
            content_version INT NOT NULL CHECK (content_version >= 1),
            status TEXT NOT NULL CHECK (status IN ('draft', 'validated', 'approved', 'published', 'retired')),
            body JSONB NOT NULL,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
            provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
            integrity JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            published_at TIMESTAMPTZ,
            retired_at TIMESTAMPTZ,
            UNIQUE (curriculum_id, curriculum_version, node_id, mode, locale, readability_profile, content_version)
        )
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_learning_content_units_active_published
        ON learning_content_units (curriculum_id, curriculum_version, node_id, mode, locale, readability_profile)
        WHERE status = 'published'
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_learning_content_units_lookup
        ON learning_content_units (curriculum_id, curriculum_version, node_id, mode, locale, readability_profile, status)
        """,
        """
        CREATE TABLE IF NOT EXISTS learning_content_generation_runs (
            generation_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            request_id TEXT NOT NULL UNIQUE,
            curriculum_id TEXT NOT NULL,
            curriculum_version INT NOT NULL CHECK (curriculum_version >= 1),
            node_id TEXT NOT NULL,
            mode TEXT NOT NULL CHECK (mode IN ('learn', 'practice', 'check', 'reflect', 'bridge')),
            locale TEXT NOT NULL,
            readability_profile TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('ok', 'blocked', 'failed')),
            diagnostics JSONB NOT NULL DEFAULT '{}'::jsonb,
            request_payload JSONB NOT NULL,
            response_payload JSONB NOT NULL,
            content_unit_id UUID REFERENCES learning_content_units(content_unit_id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS learning_content_validation_runs (
            validation_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            content_unit_id UUID NOT NULL REFERENCES learning_content_units(content_unit_id) ON DELETE CASCADE,
            gate TEXT NOT NULL CHECK (gate IN ('deterministic', 'quality', 'safety')),
            outcome TEXT NOT NULL CHECK (outcome IN ('passed', 'failed', 'warning')),
            errors JSONB NOT NULL DEFAULT '[]'::jsonb,
            warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
            details JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_learning_content_generation_runs_lookup
        ON learning_content_generation_runs (
            curriculum_id, curriculum_version, node_id, mode, locale, readability_profile, created_at DESC
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_learning_content_validation_runs_content
        ON learning_content_validation_runs (content_unit_id, created_at DESC)
        """,
    ]
    async with pool.acquire() as conn:
        for statement in statements:
            await conn.execute(statement)


async def ensure_curriculum_spec_tables(pool: asyncpg.Pool) -> None:
    statements = [
        """
        CREATE TABLE IF NOT EXISTS curriculum_specs (
            curriculum_id TEXT NOT NULL,
            curriculum_version INT NOT NULL CHECK (curriculum_version >= 1),
            spec_version TEXT NOT NULL,
            source_format TEXT NOT NULL CHECK (source_format IN ('json', 'yaml')),
            payload JSONB NOT NULL,
            imported_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (curriculum_id, curriculum_version)
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_curriculum_specs_curriculum
        ON curriculum_specs (curriculum_id, curriculum_version DESC)
        """,
    ]
    async with pool.acquire() as conn:
        for statement in statements:
            await conn.execute(statement)


async def _insert_content_unit_draft_on_conn(
    conn: asyncpg.Connection,
    *,
    curriculum_id: str,
    curriculum_version: int,
    node_id: str,
    mode: str,
    body: dict[str, Any],
    metadata: dict[str, Any],
    provenance: dict[str, Any],
    integrity: dict[str, Any],
    locale: str,
    readability_profile: str,
) -> dict[str, Any]:
    next_version = await conn.fetchval(
        """
        SELECT COALESCE(MAX(content_version), 0) + 1
        FROM learning_content_units
        WHERE curriculum_id = $1
          AND curriculum_version = $2
          AND node_id = $3
          AND mode = $4
          AND locale = $5
          AND readability_profile = $6
        """,
        curriculum_id,
        curriculum_version,
        node_id,
        mode,
        locale,
        readability_profile,
    )
    content_version = int(next_version or 1)
    row = await conn.fetchrow(
        f"""
        INSERT INTO learning_content_units (
            curriculum_id,
            curriculum_version,
            node_id,
            mode,
            locale,
            readability_profile,
            content_version,
            status,
            body,
            metadata,
            provenance,
            integrity
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, 'draft', $8::jsonb, $9::jsonb, $10::jsonb, $11::jsonb)
        RETURNING {CONTENT_UNIT_SELECT_COLUMNS}
        """,
        curriculum_id,
        curriculum_version,
        node_id,
        mode,
        locale,
        readability_profile,
        content_version,
        json.dumps(body),
        json.dumps(metadata),
        json.dumps(provenance),
        json.dumps(integrity),
    )
    if row is None:
        raise RuntimeError("Could not create content unit draft")
    return _normalize_content_unit_record(dict(row))


async def _insert_content_validation_run(
    conn: asyncpg.Connection,
    *,
    content_unit_id: UUID | str,
    gate: str,
    outcome: str,
    errors: list[str] | None = None,
    warnings: list[str] | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = await conn.fetchrow(
        """
        INSERT INTO learning_content_validation_runs (
            content_unit_id,
            gate,
            outcome,
            errors,
            warnings,
            details
        )
        VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6::jsonb)
        RETURNING validation_run_id, content_unit_id, gate, outcome, errors, warnings, details, created_at
        """,
        content_unit_id,
        gate,
        outcome,
        json.dumps(errors or []),
        json.dumps(warnings or []),
        json.dumps(details or {}),
    )
    if row is None:
        raise RuntimeError("Could not insert content validation run")
    return dict(row)


def _normalize_content_unit_record(payload: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    for key in ("body", "metadata", "provenance", "integrity"):
        normalized[key] = _as_dict(normalized.get(key))
    return normalized


def _validate_generate_content_request_payload(payload: dict[str, Any]) -> dict[str, Any]:
    request = _require_content_dict(payload, field="GenerateContentRequest")
    _require_content_str(request.get("request_id"), field="request_id")
    _require_content_str(request.get("curriculum_id"), field="curriculum_id")
    curriculum_version = request.get("curriculum_version")
    if not isinstance(curriculum_version, int) or curriculum_version < 1:
        raise ValueError("curriculum_version must be an integer >= 1")
    _require_content_str(request.get("node_id"), field="node_id")
    mode = _require_content_str(request.get("mode"), field="mode")
    if mode not in CONTENT_MODES:
        raise ValueError(f"mode '{mode}' is not supported")
    _require_content_str(request.get("locale"), field="locale")
    _require_content_str(request.get("readability_profile"), field="readability_profile")
    _require_content_dict(request.get("constraints"), field="constraints")
    _require_content_dict(request.get("context"), field="context")
    policy_versions = _require_content_dict(request.get("policy_versions"), field="policy_versions")
    _require_content_str(
        policy_versions.get("generation_policy_version"),
        field="policy_versions.generation_policy_version",
    )
    _require_content_str(
        policy_versions.get("safety_policy_version"),
        field="policy_versions.safety_policy_version",
    )
    return request


def _validate_generate_content_response_payload(
    payload: dict[str, Any],
    *,
    expected_request_id: str,
) -> dict[str, Any]:
    response = _require_content_dict(payload, field="GenerateContentResponse")
    request_id = _require_content_str(response.get("request_id"), field="request_id")
    if request_id != expected_request_id:
        raise ValueError("GenerateContentResponse.request_id must equal GenerateContentRequest.request_id")
    status = _require_content_str(response.get("status"), field="status")
    if status not in {"ok", "blocked", "failed"}:
        raise ValueError(f"status '{status}' is not supported")
    diagnostics = response.get("diagnostics")
    if diagnostics is not None:
        _require_content_dict(diagnostics, field="diagnostics")
    draft_content_unit = response.get("draft_content_unit")
    if status == "ok":
        _require_content_dict(draft_content_unit, field="draft_content_unit")
    return response


async def create_content_unit_draft(
    pool: asyncpg.Pool,
    *,
    curriculum_id: str,
    curriculum_version: int,
    node_id: str,
    mode: str,
    body: dict[str, Any],
    metadata: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
    integrity: dict[str, Any],
    locale: str = DEFAULT_CONTENT_LOCALE,
    readability_profile: str = DEFAULT_CONTENT_READABILITY_PROFILE,
) -> dict[str, Any]:
    metadata_payload = metadata or {}
    provenance_payload = provenance or {}
    validate_content_unit_payload(
        curriculum_id=curriculum_id,
        curriculum_version=curriculum_version,
        node_id=node_id,
        mode=mode,
        locale=locale,
        readability_profile=readability_profile,
        body=body,
        metadata=metadata_payload,
        provenance=provenance_payload,
        integrity=integrity,
    )

    async with pool.acquire() as conn:
        async with conn.transaction():
            return await _insert_content_unit_draft_on_conn(
                conn,
                curriculum_id=curriculum_id,
                curriculum_version=curriculum_version,
                node_id=node_id,
                mode=mode,
                body=body,
                metadata=metadata_payload,
                provenance=provenance_payload,
                integrity=integrity,
                locale=locale,
                readability_profile=readability_profile,
            )


async def fetch_content_unit(
    pool: asyncpg.Pool,
    *,
    content_unit_id: UUID | str,
) -> dict[str, Any] | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"""
            SELECT {CONTENT_UNIT_SELECT_COLUMNS}
            FROM learning_content_units
            WHERE content_unit_id = $1
            """,
            content_unit_id,
        )
    return _normalize_content_unit_record(dict(row)) if row else None


def _validate_content_status_transition(current_status: str, target_status: str) -> None:
    transitions: dict[str, set[str]] = {
        "draft": {"validated", "retired"},
        "validated": {"approved", "retired"},
        "approved": {"published", "retired"},
        "published": {"retired"},
        "retired": set(),
    }
    if target_status == current_status:
        return
    if target_status not in transitions.get(current_status, set()):
        raise ValueError(f"Invalid content status transition: {current_status} -> {target_status}")


def _review_audit_bucket_for_content_unit(
    *,
    curriculum_id: str,
    curriculum_version: int,
    node_id: str,
    mode: str,
    locale: str,
    readability_profile: str,
    content_version: int,
) -> int:
    key = (
        f"{curriculum_id}:{curriculum_version}:{node_id}:{mode}:{locale}:"
        f"{readability_profile}:{content_version}"
    )
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest(), 16) % 100


async def _is_first_publish_for_content_scope(
    conn: asyncpg.Connection,
    *,
    current: asyncpg.Record,
) -> bool:
    prior_published_count = await conn.fetchval(
        """
        SELECT COUNT(*)
        FROM learning_content_units
        WHERE curriculum_id = $1
          AND curriculum_version = $2
          AND node_id = $3
          AND mode = $4
          AND locale = $5
          AND readability_profile = $6
          AND content_unit_id <> $7
          AND published_at IS NOT NULL
        """,
        current["curriculum_id"],
        current["curriculum_version"],
        current["node_id"],
        current["mode"],
        current["locale"],
        current["readability_profile"],
        current["content_unit_id"],
    )
    return int(prior_published_count or 0) == 0


async def _content_has_safety_warning(
    conn: asyncpg.Connection,
    *,
    content_unit_id: UUID | str,
) -> bool:
    warning_count = await conn.fetchval(
        """
        SELECT COUNT(*)
        FROM learning_content_validation_runs
        WHERE content_unit_id = $1
          AND gate = 'safety'
          AND outcome = 'warning'
        """,
        content_unit_id,
    )
    return int(warning_count or 0) > 0


async def _content_has_safety_pass(
    conn: asyncpg.Connection,
    *,
    content_unit_id: UUID | str,
) -> bool:
    pass_count = await conn.fetchval(
        """
        SELECT COUNT(*)
        FROM learning_content_validation_runs
        WHERE content_unit_id = $1
          AND gate = 'safety'
          AND outcome = 'passed'
        """,
        content_unit_id,
    )
    return int(pass_count or 0) > 0


async def _compute_publish_review_policy(
    conn: asyncpg.Connection,
    *,
    current: asyncpg.Record,
) -> dict[str, Any]:
    mode = str(current["mode"])
    if mode in MANDATORY_HUMAN_REVIEW_MODES:
        return {
            "requires_human_review": True,
            "review_policy_applied": "mandatory_human_review_mode",
            "auto_approval_permitted": False,
        }

    first_publish = await _is_first_publish_for_content_scope(conn, current=current)
    if first_publish:
        return {
            "requires_human_review": True,
            "review_policy_applied": "first_publish_human_review",
            "auto_approval_permitted": False,
        }

    safety_warning = await _content_has_safety_warning(
        conn,
        content_unit_id=current["content_unit_id"],
    )
    if safety_warning:
        return {
            "requires_human_review": True,
            "review_policy_applied": "safety_warning_human_review",
            "auto_approval_permitted": False,
        }

    safety_pass = await _content_has_safety_pass(
        conn,
        content_unit_id=current["content_unit_id"],
    )
    if not safety_pass:
        return {
            "requires_human_review": True,
            "review_policy_applied": "missing_safety_pass_human_review",
            "auto_approval_permitted": False,
        }

    if mode in HUMAN_REVIEW_ELIGIBLE_MODES:
        audit_bucket = _review_audit_bucket_for_content_unit(
            curriculum_id=str(current["curriculum_id"]),
            curriculum_version=int(current["curriculum_version"]),
            node_id=str(current["node_id"]),
            mode=mode,
            locale=str(current["locale"]),
            readability_profile=str(current["readability_profile"]),
            content_version=int(current["content_version"]),
        )
        if audit_bucket < AUTO_AUDIT_SAMPLE_PERCENT:
            return {
                "requires_human_review": True,
                "review_policy_applied": "random_audit_human_review",
                "auto_approval_permitted": False,
            }

    return {
        "requires_human_review": False,
        "review_policy_applied": "auto_approved",
        "auto_approval_permitted": True,
    }


async def transition_content_unit_status(
    pool: asyncpg.Pool,
    *,
    content_unit_id: UUID | str,
    target_status: str,
    reviewer_id: str | None = None,
    approval_reason: str | None = None,
) -> dict[str, Any]:
    normalized_target = _require_content_str(target_status, field="target_status")
    if normalized_target not in CONTENT_STATUSES:
        raise ValueError(f"Unsupported target_status '{normalized_target}'")
    normalized_reviewer_id = _normalize_optional_text(reviewer_id)
    normalized_approval_reason = _normalize_optional_text(approval_reason)

    validation_failure: str | None = None
    row: asyncpg.Record | None = None
    async with pool.acquire() as conn:
        async with conn.transaction():
            current = await conn.fetchrow(
                f"""
                SELECT {CONTENT_UNIT_SELECT_COLUMNS}
                FROM learning_content_units
                WHERE content_unit_id = $1
                FOR UPDATE
                """,
                content_unit_id,
            )
            if current is None:
                raise ValueError("content_unit_id not found")

            current_status = str(current["status"])
            _validate_content_status_transition(current_status, normalized_target)
            if current_status == normalized_target:
                row = await conn.fetchrow(
                    f"""
                    SELECT {CONTENT_UNIT_SELECT_COLUMNS}
                    FROM learning_content_units
                    WHERE content_unit_id = $1
                    """,
                    content_unit_id,
                )
                if row is None:
                    raise RuntimeError("Could not load content unit after no-op transition")
                return _normalize_content_unit_record(dict(row))

            if normalized_target == "validated":
                try:
                    validate_content_unit_payload(
                        curriculum_id=str(current["curriculum_id"]),
                        curriculum_version=int(current["curriculum_version"]),
                        node_id=str(current["node_id"]),
                        mode=str(current["mode"]),
                        locale=str(current["locale"]),
                        readability_profile=str(current["readability_profile"]),
                        body=_as_dict(current["body"]),
                        metadata=_as_dict(current["metadata"]),
                        provenance=_as_dict(current["provenance"]),
                        integrity=_as_dict(current["integrity"]),
                    )
                    await _insert_content_validation_run(
                        conn,
                        content_unit_id=current["content_unit_id"],
                        gate="deterministic",
                        outcome="passed",
                        errors=[],
                        warnings=[],
                        details={"transition_target": "validated"},
                    )
                except ValueError as exc:
                    validation_failure = str(exc)
                    await _insert_content_validation_run(
                        conn,
                        content_unit_id=current["content_unit_id"],
                        gate="deterministic",
                        outcome="failed",
                        errors=[validation_failure],
                        warnings=[],
                        details={"transition_target": "validated"},
                    )
                    row = await conn.fetchrow(
                        f"""
                        SELECT {CONTENT_UNIT_SELECT_COLUMNS}
                        FROM learning_content_units
                        WHERE content_unit_id = $1
                        """,
                        content_unit_id,
                    )

            if normalized_target in {"approved", "published"} and validation_failure is None:
                validation_count = await conn.fetchval(
                    """
                    SELECT COUNT(*)
                    FROM learning_content_validation_runs
                    WHERE content_unit_id = $1
                      AND gate = 'deterministic'
                      AND outcome = 'passed'
                    """,
                    current["content_unit_id"],
                )
                if not isinstance(validation_count, int) or validation_count < 1:
                    raise ValueError("content unit must pass deterministic validation before approval/publish")

            if validation_failure is not None:
                if row is None:
                    row = await conn.fetchrow(
                        f"""
                        SELECT {CONTENT_UNIT_SELECT_COLUMNS}
                        FROM learning_content_units
                        WHERE content_unit_id = $1
                        """,
                        content_unit_id,
                    )
            else:
                if normalized_target == "published":
                    review_policy = await _compute_publish_review_policy(conn, current=current)
                    requires_human = bool(review_policy["requires_human_review"])
                    if requires_human and normalized_reviewer_id is None:
                        raise ValueError(
                            "human review is required before publishing this content unit; reviewer_id is missing"
                        )
                    if normalized_reviewer_id is not None and normalized_approval_reason is None:
                        raise ValueError("approval_reason is required when reviewer_id is provided")

                    applied_policy = str(review_policy["review_policy_applied"])
                    if normalized_reviewer_id is not None and not requires_human:
                        applied_policy = "human_optional_review"
                    if normalized_reviewer_id is None and normalized_approval_reason is None:
                        normalized_approval_reason = "auto-approved after deterministic + safety validation"

                    provenance_payload = _as_dict(current["provenance"])
                    provenance_payload["publish_review"] = {
                        "review_policy_applied": applied_policy,
                        "reviewer_id": normalized_reviewer_id,
                        "approval_reason": normalized_approval_reason,
                        "approved_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    }

                    await conn.execute(
                        """
                        UPDATE learning_content_units
                        SET status = 'retired',
                            retired_at = COALESCE(retired_at, NOW()),
                            updated_at = NOW()
                        WHERE curriculum_id = $1
                          AND curriculum_version = $2
                          AND node_id = $3
                          AND mode = $4
                          AND locale = $5
                          AND readability_profile = $6
                          AND status = 'published'
                          AND content_unit_id <> $7
                        """,
                        current["curriculum_id"],
                        current["curriculum_version"],
                        current["node_id"],
                        current["mode"],
                        current["locale"],
                        current["readability_profile"],
                        current["content_unit_id"],
                    )
                else:
                    provenance_payload = _as_dict(current["provenance"])

                row = await conn.fetchrow(
                    f"""
                    UPDATE learning_content_units
                    SET status = $2,
                        provenance = $3::jsonb,
                        updated_at = NOW(),
                        published_at = CASE
                            WHEN $2 = 'published' THEN COALESCE(published_at, NOW())
                            ELSE published_at
                        END,
                        retired_at = CASE
                            WHEN $2 = 'retired' THEN COALESCE(retired_at, NOW())
                            WHEN $2 = 'published' THEN NULL
                            ELSE retired_at
                        END
                    WHERE content_unit_id = $1
                    RETURNING {CONTENT_UNIT_SELECT_COLUMNS}
                    """,
                    content_unit_id,
                    normalized_target,
                    json.dumps(provenance_payload),
                )
    if validation_failure is not None:
        raise ValueError(validation_failure)
    if row is None:
        raise RuntimeError("Could not transition content unit status")
    return _normalize_content_unit_record(dict(row))


async def fetch_content_validation_runs(
    pool: asyncpg.Pool,
    *,
    content_unit_id: UUID | str,
) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT validation_run_id, content_unit_id, gate, outcome, errors, warnings, details, created_at
            FROM learning_content_validation_runs
            WHERE content_unit_id = $1
            ORDER BY created_at ASC, validation_run_id ASC
            """,
            content_unit_id,
        )
    return [dict(row) for row in rows]


async def record_content_validation_run(
    pool: asyncpg.Pool,
    *,
    content_unit_id: UUID | str,
    gate: str,
    outcome: str,
    errors: list[str] | None = None,
    warnings: list[str] | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_gate = _require_content_str(gate, field="gate")
    if normalized_gate not in {"deterministic", "quality", "safety"}:
        raise ValueError(f"Unsupported gate '{normalized_gate}'")
    normalized_outcome = _require_content_str(outcome, field="outcome")
    if normalized_outcome not in {"passed", "failed", "warning"}:
        raise ValueError(f"Unsupported outcome '{normalized_outcome}'")
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await _insert_content_validation_run(
                conn,
                content_unit_id=content_unit_id,
                gate=normalized_gate,
                outcome=normalized_outcome,
                errors=errors,
                warnings=warnings,
                details=details,
            )
    return row


async def fetch_content_generation_run(
    pool: asyncpg.Pool,
    *,
    request_id: str,
) -> dict[str, Any] | None:
    normalized_request_id = _require_content_str(request_id, field="request_id")
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT
                generation_run_id,
                request_id,
                curriculum_id,
                curriculum_version,
                node_id,
                mode,
                locale,
                readability_profile,
                status,
                diagnostics,
                request_payload,
                response_payload,
                content_unit_id,
                created_at
            FROM learning_content_generation_runs
            WHERE request_id = $1
            """,
            normalized_request_id,
        )
    return dict(row) if row else None


def _locale_language(locale: str) -> str:
    normalized = locale.strip()
    if not normalized:
        return ""
    return normalized.split("-", 1)[0].lower()


def _resolve_same_language_fallback_locales(
    requested_locale: str,
    locale_fallback_map: dict[str, list[str]] | None,
) -> list[str]:
    if not locale_fallback_map:
        return []
    normalized_map: dict[str, list[str]] = {}
    for raw_key, raw_value in locale_fallback_map.items():
        if not isinstance(raw_key, str):
            continue
        normalized_map[raw_key.strip().lower()] = raw_value
    normalized_requested = requested_locale.strip().lower()
    requested_language = _locale_language(requested_locale)
    candidates: list[str] = []
    seen: set[str] = {normalized_requested}
    for key in (normalized_requested, requested_language):
        raw_locales = normalized_map.get(key)
        if not isinstance(raw_locales, list):
            continue
        for locale in raw_locales:
            if not isinstance(locale, str):
                continue
            normalized_locale = locale.strip()
            if not normalized_locale:
                continue
            if _locale_language(normalized_locale) != requested_language:
                continue
            lowered = normalized_locale.lower()
            if lowered in seen:
                continue
            seen.add(lowered)
            candidates.append(normalized_locale)
    return candidates


def _normalize_ab_experiment(
    *,
    ab_experiment: dict[str, Any] | None,
    mode: str,
) -> dict[str, Any] | None:
    if not isinstance(ab_experiment, dict):
        return None
    enabled = bool(ab_experiment.get("enabled", True))
    if not enabled:
        return None
    if mode not in AB_SERVING_ELIGIBLE_MODES:
        return None
    mode_allowlist = ab_experiment.get("modes")
    if mode_allowlist is not None:
        if not isinstance(mode_allowlist, list):
            raise ValueError("ab_experiment.modes must be a list when provided")
        normalized_modes = {
            str(candidate).strip()
            for candidate in mode_allowlist
            if isinstance(candidate, str) and str(candidate).strip()
        }
        if mode not in normalized_modes:
            return None

    experiment_id = _require_content_str(
        ab_experiment.get("experiment_id"),
        field="ab_experiment.experiment_id",
    )
    assignment_method = str(ab_experiment.get("assignment_method", "sha256_bucket")).strip() or "sha256_bucket"
    variants_payload = _require_content_list(ab_experiment.get("variants"), field="ab_experiment.variants")
    if not variants_payload:
        raise ValueError("ab_experiment.variants must not be empty")

    normalized_variants: list[dict[str, Any]] = []
    has_control = False
    total_weight = 0
    for index, variant in enumerate(variants_payload):
        variant_payload = _require_content_dict(variant, field=f"ab_experiment.variants[{index}]")
        variant_id = _require_content_str(
            variant_payload.get("variant_id"),
            field=f"ab_experiment.variants[{index}].variant_id",
        )
        weight_raw = variant_payload.get("weight", 1)
        if not isinstance(weight_raw, int) or weight_raw < 0:
            raise ValueError(f"ab_experiment.variants[{index}].weight must be an integer >= 0")
        if variant_id == "control":
            has_control = True
        total_weight += int(weight_raw)
        locale_override = variant_payload.get("locale")
        if locale_override is not None:
            locale_override = _require_content_str(
                locale_override,
                field=f"ab_experiment.variants[{index}].locale",
            )
        profile_override = variant_payload.get("readability_profile")
        if profile_override is not None:
            profile_override = _require_content_str(
                profile_override,
                field=f"ab_experiment.variants[{index}].readability_profile",
            )
        normalized_variants.append(
            {
                "variant_id": variant_id,
                "weight": int(weight_raw),
                "locale": locale_override,
                "readability_profile": profile_override,
            }
        )

    if not has_control:
        raise ValueError("ab_experiment must include a control variant")
    if total_weight <= 0:
        raise ValueError("ab_experiment.variants must have total weight > 0")
    return {
        "experiment_id": experiment_id,
        "assignment_method": assignment_method,
        "assignment_salt": str(ab_experiment.get("assignment_salt", "")),
        "variants": normalized_variants,
    }


def _select_ab_variant(
    *,
    normalized_experiment: dict[str, Any],
    learner_id: str | None,
) -> dict[str, Any]:
    variants = list(normalized_experiment["variants"])
    control = next((variant for variant in variants if variant["variant_id"] == "control"), None)
    if control is None:
        raise ValueError("ab_experiment missing control variant")
    if not learner_id:
        return control

    total_weight = sum(int(variant["weight"]) for variant in variants)
    if total_weight <= 0:
        return control
    salt = str(normalized_experiment.get("assignment_salt", ""))
    seed = f"{normalized_experiment['experiment_id']}::{learner_id}::{salt}"
    bucket = int(hashlib.sha256(seed.encode("utf-8")).hexdigest(), 16) % total_weight
    cursor = 0
    for variant in variants:
        weight = int(variant["weight"])
        if weight <= 0:
            continue
        cursor += weight
        if bucket < cursor:
            return variant
    return control


async def _resolve_published_content_with_fallbacks(
    conn: asyncpg.Connection,
    *,
    curriculum_id: str,
    curriculum_version: int,
    node_id: str,
    mode: str,
    locale: str,
    readability_profile: str,
    same_language_locales: list[str] | None = None,
    allow_cross_language_fallback: bool = False,
) -> dict[str, Any] | None:
    attempts: list[dict[str, str]] = []

    async def _attempt(
        *,
        source: str,
        lookup_locale: str,
        lookup_profile: str,
        cross_language: bool = False,
    ) -> dict[str, Any] | None:
        attempts.append(
            {
                "source": source,
                "locale": lookup_locale,
                "readability_profile": lookup_profile,
            }
        )
        content = await _fetch_published_content_unit_for_key(
            conn,
            curriculum_id=curriculum_id,
            curriculum_version=curriculum_version,
            node_id=node_id,
            mode=mode,
            locale=lookup_locale,
            readability_profile=lookup_profile,
        )
        if content is None:
            return None
        resolution = {
            "source": source,
            "requested_locale": locale,
            "requested_readability_profile": readability_profile,
            "resolved_locale": str(content["locale"]),
            "resolved_readability_profile": str(content["readability_profile"]),
            "cross_language_fallback": cross_language,
            "attempts": attempts,
        }
        return {"status": "ok", "source": source, "content_unit": content, "resolution": resolution}

    exact = await _attempt(
        source="published",
        lookup_locale=locale,
        lookup_profile=readability_profile,
    )
    if exact is not None:
        return exact

    if readability_profile != DEFAULT_CONTENT_READABILITY_PROFILE:
        fallback_profile = await _attempt(
            source="fallback_profile",
            lookup_locale=locale,
            lookup_profile=DEFAULT_CONTENT_READABILITY_PROFILE,
        )
        if fallback_profile is not None:
            return fallback_profile

    for fallback_locale in same_language_locales or []:
        locale_match = await _attempt(
            source="fallback_locale",
            lookup_locale=fallback_locale,
            lookup_profile=readability_profile,
        )
        if locale_match is not None:
            return locale_match
        if readability_profile != DEFAULT_CONTENT_READABILITY_PROFILE:
            locale_profile_match = await _attempt(
                source="fallback_locale",
                lookup_locale=fallback_locale,
                lookup_profile=DEFAULT_CONTENT_READABILITY_PROFILE,
            )
            if locale_profile_match is not None:
                return locale_profile_match

    if allow_cross_language_fallback and locale != DEFAULT_CONTENT_LOCALE:
        cross_locale = await _attempt(
            source="fallback_locale",
            lookup_locale=DEFAULT_CONTENT_LOCALE,
            lookup_profile=readability_profile,
            cross_language=True,
        )
        if cross_locale is not None:
            return cross_locale
        if readability_profile != DEFAULT_CONTENT_READABILITY_PROFILE:
            cross_profile = await _attempt(
                source="fallback_locale",
                lookup_locale=DEFAULT_CONTENT_LOCALE,
                lookup_profile=DEFAULT_CONTENT_READABILITY_PROFILE,
                cross_language=True,
            )
            if cross_profile is not None:
                return cross_profile

    return None


async def _fetch_published_content_unit_for_key(
    conn: asyncpg.Connection,
    *,
    curriculum_id: str,
    curriculum_version: int,
    node_id: str,
    mode: str,
    locale: str,
    readability_profile: str,
) -> dict[str, Any] | None:
    row = await conn.fetchrow(
        f"""
        SELECT {CONTENT_UNIT_SELECT_COLUMNS}
        FROM learning_content_units
        WHERE curriculum_id = $1
          AND curriculum_version = $2
          AND node_id = $3
          AND mode = $4
          AND locale = $5
          AND readability_profile = $6
          AND status = 'published'
        ORDER BY content_version DESC
        LIMIT 1
        """,
        curriculum_id,
        curriculum_version,
        node_id,
        mode,
        locale,
        readability_profile,
    )
    return _normalize_content_unit_record(dict(row)) if row else None


async def resolve_content_unit(
    pool: asyncpg.Pool,
    *,
    curriculum_id: str,
    curriculum_version: int,
    node_id: str,
    mode: str,
    locale: str,
    readability_profile: str,
    learner_id: str | None = None,
    locale_fallback_map: dict[str, list[str]] | None = None,
    allow_cross_language_fallback: bool = False,
    ab_experiment: dict[str, Any] | None = None,
    allow_on_demand: bool = False,
    on_demand_generator: Callable[..., Awaitable[dict[str, Any] | None]] | None = None,
) -> dict[str, Any]:
    normalized_curriculum_id = _require_content_str(curriculum_id, field="curriculum_id")
    if not isinstance(curriculum_version, int) or curriculum_version < 1:
        raise ValueError("curriculum_version must be an integer >= 1")
    normalized_node_id = _require_content_str(node_id, field="node_id")
    normalized_mode = _require_content_str(mode, field="mode")
    if normalized_mode not in CONTENT_MODES:
        raise ValueError(f"mode '{normalized_mode}' is not supported")
    normalized_locale = _require_content_str(locale, field="locale")
    normalized_profile = _require_content_str(readability_profile, field="readability_profile")
    normalized_learner_id = _normalize_optional_text(learner_id)
    normalized_experiment = _normalize_ab_experiment(
        ab_experiment=ab_experiment,
        mode=normalized_mode,
    )
    same_language_fallback_locales = _resolve_same_language_fallback_locales(
        normalized_locale,
        locale_fallback_map,
    )

    async with pool.acquire() as conn:
        if normalized_experiment is not None:
            selected_variant = _select_ab_variant(
                normalized_experiment=normalized_experiment,
                learner_id=normalized_learner_id,
            )
            control_variant = next(
                variant for variant in normalized_experiment["variants"] if variant["variant_id"] == "control"
            )
            selected_locale = selected_variant.get("locale") or normalized_locale
            selected_profile = selected_variant.get("readability_profile") or normalized_profile
            selected_content = await _fetch_published_content_unit_for_key(
                conn,
                curriculum_id=normalized_curriculum_id,
                curriculum_version=curriculum_version,
                node_id=normalized_node_id,
                mode=normalized_mode,
                locale=selected_locale,
                readability_profile=selected_profile,
            )
            if selected_content is not None:
                return {
                    "status": "ok",
                    "source": "published",
                    "content_unit": selected_content,
                    "resolution": {
                        "source": "published",
                        "requested_locale": normalized_locale,
                        "requested_readability_profile": normalized_profile,
                        "resolved_locale": str(selected_content["locale"]),
                        "resolved_readability_profile": str(selected_content["readability_profile"]),
                        "cross_language_fallback": False,
                        "experiment_id": normalized_experiment["experiment_id"],
                        "variant_id": selected_variant["variant_id"],
                        "assignment_method": normalized_experiment["assignment_method"],
                        "variant_fallback": False,
                        "attempts": [
                            {
                                "source": "published",
                                "locale": selected_locale,
                                "readability_profile": selected_profile,
                            }
                        ],
                    },
                }

            control_locale = control_variant.get("locale") or normalized_locale
            control_profile = control_variant.get("readability_profile") or normalized_profile
            control_content = await _fetch_published_content_unit_for_key(
                conn,
                curriculum_id=normalized_curriculum_id,
                curriculum_version=curriculum_version,
                node_id=normalized_node_id,
                mode=normalized_mode,
                locale=control_locale,
                readability_profile=control_profile,
            )
            if control_content is not None:
                return {
                    "status": "ok",
                    "source": "published",
                    "content_unit": control_content,
                    "resolution": {
                        "source": "published",
                        "requested_locale": normalized_locale,
                        "requested_readability_profile": normalized_profile,
                        "resolved_locale": str(control_content["locale"]),
                        "resolved_readability_profile": str(control_content["readability_profile"]),
                        "cross_language_fallback": False,
                        "experiment_id": normalized_experiment["experiment_id"],
                        "variant_id": control_variant["variant_id"],
                        "assigned_variant_id": selected_variant["variant_id"],
                        "assignment_method": normalized_experiment["assignment_method"],
                        "variant_fallback": selected_variant["variant_id"] != control_variant["variant_id"],
                        "attempts": [
                            {
                                "source": "published",
                                "locale": selected_locale,
                                "readability_profile": selected_profile,
                            },
                            {
                                "source": "published",
                                "locale": control_locale,
                                "readability_profile": control_profile,
                            },
                        ],
                    },
                }

        published = await _resolve_published_content_with_fallbacks(
            conn,
            curriculum_id=normalized_curriculum_id,
            curriculum_version=curriculum_version,
            node_id=normalized_node_id,
            mode=normalized_mode,
            locale=normalized_locale,
            readability_profile=normalized_profile,
            same_language_locales=same_language_fallback_locales,
            allow_cross_language_fallback=False,
        )
        if published is not None:
            return published

    if allow_on_demand and on_demand_generator is not None:
        generated = await on_demand_generator(
            curriculum_id=normalized_curriculum_id,
            curriculum_version=curriculum_version,
            node_id=normalized_node_id,
            mode=normalized_mode,
            locale=normalized_locale,
            readability_profile=normalized_profile,
        )
        if isinstance(generated, dict):
            return {
                "status": "ok",
                "source": "generated_on_demand",
                "content_unit": generated,
                "resolution": {
                    "source": "generated_on_demand",
                    "requested_locale": normalized_locale,
                    "requested_readability_profile": normalized_profile,
                    "resolved_locale": normalized_locale,
                    "resolved_readability_profile": normalized_profile,
                    "cross_language_fallback": False,
                    "attempts": [],
                },
            }

    if allow_cross_language_fallback:
        async with pool.acquire() as conn:
            cross_language = await _resolve_published_content_with_fallbacks(
                conn,
                curriculum_id=normalized_curriculum_id,
                curriculum_version=curriculum_version,
                node_id=normalized_node_id,
                mode=normalized_mode,
                locale=normalized_locale,
                readability_profile=normalized_profile,
                same_language_locales=[],
                allow_cross_language_fallback=True,
            )
            if cross_language is not None:
                return cross_language

    return {
        "status": "content_unavailable",
        "source": "content_unavailable",
        "content_unit": None,
        "resolution": {
            "source": "content_unavailable",
            "requested_locale": normalized_locale,
            "requested_readability_profile": normalized_profile,
            "resolved_locale": None,
            "resolved_readability_profile": None,
            "cross_language_fallback": False,
            "attempts": [],
        },
    }


async def persist_generated_content_result(
    pool: asyncpg.Pool,
    *,
    request_payload: dict[str, Any],
    response_payload: dict[str, Any],
) -> dict[str, Any]:
    request = _validate_generate_content_request_payload(request_payload)
    response = _validate_generate_content_response_payload(
        response_payload,
        expected_request_id=str(request["request_id"]),
    )
    status = str(response["status"])
    content_unit: dict[str, Any] | None = None
    content_unit_id: UUID | None = None

    if status == "ok":
        draft = _require_content_dict(response.get("draft_content_unit"), field="draft_content_unit")
        draft_status = _require_content_str(draft.get("status"), field="draft_content_unit.status")
        if draft_status != "draft":
            raise ValueError("draft_content_unit.status must be 'draft' when status=ok")

        curriculum_id = _require_content_str(draft.get("curriculum_id"), field="draft_content_unit.curriculum_id")
        if curriculum_id != str(request["curriculum_id"]):
            raise ValueError("draft_content_unit.curriculum_id must match request curriculum_id")
        curriculum_version = draft.get("curriculum_version")
        if curriculum_version != request["curriculum_version"]:
            raise ValueError("draft_content_unit.curriculum_version must match request curriculum_version")
        node_id = _require_content_str(draft.get("node_id"), field="draft_content_unit.node_id")
        if node_id != str(request["node_id"]):
            raise ValueError("draft_content_unit.node_id must match request node_id")
        mode = _require_content_str(draft.get("mode"), field="draft_content_unit.mode")
        if mode != str(request["mode"]):
            raise ValueError("draft_content_unit.mode must match request mode")
        locale = _require_content_str(draft.get("locale"), field="draft_content_unit.locale")
        if locale != str(request["locale"]):
            raise ValueError("draft_content_unit.locale must match request locale")
        readability_profile = _require_content_str(
            draft.get("readability_profile"),
            field="draft_content_unit.readability_profile",
        )
        if readability_profile != str(request["readability_profile"]):
            raise ValueError("draft_content_unit.readability_profile must match request readability_profile")

        body = _require_content_dict(draft.get("body"), field="draft_content_unit.body")
        metadata = _require_content_dict(draft.get("metadata"), field="draft_content_unit.metadata")
        if "source_type" not in metadata:
            metadata["source_type"] = "generated"
        provenance = _require_content_dict(draft.get("provenance"), field="draft_content_unit.provenance")
        if "generation_policy_version" not in provenance:
            provenance["generation_policy_version"] = request["policy_versions"]["generation_policy_version"]
        if "safety_policy_version" not in provenance:
            provenance["safety_policy_version"] = request["policy_versions"]["safety_policy_version"]
        if "generated_at" not in provenance:
            provenance["generated_at"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        generated_by = _require_content_dict(
            provenance.get("generated_by"),
            field="draft_content_unit.provenance.generated_by",
        )
        _require_content_str(
            generated_by.get("provider"),
            field="draft_content_unit.provenance.generated_by.provider",
        )
        _require_content_str(
            generated_by.get("model"),
            field="draft_content_unit.provenance.generated_by.model",
        )
        temperature = generated_by.get("temperature")
        if not isinstance(temperature, (int, float)):
            raise ValueError("draft_content_unit.provenance.generated_by.temperature must be numeric")
        _require_content_str(
            provenance.get("prompt_template_version"),
            field="draft_content_unit.provenance.prompt_template_version",
        )
        integrity = _require_content_dict(draft.get("integrity"), field="draft_content_unit.integrity")

        validate_content_unit_payload(
            curriculum_id=curriculum_id,
            curriculum_version=int(curriculum_version),
            node_id=node_id,
            mode=mode,
            locale=locale,
            readability_profile=readability_profile,
            body=body,
            metadata=metadata,
            provenance=provenance,
            integrity=integrity,
        )

        async with pool.acquire() as conn:
            async with conn.transaction():
                content_unit = await _insert_content_unit_draft_on_conn(
                    conn,
                    curriculum_id=curriculum_id,
                    curriculum_version=int(curriculum_version),
                    node_id=node_id,
                    mode=mode,
                    body=body,
                    metadata=metadata,
                    provenance=provenance,
                    integrity=integrity,
                    locale=locale,
                    readability_profile=readability_profile,
                )
                content_unit_id = content_unit["content_unit_id"]
                run = await conn.fetchrow(
                    """
                    INSERT INTO learning_content_generation_runs (
                        request_id,
                        curriculum_id,
                        curriculum_version,
                        node_id,
                        mode,
                        locale,
                        readability_profile,
                        status,
                        diagnostics,
                        request_payload,
                        response_payload,
                        content_unit_id
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10::jsonb, $11::jsonb, $12)
                    RETURNING
                        generation_run_id,
                        request_id,
                        curriculum_id,
                        curriculum_version,
                        node_id,
                        mode,
                        locale,
                        readability_profile,
                        status,
                        diagnostics,
                        request_payload,
                        response_payload,
                        content_unit_id,
                        created_at
                    """,
                    str(request["request_id"]),
                    str(request["curriculum_id"]),
                    int(request["curriculum_version"]),
                    str(request["node_id"]),
                    str(request["mode"]),
                    str(request["locale"]),
                    str(request["readability_profile"]),
                    status,
                    json.dumps(response.get("diagnostics") or {}),
                    json.dumps(request),
                    json.dumps(response),
                    content_unit_id,
                )
        if run is None:
            raise RuntimeError("Could not persist content generation run")
        return {
            "generation_run": dict(run),
            "content_unit": content_unit,
        }

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO learning_content_generation_runs (
                request_id,
                curriculum_id,
                curriculum_version,
                node_id,
                mode,
                locale,
                readability_profile,
                status,
                diagnostics,
                request_payload,
                response_payload,
                content_unit_id
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10::jsonb, $11::jsonb, NULL)
            RETURNING
                generation_run_id,
                request_id,
                curriculum_id,
                curriculum_version,
                node_id,
                mode,
                locale,
                readability_profile,
                status,
                diagnostics,
                request_payload,
                response_payload,
                content_unit_id,
                created_at
            """,
            str(request["request_id"]),
            str(request["curriculum_id"]),
            int(request["curriculum_version"]),
            str(request["node_id"]),
            str(request["mode"]),
            str(request["locale"]),
            str(request["readability_profile"]),
            status,
            json.dumps(response.get("diagnostics") or {}),
            json.dumps(request),
            json.dumps(response),
        )
    if row is None:
        raise RuntimeError("Could not persist content generation run")
    return {
        "generation_run": dict(row),
        "content_unit": None,
    }


async def fetch_latest_profile_for_user(pool: asyncpg.Pool, *, user_id: UUID) -> LearnerProfile:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT age_band, preferences
            FROM learner_state
            WHERE user_id = $1
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            user_id,
        )
    if row is None:
        return LearnerProfile()
    preferences = _as_dict(row["preferences"])
    return _profile_from_values(row["age_band"], preferences)


async def fetch_subject_context_for_builder(
    pool: asyncpg.Pool,
    *,
    user_id: UUID,
    subject: str,
) -> str | None:
    normalized = (subject or "").strip()
    if not normalized:
        return None
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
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
                CASE WHEN s.created_by_user_id = $1 THEN 0 ELSE 1 END ASC,
                s.is_default DESC
            LIMIT 1
            """,
            user_id,
            normalized,
        )
    if row is None:
        return None
    return _compose_subject_context(
        row["definition"],
        row["scope_kind"],
        row["source_notes"],
        row["context_notes"],
    )


async def create_builder_session(
    pool: asyncpg.Pool,
    *,
    user_id: UUID,
    subject: str,
    profile_snapshot: dict[str, Any],
    subject_context: str | None,
) -> dict[str, Any]:
    normalized_subject = (subject or "").strip() or "General Reasoning"
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO content_builder_sessions (
                user_id, subject, current_stage_index, status, profile_snapshot, subject_context
            )
            VALUES ($1, $2, 0, 'ACTIVE', $3::jsonb, $4)
            RETURNING session_id, user_id, subject, current_stage_index, status, profile_snapshot, subject_context, created_at, updated_at
            """,
            user_id,
            normalized_subject,
            json.dumps(profile_snapshot),
            subject_context,
        )
    if row is None:
        raise RuntimeError("Could not create builder session")
    return dict(row)


async def list_builder_sessions(pool: asyncpg.Pool, *, user_id: UUID, limit: int = 20) -> list[dict[str, Any]]:
    normalized_limit = max(1, min(int(limit), 100))
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT session_id, user_id, subject, current_stage_index, status, created_at, updated_at
            FROM content_builder_sessions
            WHERE user_id = $1
            ORDER BY updated_at DESC, created_at DESC
            LIMIT $2
            """,
            user_id,
            normalized_limit,
        )
    return [dict(row) for row in rows]


async def append_builder_message(
    pool: asyncpg.Pool,
    *,
    session_id: UUID,
    role: str,
    stage_key: str,
    content: str,
) -> dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO content_builder_messages (session_id, role, stage_key, content)
            VALUES ($1, $2, $3, $4)
            RETURNING id, session_id, role, stage_key, content, created_at
            """,
            session_id,
            role,
            stage_key,
            content,
        )
        await conn.execute(
            """
            UPDATE content_builder_sessions
            SET updated_at = NOW()
            WHERE session_id = $1
            """,
            session_id,
        )
    if row is None:
        raise RuntimeError("Could not append builder message")
    return dict(row)


async def create_builder_artifact(
    pool: asyncpg.Pool,
    *,
    session_id: UUID,
    stage_key: str,
    summary: str,
    content: str,
    profile_snapshot: dict[str, Any],
) -> dict[str, Any]:
    async with pool.acquire() as conn:
        next_version = await conn.fetchval(
            """
            SELECT COALESCE(MAX(version), 0) + 1
            FROM content_builder_artifacts
            WHERE session_id = $1
              AND stage_key = $2
            """,
            session_id,
            stage_key,
        )
        version = int(next_version or 1)
        row = await conn.fetchrow(
            """
            INSERT INTO content_builder_artifacts (
                session_id, stage_key, version, summary, content, profile_snapshot
            )
            VALUES ($1, $2, $3, $4, $5, $6::jsonb)
            RETURNING artifact_id, session_id, stage_key, version, summary, content, profile_snapshot, created_at
            """,
            session_id,
            stage_key,
            version,
            summary,
            content,
            json.dumps(profile_snapshot),
        )
        await conn.execute(
            """
            UPDATE content_builder_sessions
            SET updated_at = NOW()
            WHERE session_id = $1
            """,
            session_id,
        )
    if row is None:
        raise RuntimeError("Could not create builder artifact")
    return dict(row)


async def update_builder_session_stage(
    pool: asyncpg.Pool,
    *,
    session_id: UUID,
    current_stage_index: int,
    status: str,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE content_builder_sessions
            SET current_stage_index = $2,
                status = $3,
                updated_at = NOW()
            WHERE session_id = $1
            """,
            session_id,
            int(current_stage_index),
            status,
        )


async def fetch_builder_session(
    pool: asyncpg.Pool,
    *,
    user_id: UUID,
    session_id: UUID,
) -> dict[str, Any] | None:
    async with pool.acquire() as conn:
        session = await conn.fetchrow(
            """
            SELECT
                session_id,
                user_id,
                subject,
                current_stage_index,
                status,
                profile_snapshot,
                subject_context,
                created_at,
                updated_at
            FROM content_builder_sessions
            WHERE session_id = $1
              AND user_id = $2
            """,
            session_id,
            user_id,
        )
        if session is None:
            return None

        messages = await conn.fetch(
            """
            SELECT id, role, stage_key, content, created_at
            FROM content_builder_messages
            WHERE session_id = $1
            ORDER BY created_at ASC, id ASC
            """,
            session_id,
        )
        artifacts = await conn.fetch(
            """
            SELECT artifact_id, stage_key, version, summary, content, profile_snapshot, created_at
            FROM content_builder_artifacts
            WHERE session_id = $1
            ORDER BY created_at ASC, version ASC
            """,
            session_id,
        )
    payload = dict(session)
    payload["messages"] = [dict(row) for row in messages]
    payload["artifacts"] = [dict(row) for row in artifacts]
    return payload


async def delete_builder_session(
    pool: asyncpg.Pool,
    *,
    user_id: UUID,
    session_id: UUID,
) -> bool:
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            DELETE FROM content_builder_sessions
            WHERE session_id = $1
              AND user_id = $2
            """,
            session_id,
            user_id,
        )
    try:
        deleted = int(str(result).split()[-1])
    except Exception:
        deleted = 0
    return deleted > 0


async def fetch_latest_artifacts_by_stage(
    pool: asyncpg.Pool,
    *,
    session_id: UUID,
) -> dict[str, dict[str, Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT DISTINCT ON (stage_key)
                artifact_id, stage_key, version, summary, content, profile_snapshot, created_at
            FROM content_builder_artifacts
            WHERE session_id = $1
            ORDER BY stage_key ASC, version DESC
            """,
            session_id,
        )
    return {str(row["stage_key"]): dict(row) for row in rows}


async def list_users(pool: asyncpg.Pool, *, limit: int = 200) -> list[dict[str, Any]]:
    normalized_limit = max(1, min(int(limit), 1000))
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, display_name, api_key, created_at
            FROM users
            ORDER BY created_at DESC
            LIMIT $1
            """,
            normalized_limit,
        )
    return [dict(row) for row in rows]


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


async def fetch_runtime_curriculum_spec(pool: asyncpg.Pool, *, domain_id: UUID) -> dict[str, Any]:
    async with pool.acquire() as conn:
        concept_rows = await conn.fetch(
            """
            SELECT id, name
            FROM concepts
            WHERE domain_id = $1
            ORDER BY created_at ASC, id ASC
            """,
            domain_id,
        )
        edge_rows = await conn.fetch(
            """
            SELECT e.parent_id, e.child_id
            FROM concept_edges AS e
            JOIN concepts AS p ON p.id = e.parent_id
            JOIN concepts AS c ON c.id = e.child_id
            WHERE p.domain_id = $1
              AND c.domain_id = $1
            ORDER BY e.parent_id ASC, e.child_id ASC
            """,
            domain_id,
        )

    nodes = [
        {
            "id": str(row["id"]),
            "kind": "knowledge",
            "label": row["name"],
        }
        for row in concept_rows
    ]
    edges = [
        {
            "id": f"requires:{row['parent_id']}:{row['child_id']}",
            "relation": "requires",
            "source": str(row["parent_id"]),
            "target": str(row["child_id"]),
        }
        for row in edge_rows
    ]
    return {
        "spec_version": "0.1.1",
        "curriculum_id": str(domain_id),
        "curriculum_version": 1,
        "name": f"domain-{domain_id}",
        "nodes": nodes,
        "edges": edges,
    }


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
            """,
            window_start,
        )
        telemetry_totals = await conn.fetchrow(
            """
            SELECT
                COUNT(*)::int AS telemetry_turns,
                COUNT(*) FILTER (WHERE status = 'response')::int AS response_turns,
                COUNT(*) FILTER (WHERE status = 'error')::int AS error_turns,
                COALESCE(AVG(turn_latency_ms), 0)::float AS avg_turn_latency_ms,
                COALESCE(
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY turn_latency_ms)
                    FILTER (WHERE turn_latency_ms IS NOT NULL),
                    0
                )::float AS p95_turn_latency_ms,
                COALESCE(AVG((navigator_fallback_used)::int), 0)::float AS navigator_fallback_rate,
                COUNT(*) FILTER (WHERE legality_reject = TRUE)::int AS legality_reject_count,
                COALESCE(AVG((legality_reject)::int), 0)::float AS legality_reject_rate,
                COUNT(*) FILTER (WHERE safety_rewrite_attempts > 0)::int AS safety_rewrite_turns,
                COALESCE(AVG((safety_rewrite_attempts > 0)::int), 0)::float AS safety_rewrite_rate,
                COUNT(*) FILTER (WHERE replay_validation_failure = TRUE)::int AS replay_validation_failures,
                COALESCE(AVG((replay_validation_failure)::int), 0)::float AS replay_validation_failure_rate
            FROM runtime_turn_telemetry
            WHERE created_at >= $1
            """,
            window_start,
        )
        telemetry_rows = await conn.fetch(
            """
            SELECT
                COALESCE(mode, 'unknown') AS mode,
                COUNT(*)::int AS telemetry_turns,
                COUNT(*) FILTER (WHERE status = 'response')::int AS response_turns,
                COUNT(*) FILTER (WHERE status = 'error')::int AS error_turns,
                COALESCE(AVG(turn_latency_ms), 0)::float AS avg_turn_latency_ms,
                COALESCE(
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY turn_latency_ms)
                    FILTER (WHERE turn_latency_ms IS NOT NULL),
                    0
                )::float AS p95_turn_latency_ms,
                COALESCE(AVG((navigator_fallback_used)::int), 0)::float AS navigator_fallback_rate,
                COUNT(*) FILTER (WHERE legality_reject = TRUE)::int AS legality_reject_count,
                COUNT(*) FILTER (WHERE safety_rewrite_attempts > 0)::int AS safety_rewrite_turns,
                COUNT(*) FILTER (WHERE replay_validation_failure = TRUE)::int AS replay_validation_failures
            FROM runtime_turn_telemetry
            WHERE created_at >= $1
            GROUP BY COALESCE(mode, 'unknown')
            """,
            window_start,
        )
        avg_agent_rows = await conn.fetch(
            """
            SELECT
                metric.key AS agent,
                AVG((metric.value)::float)::float AS avg_latency_ms
            FROM runtime_turn_telemetry AS t
            JOIN LATERAL jsonb_each_text(COALESCE(t.agent_latencies, '{}'::jsonb)) AS metric(key, value) ON TRUE
            WHERE t.created_at >= $1
            GROUP BY metric.key
            """,
            window_start,
        )
        p95_agent_rows = await conn.fetch(
            """
            SELECT
                metric.key AS agent,
                percentile_cont(0.95) WITHIN GROUP (ORDER BY (metric.value)::float)::float AS p95_latency_ms
            FROM runtime_turn_telemetry AS t
            JOIN LATERAL jsonb_each_text(COALESCE(t.agent_latencies, '{}'::jsonb)) AS metric(key, value) ON TRUE
            WHERE t.created_at >= $1
            GROUP BY metric.key
            """,
            window_start,
        )

    by_mode_map: dict[str, dict[str, Any]] = {}
    for row in rows:
        mode = str(row["mode"] or "unknown")
        turns = int(row["turns"] or 0)
        success_count = int(row["success_count"] or 0)
        success_rate = (success_count / turns) if turns > 0 else 0.0
        by_mode_map[mode] = {
            "mode": mode,
            "turns": turns,
            "success_count": success_count,
            "partial_count": int(row["partial_count"] or 0),
            "fail_count": int(row["fail_count"] or 0),
            "success_rate": round(success_rate, 4),
            "avg_learner_chars": float(row["avg_learner_chars"] or 0.0),
            "avg_tutor_chars": float(row["avg_tutor_chars"] or 0.0),
            "avg_retry_count": float(row["avg_retry_count"] or 0.0),
            "telemetry_turns": 0,
            "response_turns": 0,
            "error_turns": 0,
            "avg_turn_latency_ms": 0.0,
            "p95_turn_latency_ms": 0.0,
            "navigator_fallback_rate": 0.0,
            "legality_reject_count": 0,
            "safety_rewrite_turns": 0,
            "replay_validation_failures": 0,
        }

    for row in telemetry_rows:
        mode = str(row["mode"] or "unknown")
        bucket = by_mode_map.setdefault(
            mode,
            {
                "mode": mode,
                "turns": 0,
                "success_count": 0,
                "partial_count": 0,
                "fail_count": 0,
                "success_rate": 0.0,
                "avg_learner_chars": 0.0,
                "avg_tutor_chars": 0.0,
                "avg_retry_count": 0.0,
                "telemetry_turns": 0,
                "response_turns": 0,
                "error_turns": 0,
                "avg_turn_latency_ms": 0.0,
                "p95_turn_latency_ms": 0.0,
                "navigator_fallback_rate": 0.0,
                "legality_reject_count": 0,
                "safety_rewrite_turns": 0,
                "replay_validation_failures": 0,
            },
        )
        bucket["telemetry_turns"] = int(row["telemetry_turns"] or 0)
        bucket["response_turns"] = int(row["response_turns"] or 0)
        bucket["error_turns"] = int(row["error_turns"] or 0)
        bucket["avg_turn_latency_ms"] = float(row["avg_turn_latency_ms"] or 0.0)
        bucket["p95_turn_latency_ms"] = float(row["p95_turn_latency_ms"] or 0.0)
        bucket["navigator_fallback_rate"] = float(row["navigator_fallback_rate"] or 0.0)
        bucket["legality_reject_count"] = int(row["legality_reject_count"] or 0)
        bucket["safety_rewrite_turns"] = int(row["safety_rewrite_turns"] or 0)
        bucket["replay_validation_failures"] = int(row["replay_validation_failures"] or 0)

    by_mode = sorted(
        by_mode_map.values(),
        key=lambda item: (-int(item.get("turns", 0)), -int(item.get("telemetry_turns", 0)), str(item.get("mode", ""))),
    )
    agent_latency_ms_avg = {
        str(row["agent"]): float(row["avg_latency_ms"] or 0.0)
        for row in avg_agent_rows
        if row["agent"] is not None
    }
    agent_latency_ms_p95 = {
        str(row["agent"]): float(row["p95_latency_ms"] or 0.0)
        for row in p95_agent_rows
        if row["agent"] is not None
    }

    return {
        "since_hours": normalized_hours,
        "turns": int((totals["turns"] if totals else 0) or 0),
        "fatigue_turns": int((totals["fatigue_turns"] if totals else 0) or 0),
        "avg_learner_chars": float((totals["avg_learner_chars"] if totals else 0.0) or 0.0),
        "avg_tutor_chars": float((totals["avg_tutor_chars"] if totals else 0.0) or 0.0),
        "telemetry_turns": int((telemetry_totals["telemetry_turns"] if telemetry_totals else 0) or 0),
        "response_turns": int((telemetry_totals["response_turns"] if telemetry_totals else 0) or 0),
        "error_turns": int((telemetry_totals["error_turns"] if telemetry_totals else 0) or 0),
        "avg_turn_latency_ms": float((telemetry_totals["avg_turn_latency_ms"] if telemetry_totals else 0.0) or 0.0),
        "p95_turn_latency_ms": float((telemetry_totals["p95_turn_latency_ms"] if telemetry_totals else 0.0) or 0.0),
        "navigator_fallback_rate": float(
            (telemetry_totals["navigator_fallback_rate"] if telemetry_totals else 0.0) or 0.0
        ),
        "legality_reject_count": int((telemetry_totals["legality_reject_count"] if telemetry_totals else 0) or 0),
        "legality_reject_rate": float((telemetry_totals["legality_reject_rate"] if telemetry_totals else 0.0) or 0.0),
        "safety_rewrite_turns": int((telemetry_totals["safety_rewrite_turns"] if telemetry_totals else 0) or 0),
        "safety_rewrite_rate": float((telemetry_totals["safety_rewrite_rate"] if telemetry_totals else 0.0) or 0.0),
        "replay_validation_failures": int(
            (telemetry_totals["replay_validation_failures"] if telemetry_totals else 0) or 0
        ),
        "replay_validation_failure_rate": float(
            (telemetry_totals["replay_validation_failure_rate"] if telemetry_totals else 0.0) or 0.0
        ),
        "agent_latency_ms_avg": agent_latency_ms_avg,
        "agent_latency_ms_p95": agent_latency_ms_p95,
        "by_mode": by_mode,
    }


async def record_runtime_turn_telemetry(
    pool: asyncpg.Pool,
    *,
    turn_id: str,
    session_id: UUID | None,
    learner_id: UUID | None,
    curriculum_id: UUID | None,
    mode: str | None,
    status: str,
    error_code: str | None = None,
    turn_latency_ms: int | None = None,
    agent_latencies: dict[str, int | float] | None = None,
    navigator_fallback_used: bool = False,
    legality_reject: bool = False,
    safety_rewrite_attempts: int = 0,
    safety_rewrite_final_pass: bool | None = None,
    replay_validation_failure: bool = False,
    degradation_level: int = 0,
) -> None:
    normalized_turn_id = str(turn_id).strip()
    if not normalized_turn_id:
        raise ValueError("turn_id is required")
    normalized_status = str(status).strip()
    if normalized_status not in {"response", "error"}:
        raise ValueError("status must be response|error")

    sanitized_agent_latencies: dict[str, int] = {}
    if isinstance(agent_latencies, dict):
        for key, raw in agent_latencies.items():
            agent = str(key).strip().lower()
            if not agent:
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value) or value < 0:
                continue
            sanitized_agent_latencies[agent] = int(round(value))

    normalized_turn_latency: int | None = None
    if turn_latency_ms is not None:
        normalized_turn_latency = max(0, int(turn_latency_ms))

    normalized_safety_attempts = max(0, int(safety_rewrite_attempts))
    normalized_degradation_level = max(0, min(3, int(degradation_level)))
    normalized_mode = str(mode).strip() if isinstance(mode, str) and mode.strip() else None
    normalized_error_code = (
        str(error_code).strip() if isinstance(error_code, str) and str(error_code).strip() else None
    )

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO runtime_turn_telemetry (
                turn_id,
                session_id,
                learner_id,
                curriculum_id,
                mode,
                status,
                error_code,
                turn_latency_ms,
                agent_latencies,
                navigator_fallback_used,
                legality_reject,
                safety_rewrite_attempts,
                safety_rewrite_final_pass,
                replay_validation_failure,
                degradation_level
            )
            VALUES (
                $1,
                $2,
                $3,
                $4,
                $5,
                $6,
                $7,
                $8,
                $9::jsonb,
                $10,
                $11,
                $12,
                $13,
                $14,
                $15
            )
            ON CONFLICT (turn_id) DO NOTHING
            """,
            normalized_turn_id,
            session_id,
            learner_id,
            curriculum_id,
            normalized_mode,
            normalized_status,
            normalized_error_code,
            normalized_turn_latency,
            json.dumps(sanitized_agent_latencies, separators=(",", ":")),
            bool(navigator_fallback_used),
            bool(legality_reject),
            normalized_safety_attempts,
            safety_rewrite_final_pass,
            bool(replay_validation_failure),
            normalized_degradation_level,
        )


async def fetch_curriculum_spec(
    pool: asyncpg.Pool,
    *,
    curriculum_id: str,
    curriculum_version: int,
) -> dict[str, Any] | None:
    normalized_curriculum_id = str(curriculum_id).strip()
    normalized_version = int(curriculum_version)
    if not normalized_curriculum_id:
        raise ValueError("curriculum_id is required")
    if normalized_version < 1:
        raise ValueError("curriculum_version must be >= 1")

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT curriculum_id, curriculum_version, spec_version, source_format, payload, imported_at
            FROM curriculum_specs
            WHERE curriculum_id = $1
              AND curriculum_version = $2
            """,
            normalized_curriculum_id,
            normalized_version,
        )
    if row is None:
        return None
    return {
        "curriculum_id": str(row["curriculum_id"]),
        "curriculum_version": int(row["curriculum_version"]),
        "spec_version": str(row["spec_version"]),
        "source_format": str(row["source_format"]),
        "payload": _as_dict(row["payload"]),
        "imported_at": row["imported_at"],
    }


async def persist_curriculum_spec(
    pool: asyncpg.Pool,
    *,
    payload: dict[str, Any],
    source_format: str,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")

    curriculum_id = str(payload.get("curriculum_id") or "").strip()
    curriculum_version_raw = payload.get("curriculum_version")
    spec_version = str(payload.get("spec_version") or "").strip()
    normalized_format = str(source_format).strip().lower()

    if not curriculum_id:
        raise ValueError("curriculum_id is required")
    if not isinstance(curriculum_version_raw, int) or curriculum_version_raw < 1:
        raise ValueError("curriculum_version must be an integer >= 1")
    if not spec_version:
        raise ValueError("spec_version is required")
    if normalized_format not in CURRICULUM_SPEC_FORMATS:
        raise ValueError("source_format must be one of {'json','yaml'}")

    curriculum_version = int(curriculum_version_raw)

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO curriculum_specs (
                curriculum_id,
                curriculum_version,
                spec_version,
                source_format,
                payload
            )
            VALUES ($1, $2, $3, $4, $5::jsonb)
            ON CONFLICT (curriculum_id, curriculum_version) DO NOTHING
            RETURNING curriculum_id, curriculum_version, spec_version, source_format, payload, imported_at
            """,
            curriculum_id,
            curriculum_version,
            spec_version,
            normalized_format,
            json.dumps(payload, separators=(",", ":")),
        )

        if row is None:
            existing = await conn.fetchrow(
                """
                SELECT curriculum_id, curriculum_version, spec_version, source_format, payload, imported_at
                FROM curriculum_specs
                WHERE curriculum_id = $1
                  AND curriculum_version = $2
                """,
                curriculum_id,
                curriculum_version,
            )
            if existing is None:
                raise RuntimeError("Could not persist curriculum spec")
            existing_payload = _as_dict(existing["payload"])
            if existing_payload != payload:
                raise ValueError("curriculum spec version already exists with different payload")
            return {
                "curriculum_id": str(existing["curriculum_id"]),
                "curriculum_version": int(existing["curriculum_version"]),
                "spec_version": str(existing["spec_version"]),
                "source_format": str(existing["source_format"]),
                "payload": existing_payload,
                "imported_at": existing["imported_at"],
                "already_present": True,
            }

    return {
        "curriculum_id": str(row["curriculum_id"]),
        "curriculum_version": int(row["curriculum_version"]),
        "spec_version": str(row["spec_version"]),
        "source_format": str(row["source_format"]),
        "payload": _as_dict(row["payload"]),
        "imported_at": row["imported_at"],
        "already_present": False,
    }


async def persist_migration_artifact(
    pool: asyncpg.Pool,
    *,
    artifact_type: str,
    payload: dict[str, Any],
    batch_key: str | None = None,
) -> dict[str, Any]:
    normalized_type = str(artifact_type).strip()
    if not normalized_type:
        raise ValueError("artifact_type is required")
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    normalized_batch_key = str(batch_key).strip() if isinstance(batch_key, str) and batch_key.strip() else None

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO migration_artifacts (
                artifact_type,
                batch_key,
                payload
            )
            VALUES ($1, $2, $3::jsonb)
            RETURNING artifact_id, artifact_type, batch_key, payload, created_at
            """,
            normalized_type,
            normalized_batch_key,
            json.dumps(payload, separators=(",", ":")),
        )
    if row is None:
        raise RuntimeError("Could not persist migration artifact")
    return {
        "artifact_id": str(row["artifact_id"]),
        "artifact_type": str(row["artifact_type"]),
        "batch_key": row["batch_key"],
        "payload": _as_dict(row["payload"]),
        "created_at": row["created_at"],
    }


async def list_migration_artifacts(
    pool: asyncpg.Pool,
    *,
    artifact_type: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    normalized_limit = max(1, min(int(limit), 200))
    normalized_type = str(artifact_type).strip() if isinstance(artifact_type, str) and artifact_type.strip() else None
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT artifact_id, artifact_type, batch_key, payload, created_at
            FROM migration_artifacts
            WHERE ($1::text IS NULL OR artifact_type = $1)
            ORDER BY created_at DESC
            LIMIT $2
            """,
            normalized_type,
            normalized_limit,
        )
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append(
            {
                "artifact_id": str(row["artifact_id"]),
                "artifact_type": str(row["artifact_type"]),
                "batch_key": row["batch_key"],
                "payload": _as_dict(row["payload"]),
                "created_at": row["created_at"],
            }
        )
    return out


async def fetch_governance_latitude_metrics(
    pool: asyncpg.Pool,
    *,
    since_days: int = 30,
    min_daily_decisions: int = GOVERNANCE_MIN_DAILY_DECISIONS,
) -> dict[str, Any]:
    normalized_days = max(1, int(since_days))
    normalized_min_daily = max(1, int(min_daily_decisions))
    now = datetime.now(UTC)
    since_start = now - timedelta(days=normalized_days)

    async with pool.acquire() as conn:
        trace_rows = await conn.fetch(
            """
            SELECT created_at, payload
            FROM learner_traces
            WHERE created_at >= $1
            ORDER BY created_at ASC
            """,
            since_start,
        )
        patch_rows = await conn.fetch(
            """
            SELECT payload, created_at
            FROM migration_artifacts
            WHERE artifact_type = 'temporary_policy_patch'
            ORDER BY created_at DESC
            """,
        )

    def _extract_trace_signals(trace_payload: dict[str, Any]) -> dict[str, int]:
        eligible = 0
        bridge_eligible = 0
        agent_override = 0
        bridge_agent = 0
        fallback = 0

        resolution = trace_payload.get("resolution")
        if not isinstance(resolution, dict):
            return {
                "eligible_decisions": 0,
                "bridge_eligible_decisions": 0,
                "agent_override_events": 0,
                "bridge_agent_selection_events": 0,
                "deterministic_fallback_events": 0,
            }
        extensions = resolution.get("extensions")
        if not isinstance(extensions, dict):
            return {
                "eligible_decisions": 0,
                "bridge_eligible_decisions": 0,
                "agent_override_events": 0,
                "bridge_agent_selection_events": 0,
                "deterministic_fallback_events": 0,
            }
        navigator = extensions.get("navigator")
        if isinstance(navigator, dict):
            ranked = navigator.get("deterministic_ranked_candidates")
            selected_node = navigator.get("selected_node")
            selection_source = navigator.get("selection_source")
            if isinstance(ranked, list) and ranked and isinstance(selected_node, str):
                top = ranked[0].get("node_id") if isinstance(ranked[0], dict) else None
                if isinstance(top, str):
                    eligible += 1
                    if selection_source == "deterministic_fallback":
                        fallback += 1
                    if selection_source == "agent" and selected_node != top:
                        agent_override += 1

        bridge = extensions.get("bridge")
        if isinstance(bridge, dict):
            steps = bridge.get("step_decisions")
            if isinstance(steps, list):
                for step in steps:
                    if not isinstance(step, dict):
                        continue
                    ranked = step.get("deterministic_ranked_candidates")
                    selected = step.get("selected_node")
                    source = step.get("selection_source")
                    if not (isinstance(ranked, list) and ranked and isinstance(selected, str)):
                        continue
                    top = ranked[0].get("node_id") if isinstance(ranked[0], dict) else None
                    if not isinstance(top, str):
                        continue
                    eligible += 1
                    bridge_eligible += 1
                    if source == "agent":
                        bridge_agent += 1
                        if selected != top:
                            agent_override += 1
                    elif source == "deterministic_fallback":
                        fallback += 1

        return {
            "eligible_decisions": eligible,
            "bridge_eligible_decisions": bridge_eligible,
            "agent_override_events": agent_override,
            "bridge_agent_selection_events": bridge_agent,
            "deterministic_fallback_events": fallback,
        }

    totals = {
        "eligible_decisions": 0,
        "bridge_eligible_decisions": 0,
        "agent_override_events": 0,
        "bridge_agent_selection_events": 0,
        "deterministic_fallback_events": 0,
    }
    by_day: dict[str, dict[str, int]] = {}
    for row in trace_rows:
        payload = _as_dict(row["payload"])
        signals = _extract_trace_signals(payload)
        day_key = row["created_at"].astimezone(UTC).date().isoformat()
        day_bucket = by_day.setdefault(
            day_key,
            {
                "eligible_decisions": 0,
                "bridge_eligible_decisions": 0,
                "agent_override_events": 0,
                "bridge_agent_selection_events": 0,
                "deterministic_fallback_events": 0,
            },
        )
        for key, value in signals.items():
            totals[key] += int(value)
            day_bucket[key] += int(value)

    def _rate(numerator: int, denominator: int) -> float:
        if denominator <= 0:
            return 0.0
        return float(numerator / denominator)

    daily_rows: list[dict[str, Any]] = []
    for day in sorted(by_day.keys()):
        row = by_day[day]
        daily_rows.append(
            {
                "day": day,
                "eligible_decisions": int(row["eligible_decisions"]),
                "fallback_events": int(row["deterministic_fallback_events"]),
                "fallback_rate": _rate(row["deterministic_fallback_events"], row["eligible_decisions"]),
                "agent_override_rate": _rate(row["agent_override_events"], row["eligible_decisions"]),
                "bridge_agent_selection_rate": _rate(
                    row["bridge_agent_selection_events"], row["bridge_eligible_decisions"]
                ),
            }
        )

    fallback_dominance_streak = 0
    if daily_rows:
        daily_by_day = {row["day"]: row for row in daily_rows}
        cursor = now.date()
        while True:
            key = cursor.isoformat()
            row = daily_by_day.get(key)
            if not row:
                break
            if row["eligible_decisions"] < normalized_min_daily:
                break
            if row["fallback_rate"] <= 0.95:
                break
            fallback_dominance_streak += 1
            cursor = cursor - timedelta(days=1)

    # 7-consecutive-eligible-day checks
    eligible_days = [row for row in daily_rows if row["eligible_decisions"] >= normalized_min_daily]
    override_low_7d_alert = False
    bridge_low_7d_alert = False
    if len(eligible_days) >= 7:
        last7 = eligible_days[-7:]
        # Require calendar-day consecutiveness for alert semantics.
        consecutive = True
        for idx in range(1, len(last7)):
            prev = datetime.fromisoformat(last7[idx - 1]["day"]).date()
            cur = datetime.fromisoformat(last7[idx]["day"]).date()
            if (cur - prev).days != 1:
                consecutive = False
                break
        if consecutive:
            override_low_7d_alert = all(row["agent_override_rate"] < 0.05 for row in last7)
            bridge_low_7d_alert = all(row["bridge_agent_selection_rate"] < 0.10 for row in last7)

    def _parse_iso_dt(value: Any) -> datetime | None:
        if not isinstance(value, str):
            return None
        raw = value.strip()
        if not raw:
            return None
        try:
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            parsed = datetime.fromisoformat(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
        except Exception:
            return None

    tracked_patches = 0
    expiring_within_7d = 0
    expired = 0
    soonest_expiry: datetime | None = None
    for row in patch_rows:
        payload = _as_dict(row["payload"])
        expiry = (
            _parse_iso_dt(payload.get("expiry_date"))
            or _parse_iso_dt(payload.get("expires_at"))
            or _parse_iso_dt(payload.get("expiry_at"))
        )
        if expiry is None:
            continue
        tracked_patches += 1
        if soonest_expiry is None or expiry < soonest_expiry:
            soonest_expiry = expiry
        if expiry < now:
            expired += 1
        elif expiry <= (now + timedelta(days=7)):
            expiring_within_7d += 1

    eligible_decisions = int(totals["eligible_decisions"])
    bridge_eligible_decisions = int(totals["bridge_eligible_decisions"])
    agent_override_events = int(totals["agent_override_events"])
    bridge_agent_selection_events = int(totals["bridge_agent_selection_events"])
    deterministic_fallback_events = int(totals["deterministic_fallback_events"])

    return {
        "since_days": normalized_days,
        "generated_at": now,
        "eligible_decisions": eligible_decisions,
        "bridge_eligible_decisions": bridge_eligible_decisions,
        "agent_override_events": agent_override_events,
        "bridge_agent_selection_events": bridge_agent_selection_events,
        "deterministic_fallback_events": deterministic_fallback_events,
        "agent_override_rate": _rate(agent_override_events, eligible_decisions),
        "bridge_agent_selection_rate": _rate(bridge_agent_selection_events, bridge_eligible_decisions),
        "fallback_selection_rate": _rate(deterministic_fallback_events, eligible_decisions),
        "fallback_dominance_streak": fallback_dominance_streak,
        "agent_override_rate_low_7d_alert": bool(override_low_7d_alert),
        "bridge_agent_selection_rate_low_7d_alert": bool(bridge_low_7d_alert),
        "fallback_dominance_streak_alert": fallback_dominance_streak >= 7,
        "min_daily_decisions": normalized_min_daily,
        "daily": daily_rows,
        "patch_expiry": {
            "tracked_patches": tracked_patches,
            "expiring_within_7d": expiring_within_7d,
            "expired": expired,
            "soonest_expiry": soonest_expiry,
        },
    }


async def fetch_timeline_pipeline_snapshot(
    pool: asyncpg.Pool,
    *,
    learner_id: str,
    curriculum_id: str,
    limit: int = 20,
) -> dict[str, Any]:
    normalized_learner_id = str(learner_id).strip()
    normalized_curriculum_id = str(curriculum_id).strip()
    normalized_limit = max(1, min(int(limit), 200))
    if not normalized_learner_id:
        raise ValueError("learner_id is required")
    if not normalized_curriculum_id:
        raise ValueError("curriculum_id is required")

    async with pool.acquire() as conn:
        timeline = await conn.fetchrow(
            """
            SELECT id, current_curriculum_version
            FROM learner_timelines
            WHERE learner_id = $1
              AND curriculum_id = $2
            """,
            normalized_learner_id,
            normalized_curriculum_id,
        )
        if timeline is None:
            return {
                "learner_id": normalized_learner_id,
                "curriculum_id": normalized_curriculum_id,
                "timeline_exists": False,
                "current_curriculum_version": None,
                "events": [],
                "traces": [],
                "latest_response": None,
            }

        timeline_id = timeline["id"]
        event_rows = await conn.fetch(
            """
            SELECT sequence_no, event_id, created_at, payload
            FROM learner_events
            WHERE timeline_id = $1
            ORDER BY sequence_no DESC
            LIMIT $2
            """,
            timeline_id,
            normalized_limit,
        )
        trace_rows = await conn.fetch(
            """
            SELECT trace_id, created_at, payload
            FROM learner_traces
            WHERE timeline_id = $1
            ORDER BY created_at DESC, id DESC
            LIMIT $2
            """,
            timeline_id,
            normalized_limit,
        )
        latest_response_row = await conn.fetchrow(
            """
            SELECT turn_id, created_at, payload
            FROM learner_turn_responses
            WHERE timeline_id = $1
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            timeline_id,
        )

    events = [
        {
            "sequence_no": int(row["sequence_no"]),
            "event_id": str(row["event_id"]),
            "created_at": row["created_at"],
            "payload": _as_dict(row["payload"]),
        }
        for row in event_rows
    ]
    traces = [
        {
            "trace_id": str(row["trace_id"]),
            "created_at": row["created_at"],
            "payload": _as_dict(row["payload"]),
        }
        for row in trace_rows
    ]
    latest_response = None
    if latest_response_row is not None:
        latest_response = {
            "turn_id": str(latest_response_row["turn_id"]),
            "created_at": latest_response_row["created_at"],
            "payload": _as_dict(latest_response_row["payload"]),
        }

    return {
        "learner_id": normalized_learner_id,
        "curriculum_id": normalized_curriculum_id,
        "timeline_exists": True,
        "current_curriculum_version": int(timeline["current_curriculum_version"]),
        "events": events,
        "traces": traces,
        "latest_response": latest_response,
    }


def _ratio(numerator: float, denominator: float, *, scale: float = 100.0) -> float:
    if denominator <= 0:
        return 0.0
    return float(numerator / denominator * scale)


async def fetch_runtime_slo_dashboard(
    pool: asyncpg.Pool,
    *,
    since_hours: int = 24 * 28,
) -> dict[str, Any]:
    normalized_hours = max(1, int(since_hours))
    now = datetime.now(UTC)
    lookback_start = now - timedelta(hours=normalized_hours)
    monthly_start = now - timedelta(days=30)

    async with pool.acquire() as conn:
        lookback = await conn.fetchrow(
            """
            SELECT
                COUNT(*)::int AS accepted_turns,
                COUNT(*) FILTER (WHERE status = 'response')::int AS response_turns,
                COUNT(*) FILTER (WHERE status = 'error')::int AS error_turns,
                COUNT(*) FILTER (
                    WHERE status = 'error'
                      AND error_code IN ('internal_error', 'agent_timeout')
                )::int AS availability_failures,
                COALESCE(
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY turn_latency_ms)
                    FILTER (WHERE turn_latency_ms IS NOT NULL),
                    0
                )::float AS turn_latency_p50_ms,
                COALESCE(
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY turn_latency_ms)
                    FILTER (WHERE turn_latency_ms IS NOT NULL),
                    0
                )::float AS turn_latency_p95_ms,
                COALESCE(
                    percentile_cont(0.99) WITHIN GROUP (ORDER BY turn_latency_ms)
                    FILTER (WHERE turn_latency_ms IS NOT NULL),
                    0
                )::float AS turn_latency_p99_ms,
                COALESCE(AVG((navigator_fallback_used)::int), 0)::float AS navigator_fallback_rate,
                COALESCE(AVG((legality_reject)::int), 0)::float AS legality_reject_rate,
                COALESCE(AVG((safety_rewrite_attempts > 0)::int), 0)::float AS safety_rewrite_rate,
                COUNT(*) FILTER (WHERE replay_validation_failure = TRUE)::int AS replay_validation_failures
            FROM runtime_turn_telemetry
            WHERE created_at >= $1
            """,
            lookback_start,
        )
        monthly = await conn.fetchrow(
            """
            SELECT
                COUNT(*)::int AS accepted_turns,
                COUNT(*) FILTER (WHERE status = 'error')::int AS success_failures,
                COUNT(*) FILTER (
                    WHERE status = 'error'
                      AND error_code IN ('internal_error', 'agent_timeout')
                )::int AS availability_failures
            FROM runtime_turn_telemetry
            WHERE created_at >= $1
            """,
            monthly_start,
        )
        p95_agent_rows = await conn.fetch(
            """
            SELECT
                metric.key AS agent,
                percentile_cont(0.95) WITHIN GROUP (ORDER BY (metric.value)::float)::float AS p95_latency_ms
            FROM runtime_turn_telemetry AS t
            JOIN LATERAL jsonb_each_text(COALESCE(t.agent_latencies, '{}'::jsonb)) AS metric(key, value) ON TRUE
            WHERE t.created_at >= $1
            GROUP BY metric.key
            """,
            lookback_start,
        )
        p99_agent_rows = await conn.fetch(
            """
            SELECT
                metric.key AS agent,
                percentile_cont(0.99) WITHIN GROUP (ORDER BY (metric.value)::float)::float AS p99_latency_ms
            FROM runtime_turn_telemetry AS t
            JOIN LATERAL jsonb_each_text(COALESCE(t.agent_latencies, '{}'::jsonb)) AS metric(key, value) ON TRUE
            WHERE t.created_at >= $1
            GROUP BY metric.key
            """,
            lookback_start,
        )

        burn_window_counts: list[dict[str, Any]] = []
        for hours, threshold_pct in BURN_WINDOWS:
            window_start = now - timedelta(hours=hours)
            row = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE status = 'error')::int AS success_failures,
                    COUNT(*) FILTER (
                        WHERE status = 'error'
                          AND error_code IN ('internal_error', 'agent_timeout')
                    )::int AS availability_failures
                FROM runtime_turn_telemetry
                WHERE created_at >= $1
                """,
                window_start,
            )
            burn_window_counts.append(
                {
                    "window_hours": hours,
                    "threshold_consumption_pct": threshold_pct,
                    "success_failures": int((row["success_failures"] if row else 0) or 0),
                    "availability_failures": int((row["availability_failures"] if row else 0) or 0),
                }
            )

    accepted_turns = int((lookback["accepted_turns"] if lookback else 0) or 0)
    response_turns = int((lookback["response_turns"] if lookback else 0) or 0)
    error_turns = int((lookback["error_turns"] if lookback else 0) or 0)
    availability_failures = int((lookback["availability_failures"] if lookback else 0) or 0)
    replay_validation_failures = int((lookback["replay_validation_failures"] if lookback else 0) or 0)

    turn_success_rate = _ratio(response_turns, accepted_turns)
    turn_availability = _ratio(accepted_turns - availability_failures, accepted_turns)
    replay_validation_pass_rate = _ratio(accepted_turns - replay_validation_failures, accepted_turns)
    if accepted_turns == 0:
        replay_validation_pass_rate = 100.0

    turn_latency_p50_ms = float((lookback["turn_latency_p50_ms"] if lookback else 0.0) or 0.0)
    turn_latency_p95_ms = float((lookback["turn_latency_p95_ms"] if lookback else 0.0) or 0.0)
    turn_latency_p99_ms = float((lookback["turn_latency_p99_ms"] if lookback else 0.0) or 0.0)
    navigator_fallback_rate = float((lookback["navigator_fallback_rate"] if lookback else 0.0) or 0.0)
    legality_reject_rate = float((lookback["legality_reject_rate"] if lookback else 0.0) or 0.0)
    safety_rewrite_rate = float((lookback["safety_rewrite_rate"] if lookback else 0.0) or 0.0)

    agent_latency_ms_p95 = {
        str(row["agent"]): float(row["p95_latency_ms"] or 0.0)
        for row in p95_agent_rows
        if row["agent"] is not None
    }
    agent_latency_ms_p99 = {
        str(row["agent"]): float(row["p99_latency_ms"] or 0.0)
        for row in p99_agent_rows
        if row["agent"] is not None
    }

    threshold_breaches: list[dict[str, Any]] = []
    if turn_success_rate < TURN_SUCCESS_SLO_PERCENT:
        threshold_breaches.append(
            {
                "metric": "turn_success_rate",
                "observed": turn_success_rate,
                "target": TURN_SUCCESS_SLO_PERCENT,
                "comparator": ">=",
            }
        )
    if turn_availability < TURN_AVAILABILITY_SLO_PERCENT:
        threshold_breaches.append(
            {
                "metric": "turn_availability",
                "observed": turn_availability,
                "target": TURN_AVAILABILITY_SLO_PERCENT,
                "comparator": ">=",
            }
        )
    if turn_latency_p95_ms > TURN_LATENCY_P95_SLO_MS:
        threshold_breaches.append(
            {
                "metric": "turn_latency_p95_ms",
                "observed": turn_latency_p95_ms,
                "target": TURN_LATENCY_P95_SLO_MS,
                "comparator": "<=",
            }
        )
    if turn_latency_p99_ms > TURN_LATENCY_P99_SLO_MS:
        threshold_breaches.append(
            {
                "metric": "turn_latency_p99_ms",
                "observed": turn_latency_p99_ms,
                "target": TURN_LATENCY_P99_SLO_MS,
                "comparator": "<=",
            }
        )
    if replay_validation_pass_rate < REPLAY_VALIDATION_PASS_SLO_PERCENT:
        threshold_breaches.append(
            {
                "metric": "replay_validation_pass_rate",
                "observed": replay_validation_pass_rate,
                "target": REPLAY_VALIDATION_PASS_SLO_PERCENT,
                "comparator": ">=",
            }
        )
    for agent, target_p95 in AGENT_P95_SLO_MS.items():
        observed = float(agent_latency_ms_p95.get(agent, 0.0) or 0.0)
        if observed > target_p95:
            threshold_breaches.append(
                {
                    "metric": f"agent_latency_p95_ms[{agent}]",
                    "observed": observed,
                    "target": target_p95,
                    "comparator": "<=",
                }
            )

    monthly_accepted_turns = int((monthly["accepted_turns"] if monthly else 0) or 0)
    success_failures_30d = int((monthly["success_failures"] if monthly else 0) or 0)
    availability_failures_30d = int((monthly["availability_failures"] if monthly else 0) or 0)
    availability_budget_errors = float(monthly_accepted_turns * AVAILABILITY_BUDGET_FRACTION)
    success_budget_errors = float(monthly_accepted_turns * SUCCESS_BUDGET_FRACTION)
    availability_consumed_pct = _ratio(availability_failures_30d, availability_budget_errors)
    success_consumed_pct = _ratio(success_failures_30d, success_budget_errors)

    burn_windows: list[dict[str, Any]] = []
    for window in burn_window_counts:
        threshold_consumption_pct = float(window["threshold_consumption_pct"])
        availability_window_consumed_pct = _ratio(window["availability_failures"], availability_budget_errors)
        success_window_consumed_pct = _ratio(window["success_failures"], success_budget_errors)
        burn_windows.append(
            {
                "window_hours": int(window["window_hours"]),
                "threshold_consumption_pct": threshold_consumption_pct,
                "availability_consumed_pct": availability_window_consumed_pct,
                "success_consumed_pct": success_window_consumed_pct,
                "availability_burn_rate": _ratio(availability_window_consumed_pct, threshold_consumption_pct, scale=1.0),
                "success_burn_rate": _ratio(success_window_consumed_pct, threshold_consumption_pct, scale=1.0),
                "availability_alert": (
                    availability_budget_errors > 0 and availability_window_consumed_pct >= threshold_consumption_pct
                ),
                "success_alert": success_budget_errors > 0 and success_window_consumed_pct >= threshold_consumption_pct,
            }
        )

    return {
        "since_hours": normalized_hours,
        "generated_at": now,
        "accepted_turns": accepted_turns,
        "response_turns": response_turns,
        "error_turns": error_turns,
        "turn_success_rate": turn_success_rate,
        "turn_availability": turn_availability,
        "turn_latency_p50_ms": turn_latency_p50_ms,
        "turn_latency_p95_ms": turn_latency_p95_ms,
        "turn_latency_p99_ms": turn_latency_p99_ms,
        "replay_validation_pass_rate": replay_validation_pass_rate,
        "navigator_fallback_rate": navigator_fallback_rate,
        "legality_reject_rate": legality_reject_rate,
        "safety_rewrite_rate": safety_rewrite_rate,
        "agent_latency_ms_p95": agent_latency_ms_p95,
        "agent_latency_ms_p99": agent_latency_ms_p99,
        "threshold_breaches": threshold_breaches,
        "error_budget": {
            "monthly_accepted_turns": monthly_accepted_turns,
            "availability_budget_errors": availability_budget_errors,
            "success_budget_errors": success_budget_errors,
            "availability_failures_30d": availability_failures_30d,
            "success_failures_30d": success_failures_30d,
            "availability_consumed_pct": availability_consumed_pct,
            "success_consumed_pct": success_consumed_pct,
            "availability_remaining_pct": max(0.0, 100.0 - availability_consumed_pct),
            "success_remaining_pct": max(0.0, 100.0 - success_consumed_pct),
            "burn_windows": burn_windows,
        },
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
