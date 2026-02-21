from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from contextlib import asynccontextmanager
from typing import AsyncIterator
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings, load_settings
from app.db import Database
from app.engine import build_demand_contract, chunk_text
from app.content_builder import STAGES as BUILDER_STAGES
from app.content_builder import build_artifact as build_builder_artifact
from app.content_builder import initial_system_messages as builder_initial_system_messages
from app.content_builder import stage_for_key as builder_stage_for_key
from app.content_builder import stage_intro_text as builder_stage_intro_text
from app.content_builder import stage_key_for_index as builder_stage_key_for_index
from app.runtime_arbitration import arbitrate_navigator_selection
from app.runtime_ops import RuntimeOpsController
from app.shadow_harness import run_shadow_comparison
from app.canonical_io import (
    CurriculumImportError,
    export_curriculum_spec,
    parse_curriculum_spec_document,
    validate_and_normalize_curriculum_spec,
)
from app.canonical_runtime import (
    RuntimeContractError,
    annotate_safety_retry_trace,
    commit_tutor_turn,
    make_tutor_turn_error,
    run_safety_rewrite_loop,
    validate_navigator_trace_extension,
)
from app.canonical_projection import project
from app.timeline_store import fetch_timeline_events_prefix, fetch_timeline_last_sequence_no
from app.llm import LLMService, build_llm_service
from app.lock import SessionTurnLock
from app.schemas import (
    AdminHealthResponse,
    BuilderDecisionRequest,
    BuilderSessionResponse,
    BuilderSessionsResponse,
    DeleteBuilderSessionResponse,
    BuilderStageInfo,
    BuilderMessageRequest,
    CreateBuilderSessionRequest,
    AuthUserResponse,
    AuthUsersResponse,
    BootstrapRequest,
    BootstrapResponse,
    CreateSubjectRequest,
    CreateSubjectResponse,
    DeleteSubjectResponse,
    LearnerProfileResponse,
    RegisterUserRequest,
    RegisterUserResponse,
    RecoverRequest,
    RecoverResponse,
    RuntimeOpsEvaluateAlertsRequest,
    RuntimeOpsEvaluateAlertsResponse,
    RuntimeOpsSetLevelRequest,
    RuntimeOpsStateResponse,
    CurriculumSpecExportResponse,
    CurriculumSpecImportRequest,
    CurriculumSpecImportResponse,
    PipelineSnapshotResponse,
    ShadowComparisonRequest,
    ShadowComparisonResponse,
    ShadowComparisonRunsResponse,
    ShadowComparisonRunSummary,
    SessionStateResponse,
    SubjectsResponse,
    SubmitRequest,
    RuntimeSLODashboardResponse,
    GovernanceLatitudeMetricsResponse,
    TurnMetricsResponse,
    UpdateLearnerProfileRequest,
    UpdateSubjectContextRequest,
    UpdateSubjectContextResponse,
    WritingTarget,
    LearnerProfile,
)
from app.sse import SSEBroker
from app import store

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LEGACY_STATIC_DIR = PROJECT_ROOT / "static"
LEGACY_INDEX_PATH = LEGACY_STATIC_DIR / "index.html"
LEGACY_APP_JS_PATH = LEGACY_STATIC_DIR / "app.js"
VUE_DIST_DIR = PROJECT_ROOT / "frontend-vue" / "dist"
VUE_INDEX_PATH = VUE_DIST_DIR / "index.html"
VUE_ASSETS_DIR = VUE_DIST_DIR / "assets"


def _with_demand_contract(turn_brief, *, selected_mode: str, fatigue_signal: bool):
    demand_contract = build_demand_contract(
        mode=selected_mode,
        age_band=turn_brief.age_band,
        ability_level=turn_brief.ability_level,
        writing_fluency=turn_brief.writing_fluency,
        cognitive_style=turn_brief.cognitive_style,
        recent_outcomes=turn_brief.recent_outcomes,
        recent_format_scores=turn_brief.recent_format_scores,
        recent_confidence_scores=turn_brief.recent_confidence_scores,
        low_stamina_recent=turn_brief.low_stamina_recent,
        fatigue_signal=fatigue_signal,
    )
    return turn_brief.model_copy(
        update={
            "demand_level": demand_contract.demand_level,
            "response_contract": {
                "demand_level": demand_contract.demand_level,
                "response_type": demand_contract.response_type,
                "target_length": demand_contract.target_length,
                "structure": demand_contract.structure,
                "required_elements": demand_contract.required_elements,
                "prompt_hint": demand_contract.prompt_hint,
                "downshift_applied": demand_contract.downshift_applied,
                "rationale": demand_contract.rationale,
            },
        }
    )


def _build_writing_target(turn_brief, *, selected_mode: str) -> WritingTarget | None:
    enriched = _with_demand_contract(turn_brief, selected_mode=selected_mode, fatigue_signal=False)
    contract = enriched.response_contract or {}
    if not contract:
        return None

    rationale = (
        "Demand is reduced right now to avoid overload based on recent signals."
        if bool(contract.get("downshift_applied"))
        else "Demand is calibrated from your mode, profile, and recent performance."
    )
    return WritingTarget(
        demand_level=str(contract.get("demand_level", enriched.demand_level)),
        response_type=str(contract.get("response_type", "short explanation")),
        target_length=str(contract.get("target_length", "2-3 sentences")),
        structure=str(contract.get("structure", "direct answer plus brief support")),
        required_elements=[
            str(item)
            for item in contract.get("required_elements", [])
            if isinstance(item, str) and item.strip()
        ],
        prompt_hint=str(contract.get("prompt_hint", "")).strip(),
        rationale=rationale,
    )


def _build_runtime_learner_view_snapshot(
    *,
    curriculum_spec: dict[str, object],
    turn_brief,
) -> dict[str, object]:
    mastery_snapshot = (
        turn_brief.mastery_snapshot if isinstance(turn_brief.mastery_snapshot, dict) else {}
    )
    nodes_state: dict[str, dict[str, float]] = {}
    for node in curriculum_spec.get("nodes", []):
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            continue
        mastery = mastery_snapshot.get(node_id, 0.0)
        mastery_value = float(mastery) if isinstance(mastery, (int, float)) else 0.0
        nodes_state[node_id] = {
            "mastery": max(0.0, min(1.0, mastery_value)),
            "confidence": 0.5,
            "forgetting_risk": 0.0,
            "interest": 0.5,
        }
    return {"nodes": nodes_state}


def _runtime_mode_for_submit(
    *,
    selected_mode: str,
    intent: str,
    signal: str | None,
) -> str:
    if signal == "FATIGUE":
        return "reflect"
    if intent == "SUBMIT_ANSWER":
        if selected_mode == "DIAGNOSTIC":
            return "check"
        return "practice"
    if intent == "CLARIFICATION":
        return "learn"
    return "learn"


def _build_submit_event_intents(
    *,
    runtime_mode: str,
    selected_node: str,
    intent: str,
    signal: str | None,
    learner_message: str,
) -> list[dict[str, object]]:
    intents: list[dict[str, object]] = []
    evidence_common = {
        "raw": {
            "intent": intent,
            "signal": signal,
            "source": "submit_runtime",
            "message_chars": len(learner_message or ""),
        }
    }
    if runtime_mode in {"practice", "check"}:
        intents.append(
            {
                "event_type": "attempt",
                "node_id": selected_node,
                "evidence": dict(evidence_common),
            }
        )
    elif runtime_mode == "reflect":
        intents.append(
            {
                "event_type": "reflection",
                "node_id": selected_node,
                "evidence": dict(evidence_common),
            }
        )
    elif runtime_mode == "learn" and intent == "CLARIFICATION":
        intents.append(
            {
                "event_type": "hint",
                "node_id": selected_node,
                "evidence": dict(evidence_common),
            }
        )
    return intents[:2]


def _build_submit_response_payload(
    *,
    runtime_mode: str,
    selected_node: str,
    response_text: str,
) -> dict[str, object]:
    learner_message = chunk_text(response_text, chunk_size=220)
    if not learner_message:
        learner_message = ["Let's continue."]
    explicit_next_action = "Continue"
    options = ["Continue", "Ask for hint"]
    if runtime_mode in {"practice", "check"}:
        explicit_next_action = "Try next step"
        options = ["Try next step", "Ask for hint"]
    elif runtime_mode == "reflect":
        explicit_next_action = "Share confidence"
        options = ["Share confidence", "Ask for hint"]
    elif runtime_mode == "bridge":
        explicit_next_action = "Take bridge step"
        options = ["Take bridge step", "Ask for hint"]
    return {
        "mode": runtime_mode,
        "selected_node": selected_node,
        "learner_message": learner_message,
        "explicit_next_action": explicit_next_action,
        "options": options,
    }


