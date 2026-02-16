from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from contextlib import asynccontextmanager
from typing import AsyncIterator
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings, load_settings
from app.db import Database
from app.engine import build_demand_contract, chunk_text
from app.llm import LLMService, build_llm_service
from app.lock import SessionTurnLock
from app.schemas import (
    AdminHealthResponse,
    AuthUserResponse,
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
    SessionStateResponse,
    SubjectsResponse,
    SubmitRequest,
    TurnMetricsResponse,
    UpdateLearnerProfileRequest,
    UpdateSubjectContextRequest,
    UpdateSubjectContextResponse,
    WritingTarget,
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
        return None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    database = Database(settings.database_url)
    await database.connect()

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
    )
    app.state.locks = SessionTurnLock()
    app.state.broker = SSEBroker()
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
    tutor_message = await _ensure_bootstrap_tutor_message(pool, llm, values["session_id"])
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


@app.post("/submit")
async def submit_turn(
    payload: SubmitRequest,
    x_api_key: str | None = Header(default=None),
) -> StreamingResponse:
    pool = app.state.db.require_pool()
    broker: SSEBroker = app.state.broker
    locks: SessionTurnLock = app.state.locks
    settings: Settings = app.state.settings
    llm: LLMService = app.state.llm
    user = await _require_user_from_api_key(pool, x_api_key)

    session_id = payload.session_id
    session_key = str(session_id)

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

    if payload.message.strip():
        await store.append_dialogue_turn(pool, session_id, "learner", payload.message.strip())

    turn_brief = await store.build_turn_brief(pool, session_id, fatigue_signal=(payload.signal == "FATIGUE"))
    intent = llm.classify_intent(payload.message, payload.signal)
    selected_mode = llm.select_mode(turn_brief, payload.message, payload.signal)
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
    response_text = await asyncio.to_thread(
        llm.generate_tutor_response,
        selected_mode,
        turn_brief,
        payload.message,
        payload.signal,
    )
    chunks = chunk_text(response_text)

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