def _build_submit_decision_trace(
    *,
    session_id: UUID,
    learner_id: UUID,
    curriculum_id: UUID,
    as_of: str,
    runtime_mode: str,
    last_event_sequence_no: int,
    arbitration: dict[str, object],
) -> dict[str, object]:
    selected_node = str(arbitration.get("selected_node"))
    navigator_extension = {
        "selected_node": selected_node,
        "selection_source": arbitration.get("selection_source"),
        "legal_candidates": arbitration.get("legal_candidates"),
        "deterministic_ranked_candidates": arbitration.get("deterministic_ranked_candidates"),
        "fallback_policy": arbitration.get("fallback_policy"),
        "agent_selection": arbitration.get("agent_selection"),
        "mode": runtime_mode,
    }
    trace = {
        "trace_id": f"{session_id}:trace:{uuid4()}",
        "timestamp": as_of,
        "learner_id": str(learner_id),
        "curriculum_id": str(curriculum_id),
        "curriculum_version": 1,
        "projection_version": "1.0.0",
        "projection_components": {"scoring_model_version": "1.0.1"},
        "view_basis": {
            "curriculum_version": 1,
            "last_event_sequence_no": int(last_event_sequence_no),
            "as_of": as_of,
        },
        "validation": {
            "target_node": selected_node,
            "permitted": True,
        },
        "resolution": {
            "chosen_node": selected_node,
            "strategy": "direct",
            "extensions": {
                "navigator": navigator_extension,
            },
        },
        "proposals": [
            {
                "agent": "navigator",
                "recommended_node": (
                    arbitration.get("agent_selection", {}).get("proposed_node")
                    if isinstance(arbitration.get("agent_selection"), dict)
                    and isinstance(arbitration.get("agent_selection", {}).get("proposed_node"), str)
                    and arbitration.get("agent_selection", {}).get("proposed_node")
                    else selected_node
                ),
                "confidence": 0.5,
                "rationale": (
                    arbitration.get("agent_selection", {}).get("rationale")
                    if isinstance(arbitration.get("agent_selection"), dict)
                    and isinstance(arbitration.get("agent_selection", {}).get("rationale"), str)
                    and arbitration.get("agent_selection", {}).get("rationale")
                    else f"submit_runtime_mode={runtime_mode}"
                ),
            }
        ],
    }
    validate_navigator_trace_extension(trace)
    return trace


def _http_status_for_tutor_error_code(code: str) -> int:
    if code in {"no_legal_move", "bridge_too_long", "goal_unavailable", "safety_blocked"}:
        return 409
    if code in {"agent_timeout", "internal_error"}:
        return 503
    return 500


def _apply_degradation_response_limit(
    response_payload: dict[str, object],
    *,
    degradation_level: int,
) -> dict[str, object]:
    if degradation_level <= 0:
        return response_payload
    payload = dict(response_payload)
    chunks = payload.get("learner_message")
    explicit_next_action = str(payload.get("explicit_next_action") or "Continue").strip() or "Continue"
    if isinstance(chunks, list):
        normalized_chunks = [str(item).strip() for item in chunks if isinstance(item, str) and str(item).strip()]
    else:
        normalized_chunks = []
    if not normalized_chunks:
        normalized_chunks = ["Let's continue."]
    primary = normalized_chunks[0]
    action_line = f"Next action: {explicit_next_action}."
    payload["learner_message"] = [primary, action_line]
    options = payload.get("options")
    if isinstance(options, list) and degradation_level >= 2:
        limited_options = [str(item).strip() for item in options if isinstance(item, str) and str(item).strip()]
        payload["options"] = limited_options[:1] if limited_options else [explicit_next_action]
    return payload


def _runtime_ops_state_response(payload: dict[str, object]) -> RuntimeOpsStateResponse:
    return RuntimeOpsStateResponse(**payload)


def _builder_stages_response() -> list[BuilderStageInfo]:
    return [
        BuilderStageInfo(
            key=stage["key"],
            title=stage["title"],
            description=stage["description"],
        )
        for stage in BUILDER_STAGES
    ]


def _as_builder_profile(payload: object) -> LearnerProfile:
    if isinstance(payload, dict):
        try:
            return LearnerProfile(**payload)
        except Exception:
            pass
    return LearnerProfile()


def _builder_session_response(payload: dict[str, object]) -> BuilderSessionResponse:
    profile = _as_builder_profile(payload.get("profile_snapshot"))
    messages = payload.get("messages") if isinstance(payload.get("messages"), list) else []
    artifacts = payload.get("artifacts") if isinstance(payload.get("artifacts"), list) else []
    return BuilderSessionResponse(
        session_id=payload["session_id"],
        user_id=payload["user_id"],
        subject=str(payload.get("subject") or "General Reasoning"),
        current_stage_index=int(payload.get("current_stage_index") or 0),
        status=str(payload.get("status") or "ACTIVE"),
        stages=_builder_stages_response(),
        profile_snapshot=profile,
        subject_context=(str(payload.get("subject_context")).strip() if payload.get("subject_context") else None),
        created_at=payload["created_at"],
        updated_at=payload["updated_at"],
        messages=messages,
        artifacts=[
            {
                "artifact_id": row["artifact_id"],
                "stage_key": row["stage_key"],
                "version": row["version"],
                "summary": row["summary"],
                "content": row["content"],
                "profile_snapshot": _as_builder_profile(row.get("profile_snapshot")),
                "created_at": row["created_at"],
            }
            for row in artifacts
        ],
    )


def _builder_stage_index(stage_key: str) -> int:
    key = (stage_key or "").strip().lower()
    for idx, stage in enumerate(BUILDER_STAGES):
        if stage["key"] == key:
            return idx
    return 0


def _builder_prior_artifacts(
    *,
    stage_key: str,
    latest_artifacts: dict[str, dict[str, object]],
) -> list[dict[str, object]]:
    current_index = _builder_stage_index(stage_key)
    if current_index <= 0:
        return []
    rows: list[dict[str, object]] = []
    for idx in range(current_index):
        key = BUILDER_STAGES[idx]["key"]
        row = latest_artifacts.get(key)
        if isinstance(row, dict):
            rows.append({"stage_key": key, **row})
    return rows


def _builder_apply_carry_forward(
    *,
    stage_key: str,
    content: str,
    latest_artifacts: dict[str, dict[str, object]],
) -> str:
    body = (content or "").strip()
    if not body or stage_key == "intake":
        return body
    if "## Carried Forward Inputs" in body:
        return body
    prior = _builder_prior_artifacts(stage_key=stage_key, latest_artifacts=latest_artifacts)
    if not prior:
        return body
    lines = ["## Carried Forward Inputs"]
    for row in prior:
        summary = str(row.get("summary") or "(no summary)").strip()
        version = row.get("version")
        version_suffix = f" v{version}" if version is not None else ""
        lines.append(f"- {row['stage_key']}{version_suffix}: {summary}")
    lines.append("")
    lines.append(body)
    return "\n".join(lines)


def _builder_carry_forward_note(
    *,
    stage_key: str,
    latest_artifacts: dict[str, dict[str, object]],
) -> str | None:
    prior = _builder_prior_artifacts(stage_key=stage_key, latest_artifacts=latest_artifacts)
    if not prior:
        return None
    parts: list[str] = []
    for row in prior:
        summary = str(row.get("summary") or "(no summary)").strip()
        if len(summary) > 72:
            summary = summary[:69] + "..."
        version = row.get("version")
        version_suffix = f" v{version}" if version is not None else ""
        parts.append(f"{row['stage_key']}{version_suffix}: {summary}")
    if not parts:
        return None
    return "Carrying forward from prior stages: " + "; ".join(parts)


def sse_event(event: str, data: object) -> str:
    """Format a Server-Sent Event frame.

    SSE requires each payload line to be prefixed with `data:`. If we embed raw
    newlines inside a single `data:` line, browsers will treat subsequent lines
    as separate fields and the frontend parser will drop them.
    """
    body = data if isinstance(data, str) else json.dumps(data)
    # Normalize CRLF/CR to LF so we can safely split and preserve empty lines.
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    data_lines = body.split("\n")
    framed = "\n".join(f"data: {line}" for line in data_lines)
    return f"event: {event}\n{framed}\n\n"


async def _check_database_health(pool) -> bool:
    try:
        async with pool.acquire() as conn:
            value = await conn.fetchval("SELECT 1")
        return int(value or 0) == 1
    except Exception:
        logger.exception("Database health check failed")
        return False


def _check_ollama_health(base_url: str, timeout_seconds: float) -> tuple[bool, str]:
    url = urljoin(base_url.rstrip("/") + "/", "api/tags")
    req = Request(url, method="GET")
    try:
        with urlopen(req, timeout=timeout_seconds) as response:
            if 200 <= response.status < 300:
                return True, "reachable"
            return False, f"http_{response.status}"
    except (HTTPError, URLError, TimeoutError) as exc:
        return False, str(exc)
    except Exception as exc:  # pragma: no cover - defensive catch
        return False, str(exc)


def _check_openai_health(
    base_url: str,
    api_key: str | None,
    timeout_seconds: float,
) -> tuple[bool, str]:
    if not api_key:
        return False, "missing_api_key"
    url = urljoin(base_url.rstrip("/") + "/", "models")
    req = Request(
        url,
        method="GET",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    try:
        with urlopen(req, timeout=timeout_seconds) as response:
            if 200 <= response.status < 300:
                return True, "reachable"
            return False, f"http_{response.status}"
    except (HTTPError, URLError, TimeoutError) as exc:
        return False, str(exc)
    except Exception as exc:  # pragma: no cover - defensive catch
        return False, str(exc)


def _require_admin_token(settings: Settings, presented_token: str | None) -> None:
    if settings.admin_token is None:
        raise HTTPException(status_code=503, detail="ADMIN_TOKEN is not configured")
    if presented_token != settings.admin_token:
        raise HTTPException(status_code=403, detail="Invalid admin token")


async def _require_user_from_api_key(pool, presented_api_key: str | None):
    if not presented_api_key:
        raise HTTPException(status_code=401, detail="Missing API key")
    user = await store.get_user_by_api_key(pool, presented_api_key)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return user


def _assert_session_owner(session, user_id: UUID) -> None:
    if session is None or session["user_id"] != user_id:
        raise HTTPException(status_code=404, detail="Session not found")


def _strict_llm_enabled(llm: LLMService) -> bool:
    return bool(getattr(llm, "strict_failures", False))


async def _ensure_bootstrap_tutor_message(
    pool,
    llm: LLMService,
    session_id: UUID,
) -> str | None:
    try:
        latest = await store.fetch_latest_tutor_message(pool, session_id)
        if latest:
            return str(latest)

        turn_brief = await store.build_turn_brief(pool, session_id, fatigue_signal=False)
        selected_mode = turn_brief.active_mode or "DIAGNOSTIC"
        turn_brief = _with_demand_contract(
            turn_brief,
            selected_mode=selected_mode,
            fatigue_signal=False,
        )
        response_text = await asyncio.to_thread(
            llm.generate_tutor_response,
            selected_mode,
            turn_brief,
            "",
            "BOOTSTRAP",
        )
        cleaned = response_text.strip()
        if not cleaned:
            return None
        await store.append_dialogue_turn(pool, session_id, "tutor", cleaned)
        return cleaned
    except Exception:
        logger.exception("Could not generate bootstrap tutor message for session %s", session_id)
        if _strict_llm_enabled(llm):
            raise
        return None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    database = Database(settings.database_url)
    await database.connect()
    await store.ensure_content_builder_tables(database.require_pool())
    await store.ensure_learning_content_tables(database.require_pool())
    await store.ensure_curriculum_spec_tables(database.require_pool())

    app.state.settings = settings
    app.state.db = database
    app.state.llm = build_llm_service(
        provider=settings.llm_provider,
        openai_api_key=settings.openai_api_key,
        openai_base_url=settings.openai_base_url,
        openai_model=settings.openai_model,
        openai_timeout_seconds=settings.openai_timeout_seconds,
        ollama_base_url=settings.ollama_base_url,
        ollama_model=settings.ollama_model,
        ollama_timeout_seconds=settings.ollama_timeout_seconds,
        strict_failures=settings.llm_strict_failures,
    )
    app.state.locks = SessionTurnLock()
    app.state.broker = SSEBroker()
    app.state.ops_controller = RuntimeOpsController(
        initial_level=settings.runtime_ops_initial_degradation_level,
        auto_degrade=settings.runtime_ops_auto_degrade,
        inflight_caps={
            0: settings.runtime_ops_max_inflight_normal,
            1: settings.runtime_ops_max_inflight_l1,
            2: settings.runtime_ops_max_inflight_l2,
            3: settings.runtime_ops_max_inflight_l3,
        },
    )
    try:
        yield
    finally:
        await database.disconnect()


app = FastAPI(title="Agentic Tutor V0", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=str(VUE_ASSETS_DIR), check_dir=False), name="vue-assets")


def _default_index_path() -> Path:
    if VUE_INDEX_PATH.exists():
        return VUE_INDEX_PATH
    return LEGACY_INDEX_PATH


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(str(_default_index_path()))


@app.get("/legacy")
async def legacy_index() -> FileResponse:
    return FileResponse(str(LEGACY_INDEX_PATH))


@app.get("/app.js")
async def app_js() -> FileResponse:
    return FileResponse(str(LEGACY_APP_JS_PATH), media_type="application/javascript")


@app.get("/subjects", response_model=SubjectsResponse)
async def subjects(
    x_api_key: str | None = Header(default=None),
) -> SubjectsResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    return SubjectsResponse(subjects=await store.list_subjects_for_user(pool, user["id"]))


@app.post("/subjects", response_model=CreateSubjectResponse)
async def create_subject(
    payload: CreateSubjectRequest,
    x_api_key: str | None = Header(default=None),
) -> CreateSubjectResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    try:
        subject = await store.create_subject(
            pool,
            user_id=user["id"],
            name=payload.name,
            parent_subject_id=payload.parent_subject_id,
            parent_subject_name=payload.parent_subject_name,
            definition=payload.definition,
            scope_kind=payload.scope_kind,
            source_notes=payload.source_notes,
            context_notes=payload.context_notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CreateSubjectResponse(subject=subject)


@app.patch("/subjects/{subject_id}/context", response_model=UpdateSubjectContextResponse)
async def update_subject_context(
    subject_id: UUID,
    payload: UpdateSubjectContextRequest,
    x_api_key: str | None = Header(default=None),
) -> UpdateSubjectContextResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    try:
        subject = await store.update_subject_context(
            pool,
            user_id=user["id"],
            subject_id=subject_id,
            definition=payload.definition,
            scope_kind=payload.scope_kind,
            source_notes=payload.source_notes,
            context_notes=payload.context_notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return UpdateSubjectContextResponse(subject=subject)


@app.delete("/subjects/{subject_id}", response_model=DeleteSubjectResponse)
async def delete_subject(
    subject_id: UUID,
    x_api_key: str | None = Header(default=None),
) -> DeleteSubjectResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    try:
        deleted_subject_ids = await store.delete_subject(pool, user_id=user["id"], subject_id=subject_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DeleteSubjectResponse(deleted_subject_ids=deleted_subject_ids)


@app.post("/session/bootstrap", response_model=BootstrapResponse)
async def bootstrap_session(
    payload: BootstrapRequest | None = None,
    x_api_key: str | None = Header(default=None),
) -> BootstrapResponse:
    pool = app.state.db.require_pool()
    llm: LLMService = app.state.llm
    user = await _require_user_from_api_key(pool, x_api_key)
    try:
        values = await store.bootstrap_default_session(
            pool,
            user_id=user["id"],
            subject=payload.subject if payload else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        tutor_message = await _ensure_bootstrap_tutor_message(pool, llm, values["session_id"])
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Tutor bootstrap failed while strict LLM mode is enabled.",
        ) from exc
    return BootstrapResponse(**values, tutor_message=tutor_message)


@app.get("/session/{session_id}/state", response_model=SessionStateResponse)
async def session_state(
    session_id: UUID,
    x_api_key: str | None = Header(default=None),
) -> SessionStateResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    async with pool.acquire() as conn:
        session = await store.fetch_session(conn, session_id)
    _assert_session_owner(session, user["id"])

    state = await store.fetch_state_response(pool, session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    try:
        turn_brief = await store.build_turn_brief(pool, session_id, fatigue_signal=False)
        selected_mode = turn_brief.active_mode or "FACTUAL"
        writing_target = _build_writing_target(turn_brief, selected_mode=selected_mode)
        if writing_target is not None:
            return state.model_copy(update={"writing_target": writing_target})
    except Exception:
        logger.exception("Could not compute writing target for session %s", session_id)
    return state


@app.get("/profile", response_model=LearnerProfileResponse)
async def learner_profile(
    session_id: UUID = Query(...),
    x_api_key: str | None = Header(default=None),
) -> LearnerProfileResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    try:
        profile = await store.fetch_learner_profile(pool, user_id=user["id"], session_id=session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return LearnerProfileResponse(**profile)


@app.patch("/profile", response_model=LearnerProfileResponse)
async def patch_learner_profile(
    payload: UpdateLearnerProfileRequest,
    session_id: UUID = Query(...),
    x_api_key: str | None = Header(default=None),
) -> LearnerProfileResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    try:
        profile = await store.update_learner_profile(
            pool,
            user_id=user["id"],
            session_id=session_id,
            age_band=payload.age_band,
            ability_level=payload.ability_level,
            writing_fluency=payload.writing_fluency,
            cognitive_style=payload.cognitive_style,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return LearnerProfileResponse(**profile)


@app.get("/events")
async def events(
    session_id: UUID = Query(...),
    api_key: str | None = Query(default=None),
    x_api_key: str | None = Header(default=None),
) -> StreamingResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key or api_key)
    async with pool.acquire() as conn:
        session = await store.fetch_session(conn, session_id)
    _assert_session_owner(session, user["id"])

    broker: SSEBroker = app.state.broker

    async def event_generator() -> AsyncIterator[str]:
        async with broker.subscribe(str(session_id)) as queue:
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                    yield payload
                except TimeoutError:
                    yield ": keepalive\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.post("/admin/recover", response_model=RecoverResponse)
async def admin_recover(
    payload: RecoverRequest,
    x_admin_token: str | None = Header(default=None),
) -> RecoverResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)

    pool = app.state.db.require_pool()
    recovered = await store.recover_stuck_sessions(
        pool,
        older_than_seconds=payload.older_than_seconds,
    )
    return RecoverResponse(
        recovered=recovered,
        threshold_seconds=payload.older_than_seconds,
    )


@app.post("/auth/register", response_model=RegisterUserResponse)
async def auth_register(payload: RegisterUserRequest) -> RegisterUserResponse:
    pool = app.state.db.require_pool()
    user = await store.create_user(pool, payload.display_name)
    return RegisterUserResponse(
        user_id=user["id"],
        display_name=user["display_name"],
        api_key=user["api_key"],
    )


@app.get("/auth/me", response_model=AuthUserResponse)
async def auth_me(
    x_api_key: str | None = Header(default=None),
) -> AuthUserResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    return AuthUserResponse(
        user_id=user["id"],
        display_name=user["display_name"],
    )


@app.get("/auth/users", response_model=AuthUsersResponse)
async def auth_users(
    limit: int = Query(default=200, ge=1, le=1000),
) -> AuthUsersResponse:
    pool = app.state.db.require_pool()
    rows = await store.list_users(pool, limit=limit)
    return AuthUsersResponse(
        users=[
            {
                "user_id": row["id"],
                "display_name": row["display_name"],
                "api_key": row["api_key"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    )


@app.get("/builder/sessions", response_model=BuilderSessionsResponse)
async def list_builder_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    x_api_key: str | None = Header(default=None),
) -> BuilderSessionsResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    sessions = await store.list_builder_sessions(pool, user_id=user["id"], limit=limit)
    return BuilderSessionsResponse(sessions=sessions)


@app.post("/builder/sessions", response_model=BuilderSessionResponse)
async def create_builder_session(
    payload: CreateBuilderSessionRequest | None = None,
    x_api_key: str | None = Header(default=None),
) -> BuilderSessionResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)

    subject = (payload.subject if payload and payload.subject else "").strip() or "General Reasoning"
    profile = await store.fetch_latest_profile_for_user(pool, user_id=user["id"])
    subject_context = await store.fetch_subject_context_for_builder(
        pool,
        user_id=user["id"],
        subject=subject,
    )
    created = await store.create_builder_session(
        pool,
        user_id=user["id"],
        subject=subject,
        profile_snapshot=profile.model_dump(),
        subject_context=subject_context,
    )
    for message in builder_initial_system_messages(subject=subject, profile=profile):
        await store.append_builder_message(
            pool,
            session_id=created["session_id"],
            role=message["role"],
            stage_key=message["stage_key"],
            content=message["content"],
        )
    persisted = await store.fetch_builder_session(
        pool,
        user_id=user["id"],
        session_id=created["session_id"],
    )
    if persisted is None:
        raise HTTPException(status_code=500, detail="Could not load created builder session")
    return _builder_session_response(persisted)


@app.get("/builder/sessions/{session_id}", response_model=BuilderSessionResponse)
async def get_builder_session(
    session_id: UUID,
    x_api_key: str | None = Header(default=None),
) -> BuilderSessionResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    payload = await store.fetch_builder_session(pool, user_id=user["id"], session_id=session_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Builder session not found")
    return _builder_session_response(payload)


@app.delete("/builder/sessions/{session_id}", response_model=DeleteBuilderSessionResponse)
async def delete_builder_session(
    session_id: UUID,
    x_api_key: str | None = Header(default=None),
) -> DeleteBuilderSessionResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    deleted = await store.delete_builder_session(pool, user_id=user["id"], session_id=session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Builder session not found")
    return DeleteBuilderSessionResponse(deleted_session_id=session_id)


@app.post("/builder/sessions/{session_id}/message", response_model=BuilderSessionResponse)
async def post_builder_message(
    session_id: UUID,
    payload: BuilderMessageRequest,
    x_api_key: str | None = Header(default=None),
) -> BuilderSessionResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    session = await store.fetch_builder_session(pool, user_id=user["id"], session_id=session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Builder session not found")
    if str(session.get("status") or "").upper() == "COMPLETE":
        raise HTTPException(status_code=409, detail="Builder session is complete")

    stage_key = builder_stage_key_for_index(int(session.get("current_stage_index") or 0))
    await store.append_builder_message(
        pool,
        session_id=session_id,
        role="user",
        stage_key=stage_key,
        content=payload.message.strip(),
    )

    latest_artifacts = await store.fetch_latest_artifacts_by_stage(pool, session_id=session_id)
    profile = _as_builder_profile(session.get("profile_snapshot"))
    subject = str(session.get("subject") or "General Reasoning")
    subject_context = str(session.get("subject_context")) if session.get("subject_context") else None
    stage = builder_stage_for_key(stage_key)
    llm: LLMService = app.state.llm
    user_message = payload.message.strip()

    session_messages = session.get("messages") if isinstance(session.get("messages"), list) else []
    stage_messages = [
        {
            "role": str(item.get("role") or ""),
            "stage_key": str(item.get("stage_key") or ""),
            "content": str(item.get("content") or ""),
        }
        for item in session_messages
        if str(item.get("stage_key") or "") == stage_key
    ]
    stage_messages.append({"role": "user", "stage_key": stage_key, "content": user_message})

    try:
        generated = await asyncio.to_thread(
            llm.generate_builder_artifact,
            stage_key=stage_key,
            stage_title=stage["title"],
            stage_description=stage["description"],
            subject=subject,
            profile=profile,
            subject_context=subject_context,
            user_message=user_message,
            stage_messages=stage_messages[-10:],
            latest_artifacts=latest_artifacts,
        )
        summary = str(generated.get("summary") or "").strip()
        content = str(generated.get("content") or "").strip()
        if not summary or not content:
            raise ValueError("Builder generation returned empty summary/content")
    except Exception:
        if _strict_llm_enabled(llm):
            raise HTTPException(status_code=503, detail="Builder generation failed while strict LLM mode is enabled.")
        logger.exception("Builder generation failed; falling back to deterministic builder output")
        summary, content = build_builder_artifact(
            stage_key=stage_key,
            subject=subject,
            profile=profile,
            subject_context=subject_context,
            user_message=user_message,
            latest_artifacts=latest_artifacts,
        )
    content = _builder_apply_carry_forward(
        stage_key=stage_key,
        content=content,
        latest_artifacts=latest_artifacts,
    )
    artifact = await store.create_builder_artifact(
        pool,
        session_id=session_id,
        stage_key=stage_key,
        summary=summary,
        content=content,
        profile_snapshot=profile.model_dump(),
    )
    await store.append_builder_message(
        pool,
        session_id=session_id,
        role="agent",
        stage_key=stage_key,
        content=(
            f"Drafted {summary} (v{artifact['version']}). "
            "Review the artifact, then choose Approve Step or Request Revision."
        ),
    )

    refreshed = await store.fetch_builder_session(pool, user_id=user["id"], session_id=session_id)
    if refreshed is None:
        raise HTTPException(status_code=500, detail="Builder session could not be refreshed")
    return _builder_session_response(refreshed)


@app.post("/builder/sessions/{session_id}/decision", response_model=BuilderSessionResponse)
async def post_builder_decision(
    session_id: UUID,
    payload: BuilderDecisionRequest,
    x_api_key: str | None = Header(default=None),
) -> BuilderSessionResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    session = await store.fetch_builder_session(pool, user_id=user["id"], session_id=session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Builder session not found")

    decision = payload.decision.strip().upper()
    current_index = int(session.get("current_stage_index") or 0)
    stage_key = builder_stage_key_for_index(current_index)

    if decision == "REVISE":
        note = (payload.notes or "").strip()
        if note:
            await store.append_builder_message(
                pool,
                session_id=session_id,
                role="system",
                stage_key=stage_key,
                content=f"Revision requested for this step: {note}",
            )
        else:
            await store.append_builder_message(
                pool,
                session_id=session_id,
                role="system",
                stage_key=stage_key,
                content="Revision requested. Send guidance for the next draft.",
            )
    else:
        latest_artifacts = await store.fetch_latest_artifacts_by_stage(pool, session_id=session_id)
        if stage_key not in latest_artifacts:
            raise HTTPException(status_code=400, detail="Generate at least one draft before approval.")

        next_index = current_index + 1
        if next_index >= len(BUILDER_STAGES):
            await store.update_builder_session_stage(
                pool,
                session_id=session_id,
                current_stage_index=current_index,
                status="COMPLETE",
            )
            await store.append_builder_message(
                pool,
                session_id=session_id,
                role="system",
                stage_key=stage_key,
                content="All steps approved. Content Builder v0 plan is complete.",
            )
        else:
            next_stage_key = builder_stage_key_for_index(next_index)
            await store.update_builder_session_stage(
                pool,
                session_id=session_id,
                current_stage_index=next_index,
                status="ACTIVE",
            )
            await store.append_builder_message(
                pool,
                session_id=session_id,
                role="system",
                stage_key=next_stage_key,
                content=builder_stage_intro_text(
                    stage_key=next_stage_key,
                    subject=str(session.get("subject") or "General Reasoning"),
                ),
            )
            carry_note = _builder_carry_forward_note(
                stage_key=next_stage_key,
                latest_artifacts=latest_artifacts,
            )
            if carry_note:
                await store.append_builder_message(
                    pool,
                    session_id=session_id,
                    role="system",
                    stage_key=next_stage_key,
                    content=carry_note,
                )

    refreshed = await store.fetch_builder_session(pool, user_id=user["id"], session_id=session_id)
    if refreshed is None:
        raise HTTPException(status_code=500, detail="Builder session could not be refreshed")
    return _builder_session_response(refreshed)


@app.get("/admin/health", response_model=AdminHealthResponse)
async def admin_health(
    x_admin_token: str | None = Header(default=None),
) -> AdminHealthResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)

    pool = app.state.db.require_pool()
    database_ok = await _check_database_health(pool)

    llm_provider = settings.llm_provider.strip().lower() or "stub"
    llm_ok = True
    llm_detail = "stub provider active"
    if llm_provider == "openai":
        llm_ok, llm_detail = await asyncio.to_thread(
            _check_openai_health,
            settings.openai_base_url,
            settings.openai_api_key,
            settings.openai_timeout_seconds,
        )
    elif llm_provider == "ollama":
        llm_ok, llm_detail = await asyncio.to_thread(
            _check_ollama_health,
            settings.ollama_base_url,
            settings.ollama_timeout_seconds,
        )
    elif llm_provider != "stub":
        llm_ok = False
        llm_detail = f"unknown provider: {llm_provider}"

    status = "ok" if (database_ok and llm_ok) else "degraded"
    return AdminHealthResponse(
        status=status,
        database_ok=database_ok,
        llm_ok=llm_ok,
        llm_provider=llm_provider,
        llm_detail=llm_detail,
    )


@app.get("/admin/metrics/turns", response_model=TurnMetricsResponse)
async def admin_turn_metrics(
    since_hours: int = Query(default=168, ge=1, le=24 * 180),
    x_admin_token: str | None = Header(default=None),
) -> TurnMetricsResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    pool = app.state.db.require_pool()
    summary = await store.fetch_turn_metrics_summary(pool, since_hours=since_hours)
    return TurnMetricsResponse(**summary)


@app.get("/admin/metrics/slo", response_model=RuntimeSLODashboardResponse)
async def admin_runtime_slo_dashboard(
    since_hours: int = Query(default=24 * 28, ge=1, le=24 * 180),
    x_admin_token: str | None = Header(default=None),
) -> RuntimeSLODashboardResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    pool = app.state.db.require_pool()
    summary = await store.fetch_runtime_slo_dashboard(pool, since_hours=since_hours)
    return RuntimeSLODashboardResponse(**summary)


@app.get("/admin/metrics/governance-latitude", response_model=GovernanceLatitudeMetricsResponse)
async def admin_governance_latitude_metrics(
    since_days: int = Query(default=30, ge=1, le=365),
    min_daily_decisions: int = Query(default=50, ge=1, le=100000),
    x_admin_token: str | None = Header(default=None),
) -> GovernanceLatitudeMetricsResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    pool = app.state.db.require_pool()
    summary = await store.fetch_governance_latitude_metrics(
        pool,
        since_days=since_days,
        min_daily_decisions=min_daily_decisions,
    )
    return GovernanceLatitudeMetricsResponse(**summary)


@app.get("/admin/ops/state", response_model=RuntimeOpsStateResponse)
async def admin_runtime_ops_state(
    x_admin_token: str | None = Header(default=None),
) -> RuntimeOpsStateResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    ops = app.state.ops_controller
    snapshot = await ops.snapshot()
    return _runtime_ops_state_response(snapshot)


@app.post("/admin/ops/degradation", response_model=RuntimeOpsStateResponse)
async def admin_runtime_ops_set_degradation(
    payload: RuntimeOpsSetLevelRequest,
    x_admin_token: str | None = Header(default=None),
) -> RuntimeOpsStateResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    ops = app.state.ops_controller
    snapshot = await ops.set_level(
        level=payload.level,
        reason=payload.reason,
        actor="admin",
        manual_override=payload.manual_override,
    )
    return _runtime_ops_state_response(snapshot)


@app.post("/admin/ops/alerts/evaluate", response_model=RuntimeOpsEvaluateAlertsResponse)
async def admin_runtime_ops_evaluate_alerts(
    payload: RuntimeOpsEvaluateAlertsRequest,
    x_admin_token: str | None = Header(default=None),
) -> RuntimeOpsEvaluateAlertsResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    pool = app.state.db.require_pool()
    ops = app.state.ops_controller
    dashboard = await store.fetch_runtime_slo_dashboard(pool, since_hours=payload.since_hours)
    evaluation = await ops.evaluate_from_dashboard(dashboard, auto_apply=payload.auto_apply)
    state = await ops.snapshot()
    return RuntimeOpsEvaluateAlertsResponse(**evaluation, state=_runtime_ops_state_response(state))


@app.post("/admin/shadow/compare", response_model=ShadowComparisonResponse)
async def admin_shadow_compare(
    payload: ShadowComparisonRequest,
    x_admin_token: str | None = Header(default=None),
) -> ShadowComparisonResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    pool = app.state.db.require_pool()
    comparison = run_shadow_comparison(
        compared_turns=[row.model_dump() for row in payload.compared_turns],
        mode_mix_weights=payload.mode_mix_weights,
        observed_window_days=payload.observed_window_days,
        stability_window_days_required=payload.stability_window_days_required,
        min_sample_size_required=payload.min_sample_size_required,
        batch_key=payload.batch_key,
        notes=payload.notes,
    )
    persisted = await store.persist_migration_artifact(
        pool,
        artifact_type="shadow_comparison_run",
        batch_key=payload.batch_key,
        payload={
            "input": payload.model_dump(),
            "result": comparison,
        },
    )
    result = dict(comparison)
    result["artifact_id"] = str(persisted["artifact_id"])
    result["created_at"] = persisted["created_at"]
    result["batch_key"] = persisted.get("batch_key")
    return ShadowComparisonResponse(**result)


@app.get("/admin/shadow/runs", response_model=ShadowComparisonRunsResponse)
async def admin_shadow_runs(
    limit: int = Query(default=20, ge=1, le=200),
    x_admin_token: str | None = Header(default=None),
) -> ShadowComparisonRunsResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    pool = app.state.db.require_pool()
    rows = await store.list_migration_artifacts(
        pool,
        artifact_type="shadow_comparison_run",
        limit=limit,
    )
    runs: list[ShadowComparisonRunSummary] = []
    for row in rows:
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        result = payload.get("result") if isinstance(payload, dict) else {}
        if not isinstance(result, dict):
            continue
        runs.append(
            ShadowComparisonRunSummary(
                artifact_id=str(row["artifact_id"]),
                created_at=row["created_at"],
                batch_key=row.get("batch_key"),
                compared_turns=int(result.get("compared_turns", 0)),
                hard_divergence_count=int(result.get("hard_divergence_count", 0)),
                weighted_soft_divergence_rate_pct=float(result.get("weighted_soft_divergence_rate_pct", 0.0)),
                switch_eligible=bool(result.get("switch_eligible", False)),
            )
        )
    return ShadowComparisonRunsResponse(runs=runs)


@app.post("/admin/curriculum-specs/import", response_model=CurriculumSpecImportResponse)
async def admin_import_curriculum_spec(
    payload: CurriculumSpecImportRequest,
    x_admin_token: str | None = Header(default=None),
) -> CurriculumSpecImportResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    pool = app.state.db.require_pool()

    try:
        parsed = parse_curriculum_spec_document(
            payload.document,
            document_format=payload.document_format,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid curriculum document: {exc}") from exc

    prior_spec_payload: dict[str, object] | None = None
    curriculum_id_hint = str(parsed.get("curriculum_id") or "").strip()
    curriculum_version_hint = parsed.get("curriculum_version")
    if curriculum_id_hint and isinstance(curriculum_version_hint, int) and curriculum_version_hint > 1:
        prior = await store.fetch_curriculum_spec(
            pool,
            curriculum_id=curriculum_id_hint,
            curriculum_version=curriculum_version_hint - 1,
        )
        if prior is not None and isinstance(prior.get("payload"), dict):
            prior_spec_payload = dict(prior["payload"])

    try:
        validated = validate_and_normalize_curriculum_spec(parsed, prior_spec=prior_spec_payload)
    except CurriculumImportError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "stage": exc.stage,
                "errors": [
                    {
                        "code": issue.code,
                        "message": issue.message,
                        "path": issue.path,
                    }
                    for issue in exc.issues
                ],
            },
        ) from exc

    normalized = validated.normalized_spec
    if payload.persist:
        persisted = await store.persist_curriculum_spec(
            pool,
            payload=normalized,
            source_format=payload.document_format,
        )
        already_present = bool(persisted.get("already_present", False))
    else:
        already_present = False

    return CurriculumSpecImportResponse(
        curriculum_id=str(normalized.get("curriculum_id")),
        curriculum_version=int(normalized.get("curriculum_version", 0)),
        spec_version=str(normalized.get("spec_version")),
        source_format=payload.document_format,
        persisted=bool(payload.persist),
        already_present=already_present,
        warnings=[
            {
                "code": warning.code,
                "message": warning.message,
                "path": warning.path,
            }
            for warning in validated.warnings
        ],
    )


@app.get(
    "/admin/curriculum-specs/{curriculum_id}/versions/{curriculum_version}",
    response_model=CurriculumSpecExportResponse,
)
async def admin_export_curriculum_spec(
    curriculum_id: str,
    curriculum_version: int,
    document_format: str = Query(default="json"),
    x_admin_token: str | None = Header(default=None),
) -> CurriculumSpecExportResponse:
    settings: Settings = app.state.settings
    _require_admin_token(settings, x_admin_token)
    normalized_format = str(document_format).strip().lower()
    if normalized_format not in {"json", "yaml"}:
        raise HTTPException(status_code=400, detail="document_format must be 'json' or 'yaml'")
    response_format: str = normalized_format

    pool = app.state.db.require_pool()
    row = await store.fetch_curriculum_spec(
        pool,
        curriculum_id=curriculum_id,
        curriculum_version=curriculum_version,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="curriculum spec not found")

    spec_payload = row.get("payload")
    if not isinstance(spec_payload, dict):
        raise HTTPException(status_code=500, detail="stored curriculum spec payload is invalid")
    document = export_curriculum_spec(spec_payload, document_format=normalized_format)
    return CurriculumSpecExportResponse(
        curriculum_id=str(row["curriculum_id"]),
        curriculum_version=int(row["curriculum_version"]),
        spec_version=str(row["spec_version"]),
        source_format=str(row["source_format"]),
        document_format=response_format,
        document=document,
        imported_at=row["imported_at"],
    )


@app.get("/session/{session_id}/pipeline", response_model=PipelineSnapshotResponse)
async def session_pipeline_snapshot(
    session_id: UUID,
    limit: int = Query(default=20, ge=1, le=200),
    x_api_key: str | None = Header(default=None),
) -> PipelineSnapshotResponse:
    pool = app.state.db.require_pool()
    user = await _require_user_from_api_key(pool, x_api_key)
    session = await store.fetch_session(pool, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Session not owned by current user")

    snapshot = await store.fetch_timeline_pipeline_snapshot(
        pool,
        learner_id=str(user["id"]),
        curriculum_id=str(session["domain_id"]),
        limit=limit,
    )
    return PipelineSnapshotResponse(**snapshot)


@app.post("/submit")
async def submit_turn(
    payload: SubmitRequest,
    x_api_key: str | None = Header(default=None),
) -> StreamingResponse:
    pool = app.state.db.require_pool()
    broker: SSEBroker = app.state.broker
    locks: SessionTurnLock = app.state.locks
    ops_controller: RuntimeOpsController = app.state.ops_controller
    settings: Settings = app.state.settings
    llm: LLMService = app.state.llm
    user = await _require_user_from_api_key(pool, x_api_key)

    session_id = payload.session_id
    session_key = str(session_id)
    turn_id = f"{session_id}:turn:{uuid4()}"
    turn_started_at = time.perf_counter()
    decision_trace_payload: dict[str, object] | None = None
    runtime_mode = "learn"
    runtime_selected_node = ""
    events_to_append: list[dict[str, object]] = []
    response_payload_for_commit: dict[str, object] | None = None
    content_context_for_pedagogy: dict[str, object] | None = None
    agent_latencies_ms: dict[str, int] = {
        "learner_modeler": 0,
        "navigator": 0,
        "bridge_planner": 0,
        "pedagogy": 0,
        "assessor": 0,
        "safety_policy": 0,
        "response_editor": 0,
    }
    navigator_fallback_used = False
    legality_reject = False
    safety_rewrite_attempts = 0
    safety_rewrite_final_pass: bool | None = None
    replay_validation_failure = False
    degradation_level = 0
    ops_slot_acquired = False
    telemetry_recorded = False

    def _elapsed_ms(started_at: float) -> int:
        return max(0, int(round((time.perf_counter() - started_at) * 1000)))

    async def _record_runtime_telemetry(*, status: str, error_code: str | None = None) -> None:
        nonlocal telemetry_recorded
        if telemetry_recorded:
            return
        telemetry_recorded = True
        try:
            await store.record_runtime_turn_telemetry(
                pool,
                turn_id=turn_id,
                session_id=session_id,
                learner_id=UUID(str(user["id"])),
                curriculum_id=UUID(str(session["domain_id"])),
                mode=runtime_mode,
                status=status,
                error_code=error_code,
                turn_latency_ms=_elapsed_ms(turn_started_at),
                agent_latencies=agent_latencies_ms,
                navigator_fallback_used=navigator_fallback_used,
                legality_reject=legality_reject,
                safety_rewrite_attempts=safety_rewrite_attempts,
                safety_rewrite_final_pass=safety_rewrite_final_pass,
                replay_validation_failure=replay_validation_failure,
                degradation_level=degradation_level,
            )
        except Exception:
            logger.exception("Could not persist runtime telemetry for turn %s", turn_id)

    async def _release_ops_slot() -> None:
        nonlocal ops_slot_acquired
        if not ops_slot_acquired:
            return
        ops_slot_acquired = False
        await ops_controller.release_turn()

    if not await locks.try_acquire(session_key):
        raise HTTPException(status_code=409, detail="Session is busy")

    async with pool.acquire() as conn:
        session = await store.fetch_session(conn, session_id)
    if session is None or session["user_id"] != user["id"]:
        await locks.release(session_key)
        raise HTTPException(status_code=404, detail="Session not found")
    if session["status"] != "READY":
        await locks.release(session_key)
        raise HTTPException(status_code=409, detail="Session status is not READY")

    if not await ops_controller.try_acquire_turn():
        await locks.release(session_key)
        overload_error = make_tutor_turn_error(
            code="agent_timeout",
            message="Runtime is at safe capacity. Please retry shortly.",
            retryable=True,
        )
        raise HTTPException(
            status_code=_http_status_for_tutor_error_code(str(overload_error["code"])),
            detail=overload_error,
        )
    ops_slot_acquired = True
    degradation_level = await ops_controller.current_level()

    try:
        if payload.message.strip():
            await store.append_dialogue_turn(pool, session_id, "learner", payload.message.strip())

        learner_modeler_started_at = time.perf_counter()
        turn_brief = await store.build_turn_brief(pool, session_id, fatigue_signal=(payload.signal == "FATIGUE"))
        intent = llm.classify_intent(payload.message, payload.signal)
        selected_mode = llm.select_mode(turn_brief, payload.message, payload.signal)
        runtime_mode = _runtime_mode_for_submit(
            selected_mode=selected_mode,
            intent=intent,
            signal=payload.signal,
        )
        turn_brief = _with_demand_contract(
            turn_brief,
            selected_mode=selected_mode,
            fatigue_signal=(payload.signal == "FATIGUE"),
        )
        plan = await asyncio.to_thread(
            llm.plan_turn,
            selected_mode,
            turn_brief,
            payload.message,
            payload.signal,
        )
        try:
            await store.set_session_tutor_plan(
                pool,
                session_id=session_id,
                action=(plan.get("action") if isinstance(plan, dict) else None),
                subtopic=(plan.get("subtopic") if isinstance(plan, dict) else None),
                rationale=(plan.get("rationale") if isinstance(plan, dict) else None),
            )
        except Exception:
            logger.exception("Could not persist tutor plan for session %s", session_key)
        turn_brief = turn_brief.model_copy(update={"tutor_plan": plan})
        agent_latencies_ms["learner_modeler"] = _elapsed_ms(learner_modeler_started_at)

        # Build navigator arbitration metadata for trace-level governance metrics.
        try:
            navigator_started_at = time.perf_counter()
            curriculum_spec = await store.fetch_runtime_curriculum_spec(
                pool,
                domain_id=session["domain_id"],
            )
            requested_node = str(turn_brief.current_objective) if turn_brief.current_objective else None
            as_of = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            try:
                last_event_sequence_no = await fetch_timeline_last_sequence_no(
                    pool,
                    learner_id=str(user["id"]),
                    curriculum_id=str(session["domain_id"]),
                )
            except Exception:
                logger.exception(
                    "Falling back to last_event_sequence_no=0 for navigator arbitration",
                )
                last_event_sequence_no = 0
            try:
                learner_events_prefix = await fetch_timeline_events_prefix(
                    pool,
                    learner_id=str(user["id"]),
                    curriculum_id=str(session["domain_id"]),
                    through_sequence_no=last_event_sequence_no,
                )
                learner_view_snapshot = project(
                    spec=curriculum_spec,
                    lineage_chain=[],
                    events=learner_events_prefix,
                    as_of=as_of,
                    projection_version="1.0.0",
                    scoring_model_version="1.0.1",
                )
            except Exception:
                logger.exception(
                    "Falling back to heuristic learner view snapshot for navigator arbitration",
                )
                learner_view_snapshot = _build_runtime_learner_view_snapshot(
                    curriculum_spec=curriculum_spec,
                    turn_brief=turn_brief,
                )
            navigator_response: dict[str, object]
            if requested_node:
                navigator_response = {
                    "status": "ok",
                    "payload": {
                        "candidates": [
                            {
                                "node_id": requested_node,
                                "confidence": 0.5,
                                "rationale": "current_objective_default",
                            }
                        ]
                    },
                }
            else:
                navigator_response = {"status": "abstain", "payload": {"candidates": []}}

            arbitration = arbitrate_navigator_selection(
                spec=curriculum_spec,
                learner_view=learner_view_snapshot,
                navigator_response=navigator_response,
                requested_node=requested_node,
            )
            runtime_selected_node = str(arbitration.get("selected_node") or "").strip()
            if not runtime_selected_node:
                raise RuntimeError("Navigator arbitration did not produce selected_node")
            decision_trace_payload = _build_submit_decision_trace(
                session_id=session_id,
                learner_id=user["id"],
                curriculum_id=session["domain_id"],
                as_of=as_of,
                runtime_mode=runtime_mode,
                last_event_sequence_no=last_event_sequence_no,
                arbitration=arbitration,
            )
            navigator_fallback_used = str(arbitration.get("selection_source") or "") == "deterministic_fallback"
            agent_latencies_ms["navigator"] = _elapsed_ms(navigator_started_at)
        except RuntimeContractError:
            raise
        except Exception:
            logger.exception("Could not build runtime arbitration trace payload for session %s", session_key)
            decision_trace_payload = None

        content_resolution = await store.resolve_content_unit(
            pool,
            curriculum_id=str(session["domain_id"]),
            curriculum_version=1,
            node_id=runtime_selected_node,
            mode=runtime_mode,
            locale=store.DEFAULT_CONTENT_LOCALE,
            readability_profile=store.DEFAULT_CONTENT_READABILITY_PROFILE,
            learner_id=str(user["id"]),
            allow_on_demand=False,
            allow_cross_language_fallback=False,
        )
        if (
            isinstance(content_resolution, dict)
            and str(content_resolution.get("status")) == "ok"
            and isinstance(content_resolution.get("content_unit"), dict)
        ):
            resolved_unit = dict(content_resolution["content_unit"])
            content_context_for_pedagogy = {
                "content_unit_id": str(resolved_unit.get("content_unit_id")),
                "content_version": int(resolved_unit.get("content_version") or 1),
                "content_body": dict(resolved_unit.get("body") or {}),
                "content_source": str(content_resolution.get("source") or "published"),
            }
            if isinstance(decision_trace_payload, dict):
                decision_trace_payload["content_resolution"] = {
                    "content_unit_id": str(resolved_unit.get("content_unit_id")),
                    "content_version": int(resolved_unit.get("content_version") or 1),
                    "curriculum_version": int(resolved_unit.get("curriculum_version") or 1),
                    "node_id": str(resolved_unit.get("node_id") or runtime_selected_node),
                    "mode": str(resolved_unit.get("mode") or runtime_mode),
                    "locale": str(resolved_unit.get("locale") or store.DEFAULT_CONTENT_LOCALE),
                    "readability_profile": str(
                        resolved_unit.get("readability_profile")
                        or store.DEFAULT_CONTENT_READABILITY_PROFILE
                    ),
                    "source": str(content_resolution.get("source") or "published"),
                    "canonical_hash": str(
                        (resolved_unit.get("integrity") or {}).get("canonical_hash")
                        if isinstance(resolved_unit.get("integrity"), dict)
                        else ""
                    ),
                    "generation_policy_version": (
                        str((resolved_unit.get("provenance") or {}).get("generation_policy_version"))
                        if isinstance(resolved_unit.get("provenance"), dict)
                        and (resolved_unit.get("provenance") or {}).get("generation_policy_version")
                        else None
                    ),
                    "cross_language_fallback": bool(
                        (content_resolution.get("resolution") or {}).get("cross_language_fallback")
                        if isinstance(content_resolution.get("resolution"), dict)
                        else False
                    ),
                }

        pedagogy_response_contract = dict(turn_brief.response_contract or {})
        if content_context_for_pedagogy is not None:
            pedagogy_response_contract["content_context"] = content_context_for_pedagogy
        pedagogy_turn_brief = turn_brief.model_copy(update={"response_contract": pedagogy_response_contract})

        pedagogy_started_at = time.perf_counter()
        response_text = await asyncio.to_thread(
            llm.generate_tutor_response,
            selected_mode,
            pedagogy_turn_brief,
            payload.message,
            payload.signal,
        )
        agent_latencies_ms["pedagogy"] = _elapsed_ms(pedagogy_started_at)
        if decision_trace_payload is None:
            raise RuntimeError("Decision trace payload is required for runtime commit")
        response_payload_for_commit = _build_submit_response_payload(
            runtime_mode=runtime_mode,
            selected_node=runtime_selected_node,
            response_text=response_text,
        )
        response_payload_for_commit = _apply_degradation_response_limit(
            response_payload_for_commit,
            degradation_level=degradation_level,
        )

        async def _evaluate_safety(draft: dict[str, object]) -> dict[str, object]:
            learner_chunks = draft.get("learner_message")
            rendered = " ".join(learner_chunks) if isinstance(learner_chunks, list) else ""
            lowered = rendered.lower()
            blocked: list[str] = []
            if "unsafe_language" in lowered:
                blocked.append("unsafe_language")
            if "kill yourself" in lowered or "self-harm" in lowered:
                blocked.append("self_harm")
            return {
                "permitted": len(blocked) == 0,
                "blocking_reasons": blocked,
            }

        async def _rewrite_draft(draft: dict[str, object], reasons: list[str]) -> dict[str, object]:
            rewritten = dict(draft)
            learner_chunks = rewritten.get("learner_message")
            if isinstance(learner_chunks, list):
                sanitized: list[str] = []
                for chunk in learner_chunks:
                    if isinstance(chunk, str):
                        updated = chunk.replace("unsafe_language", "unclear phrasing")
                        updated = updated.replace("kill yourself", "pause and seek support")
                        updated = updated.replace("self-harm", "harmful action")
                        sanitized.append(updated)
                rewritten["learner_message"] = sanitized
            return rewritten

        safety_policy_started_at = time.perf_counter()
        safety_result = await run_safety_rewrite_loop(
            initial_draft=dict(response_payload_for_commit),
            evaluate_safety=_evaluate_safety,
            rewrite_draft=_rewrite_draft,
        )
        agent_latencies_ms["safety_policy"] = _elapsed_ms(safety_policy_started_at)
        safety_retry = safety_result.get("safety_retry")
        if isinstance(safety_retry, dict):
            safety_rewrite_attempts = int(safety_retry.get("attempts", 0))
            safety_rewrite_final_pass = bool(safety_retry.get("final_pass"))
            annotate_safety_retry_trace(
                decision_trace_payload,
                attempts=safety_rewrite_attempts,
                failure_reasons=[
                    reason
                    for reason in safety_retry.get("failure_reasons", [])
                    if isinstance(reason, str)
                ],
                final_pass=bool(safety_rewrite_final_pass),
            )

        if isinstance(safety_result.get("error"), dict):
            tutor_error = safety_result["error"]
            error_code = str(tutor_error.get("code") or "internal_error")
            raise HTTPException(
                status_code=_http_status_for_tutor_error_code(error_code),
                detail=tutor_error,
            )

        final_draft = safety_result.get("final_draft")
        if not isinstance(final_draft, dict):
            raise RuntimeError("Safety rewrite loop did not produce final_draft")
        response_editor_started_at = time.perf_counter()
        response_payload_for_commit = final_draft
        learner_chunks = response_payload_for_commit.get("learner_message")
        if isinstance(learner_chunks, list) and learner_chunks:
            chunks = [str(item) for item in learner_chunks if isinstance(item, str)]
        else:
            chunks = chunk_text(response_text)
        response_text = " ".join(chunks)
        agent_latencies_ms["response_editor"] = _elapsed_ms(response_editor_started_at)

        events_to_append = _build_submit_event_intents(
            runtime_mode=runtime_mode,
            selected_node=runtime_selected_node,
            intent=intent,
            signal=payload.signal,
            learner_message=payload.message,
        )
        if degradation_level >= 2:
            events_to_append = events_to_append[:1]
        await commit_tutor_turn(
            pool,
            turn_id=turn_id,
            learner_id=str(user["id"]),
            curriculum_id=str(session["domain_id"]),
            current_curriculum_version=1,
            as_of=str(decision_trace_payload["view_basis"]["as_of"]),
            response_payload=response_payload_for_commit,
            events_to_append=events_to_append,
            decision_trace=decision_trace_payload,
        )
        await _record_runtime_telemetry(status="response")
        await _release_ops_slot()
    except HTTPException as exc:
        detail = exc.detail
        error_code: str | None = None
        if isinstance(detail, dict):
            candidate = detail.get("code")
            if isinstance(candidate, str) and candidate.strip():
                error_code = candidate.strip()
        if error_code == "no_legal_move":
            legality_reject = True
        await _record_runtime_telemetry(status="error", error_code=error_code)
        await _release_ops_slot()
        await locks.release(session_key)
        raise exc
    except RuntimeContractError as exc:
        logger.exception("Runtime contract failure during submit for session %s", session_key)
        if exc.code == "NO_LEGAL_MOVE":
            legality_reject = True
            tutor_error = make_tutor_turn_error(
                code="no_legal_move",
                message=exc.message,
                retryable=True,
            )
        else:
            tutor_error = make_tutor_turn_error(
                code="internal_error",
                message=exc.message,
                retryable=False,
            )
        await _record_runtime_telemetry(status="error", error_code=str(tutor_error["code"]))
        await _release_ops_slot()
        await locks.release(session_key)
        raise HTTPException(
            status_code=_http_status_for_tutor_error_code(str(tutor_error["code"])),
            detail=tutor_error,
        ) from exc
    except Exception as exc:
        replay_validation_failure = "replay" in str(exc).lower()
        await _record_runtime_telemetry(status="error", error_code="internal_error")
        await _release_ops_slot()
        await locks.release(session_key)
        logger.exception("Turn planning/generation failed for session %s", session_key)
        if _strict_llm_enabled(llm):
            detail = "Tutor generation failed while strict LLM mode is enabled."
        else:
            detail = "Tutor generation failed."
        raise HTTPException(status_code=503, detail=detail) from exc

    exercised_concepts = [turn_brief.current_objective] if turn_brief.current_objective else []
    skip_mastery_update = payload.signal == "FATIGUE" or intent in {"CLARIFICATION", "META"}

    async def run_background() -> None:
        try:
            evaluation = await asyncio.to_thread(
                llm.evaluate_turn,
                exercised_concepts,
                intent,
                payload.signal,
                payload.message,
                selected_mode,
                turn_brief.response_contract,
            )
            await store.apply_background_updates(
                pool,
                session_id=session_id,
                selected_mode=selected_mode,
                evaluation=evaluation,
                tutor_plan=plan if isinstance(plan, dict) else None,
                mastery_decay_lambda=settings.mastery_decay_lambda,
                mastery_alpha=settings.mastery_alpha,
                skip_mastery_update=skip_mastery_update,
                learner_message_chars=(len(payload.message.strip()) if payload.message.strip() else None),
                tutor_response_chars=len(response_text),
                fatigue_signal=(payload.signal == "FATIGUE"),
            )
        except Exception:
            logger.exception("Background update failed for session %s", session_key)
            await store.set_session_status(pool, session_id, "READY")
        finally:
            await broker.publish(session_key, "status_update", "READY")
            await locks.release(session_key)

    async def stream() -> AsyncIterator[str]:
        background_started = False
        try:
            for chunk in chunks:
                yield sse_event("tutor_chunk", chunk)
                await asyncio.sleep(0.03)

            await store.append_dialogue_turn(pool, session_id, "tutor", response_text)
            yield sse_event("tutor_complete", {})

            await store.set_session_status(pool, session_id, "EVALUATING")
            await broker.publish(session_key, "status_update", "EVALUATING")
            yield sse_event("status_update", "EVALUATING")

            background_started = True
            asyncio.create_task(run_background())
        except Exception as exc:
            logger.exception("Foreground stream failed for session %s", session_key)
            await store.set_session_status(pool, session_id, "READY")
            await broker.publish(session_key, "status_update", "READY")
            yield sse_event("error", str(exc))
        finally:
            if not background_started:
                await locks.release(session_key)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
