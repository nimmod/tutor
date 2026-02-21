from __future__ import annotations

import asyncio
import hashlib
import json
import os
import ssl
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

import asyncpg
import certifi
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

import app.main as main
from app import store
from app.canonical_replay import replay_trace
from app.canonical_runtime import commit_tutor_turn
from app.main import app
from app.schemas import EvaluationResult
from app.timeline_store import append_timeline_trace

pytestmark = pytest.mark.integration

LIVE_MAX_TURNS_TO_PROGRESSION = int(os.getenv("LIVE_MAX_TURNS_TO_PROGRESSION", "18"))
LIVE_MAX_SUBMIT_LATENCY_MS = int(os.getenv("LIVE_MAX_SUBMIT_LATENCY_MS", "8000"))
LIVE_MAX_LEARNER_CALL_LATENCY_MS = int(os.getenv("LIVE_MAX_LEARNER_CALL_LATENCY_MS", "12000"))
LIVE_CANARY_TURNS = int(os.getenv("LIVE_CANARY_TURNS", "25"))
LIVE_CANARY_REPLAY_EVERY = int(os.getenv("LIVE_CANARY_REPLAY_EVERY", "5"))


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
              runtime_turn_telemetry,
              migration_artifacts,
              learner_turn_responses,
              learner_traces,
              learner_events,
              learner_timeline_counters,
              learner_timelines,
              learning_content_generation_runs,
              learning_content_validation_runs,
              learning_content_units,
              subject_user_context,
              learner_subject_progress,
              subject_seed_edges,
              subject_seed_concepts,
              subject_catalog,
              dialogue_turns,
              retrieval_queue,
              attempts,
              session_state,
              learner_state,
              concept_edges,
              concepts,
              tracks,
              domains,
              users
            RESTART IDENTITY CASCADE
            """
        )
        # Reseed static catalog rows (subjects + seed concepts/edges) after cleanup.
        await conn.execute(schema_sql)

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


def _submit_stream_timed(test_client: TestClient, payload: dict) -> tuple[str, int]:
    started = time.perf_counter()
    body = _submit_stream(test_client, payload)
    elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
    return body, elapsed_ms


def _extract_tutor_text_from_stream(stream_body: str) -> str:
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


def _write_live_test_report(test_name: str, payload: dict[str, object]) -> None:
    report_path = Path(os.getenv("LIVE_TEST_REPORT_PATH", "test_artifacts/live_llm_report.jsonl"))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "test": test_name,
        "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        **payload,
    }
    with report_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def _fetch_pipeline_snapshot(test_client: TestClient, session_id: str) -> dict[str, object]:
    response = test_client.get(
        f"/session/{session_id}/pipeline?limit=50",
        headers={"x-api-key": _api_key(test_client)},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload.get("timeline_exists") is True
    return payload


def _latest_trace_payload(snapshot: dict[str, object]) -> dict[str, object]:
    traces = snapshot.get("traces")
    assert isinstance(traces, list) and traces
    latest = traces[0]
    assert isinstance(latest, dict)
    payload = latest.get("payload")
    assert isinstance(payload, dict)
    return payload


def _latest_response_payload(snapshot: dict[str, object]) -> dict[str, object]:
    latest_response = snapshot.get("latest_response")
    assert isinstance(latest_response, dict)
    payload = latest_response.get("payload")
    assert isinstance(payload, dict)
    return payload


def _assert_pipeline_contract(snapshot: dict[str, object]) -> None:
    response_payload = _latest_response_payload(snapshot)
    assert isinstance(response_payload.get("mode"), str)
    assert isinstance(response_payload.get("selected_node"), str)
    options = response_payload.get("options")
    assert isinstance(options, list) and options
    explicit_next_action = response_payload.get("explicit_next_action")
    assert isinstance(explicit_next_action, str)
    assert explicit_next_action in options

    trace = _latest_trace_payload(snapshot)
    basis = trace.get("view_basis")
    assert isinstance(basis, dict)
    assert isinstance(basis.get("as_of"), str) and basis["as_of"]
    assert isinstance(basis.get("last_event_sequence_no"), int)
    navigator_ext = (
        trace.get("resolution", {})
        .get("extensions", {})
        .get("navigator", {})
    )
    assert isinstance(navigator_ext, dict)
    assert navigator_ext.get("selection_source") in {"agent", "deterministic_fallback"}


def _assert_trace_replay_readiness(snapshot: dict[str, object]) -> dict[str, object]:
    trace_payload = _latest_trace_payload(snapshot)
    assert isinstance(trace_payload.get("projection_version"), str)
    projection_components = trace_payload.get("projection_components")
    assert isinstance(projection_components, dict)
    assert isinstance(projection_components.get("scoring_model_version"), str)

    basis = trace_payload.get("view_basis")
    assert isinstance(basis, dict)
    assert isinstance(basis.get("curriculum_version"), int)
    assert isinstance(basis.get("last_event_sequence_no"), int)
    assert isinstance(basis.get("as_of"), str) and basis.get("as_of")

    validation = trace_payload.get("validation")
    assert isinstance(validation, dict)
    assert isinstance(validation.get("target_node"), str)
    assert isinstance(validation.get("permitted"), bool)

    navigator_ext = (
        trace_payload.get("resolution", {})
        .get("extensions", {})
        .get("navigator", {})
    )
    assert isinstance(navigator_ext, dict)
    assert navigator_ext.get("selection_source") in {"agent", "deterministic_fallback"}
    legal_candidates = navigator_ext.get("legal_candidates")
    assert isinstance(legal_candidates, list)
    deterministic_ranked = navigator_ext.get("deterministic_ranked_candidates")
    assert isinstance(deterministic_ranked, list)
    if deterministic_ranked:
        first_item = deterministic_ranked[0]
        assert isinstance(first_item, dict)
        assert isinstance(first_item.get("node_id"), str)
        assert isinstance(first_item.get("score"), (int, float))

    return {
        "selection_source": navigator_ext.get("selection_source"),
        "legal_candidate_count": len(legal_candidates),
        "deterministic_ranked_count": len(deterministic_ranked),
        "basis_last_event_sequence_no": basis.get("last_event_sequence_no"),
    }


def _events_for_replay(snapshot: dict[str, object]) -> list[dict[str, object]]:
    items = snapshot.get("events")
    assert isinstance(items, list)
    out: list[dict[str, object]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        payload = item.get("payload")
        event = dict(payload) if isinstance(payload, dict) else {}
        sequence_no = item.get("sequence_no")
        if not isinstance(event.get("sequence_no"), int) and isinstance(sequence_no, int):
            event["sequence_no"] = sequence_no
        event_id = item.get("event_id")
        if not isinstance(event.get("event_id"), str) and isinstance(event_id, str):
            event["event_id"] = event_id
        out.append(event)
    return out


def _run_strict_replay(snapshot: dict[str, object], *, domain_id: str):
    database_url = os.getenv("DATABASE_URL", "").strip()
    assert database_url, "DATABASE_URL is required for strict replay execution"
    decision_trace = _latest_trace_payload(snapshot)
    events = _events_for_replay(snapshot)
    assert events, "strict replay requires at least one event in pipeline snapshot"

    async def _load_spec() -> dict[str, object]:
        pool = await asyncpg.create_pool(dsn=database_url, min_size=1, max_size=1)
        try:
            return await store.fetch_runtime_curriculum_spec(pool, domain_id=UUID(str(domain_id)))
        finally:
            await pool.close()

    spec = asyncio.run(_load_spec())
    return replay_trace(
        spec=spec,
        lineage_chain=[],
        events=events,
        decision_trace=decision_trace,
        mode="strict",
    )


def _targeted_success_message(target_length: str | None) -> str:
    normalized = (target_length or "").lower()
    if "1 sentence" in normalized:
        return (
            "I explain inference as linking observable clues to a justified conclusion, "
            "and I support it by showing how repeated patterns, context limits, and clear "
            "reasoning standards reduce guesswork while still allowing uncertainty to be stated explicitly."
        )
    if "4-6" in normalized:
        return (
            "Inference begins with concrete clues and a clear claim. "
            "I connect each clue to the claim with explicit reasoning so assumptions are visible. "
            "I check boundary cases to avoid overgeneralizing beyond the evidence. "
            "I conclude by stating both confidence and uncertainty so the result remains honest."
        )
    if "8-12" in normalized:
        return (
            "Inference begins by collecting concrete clues from the situation. "
            "I then state a claim that those clues are supposed to support. "
            "Each clue is linked to the claim through an explicit step so hidden assumptions are visible. "
            "I compare alternative explanations and remove the weaker ones using evidence fit. "
            "I test boundary cases to see where the claim might fail. "
            "I revise wording so the claim matches only what the evidence can support. "
            "I state confidence with a reasoned level rather than absolute certainty. "
            "I end by naming one uncertainty that still needs more evidence."
        )
    # Default to a 2-3 sentence shape (the common non-diagnostic target).
    return (
        "Inference means moving from clues to a justified conclusion while showing each reasoning step. "
        "I make the support explicit by tying each clue to the claim and checking an alternative explanation before deciding."
    )


def _live_tests_enabled() -> bool:
    return (os.getenv("RUN_LIVE_LEARNER_TESTS") or "").strip().lower() in {"1", "true", "yes", "on"}


def _live_canary_enabled() -> bool:
    return (os.getenv("RUN_LIVE_LEARNER_CANARY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _sentence_band(target_length: str | None) -> tuple[int, int]:
    value = (target_length or "").lower()
    if "1 sentence" in value:
        return (1, 1)
    if "2-3" in value:
        return (2, 3)
    if "4-6" in value:
        return (4, 6)
    if "8-12" in value:
        return (8, 12)
    return (2, 3)


def _split_sentences(text: str) -> list[str]:
    cleaned = " ".join(str(text or "").replace("\n", " ").split()).strip()
    if not cleaned:
        return []
    normalized = cleaned.replace("?", ".").replace("!", ".")
    parts = [part.strip() for part in normalized.split(".") if part.strip()]
    return parts


def _coerce_live_text_to_success_shape(text: str, *, target_length: str | None, objective_name: str | None) -> str:
    objective = (objective_name or "the concept").strip() or "the concept"
    min_sent, _ = _sentence_band(target_length)
    target_sent = min_sent

    sentences = _split_sentences(text)
    if not sentences:
        sentences = [f"I understand {objective} as a structured reasoning process."]

    while len(sentences) < target_sent:
        sentences.append(
            f"I support this by linking evidence to claims and checking boundaries in {objective}."
        )
    sentences = sentences[:target_sent]

    candidate = ". ".join(sentences).strip()
    if candidate and not candidate.endswith("."):
        candidate += "."

    # Deterministically force SUCCESS threshold in stub rubric (>=30 words) while
    # staying within the requested sentence band.
    words = [token for token in candidate.replace("\n", " ").split(" ") if token]
    if len(words) < 30:
        padding = (
            f" In practice, I verify assumptions, compare alternatives, test limits, "
            f"and explain uncertainty so the conclusion about {objective} remains justified."
        )
        if candidate.endswith("."):
            candidate = candidate[:-1] + padding + "."
        else:
            candidate += padding

    return candidate


def _live_learner_message_for_success(
    *,
    tutor_message: str,
    target_length: str | None,
    objective_name: str | None,
) -> tuple[str, int]:
    api_key = (os.getenv("LIVE_LEARNER_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("LIVE_LEARNER_OPENAI_API_KEY (or OPENAI_API_KEY) is required for llm_live integration tests")

    base_url = (os.getenv("LIVE_LEARNER_OPENAI_BASE_URL") or "https://api.openai.com/v1").strip()
    model = (os.getenv("LIVE_LEARNER_OPENAI_MODEL") or "gpt-4.1-mini").strip()
    timeout_seconds = float(os.getenv("LIVE_LEARNER_OPENAI_TIMEOUT_SECONDS", "20"))
    min_sent, max_sent = _sentence_band(target_length)
    objective = objective_name or "this concept"

    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are impersonating a diligent human learner in a tutoring chat. "
                    "Respond directly to the tutor. No markdown. No lists. No question."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Tutor message:\n{tutor_message}\n\n"
                    f"Write a learner reply about {objective} in {min_sent}-{max_sent} sentences."
                ),
            },
        ],
        "temperature": 0.0,
    }
    request = Request(
        urljoin(base_url.rstrip("/") + "/", "chat/completions"),
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    ssl_context = ssl.create_default_context(cafile=certifi.where())
    started = time.perf_counter()
    try:
        with urlopen(request, timeout=timeout_seconds, context=ssl_context) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        raise RuntimeError(f"Live learner request failed: HTTP {exc.code}") from None
    except URLError as exc:
        raise RuntimeError(f"Live learner request failed: {exc.reason}") from None

    envelope = json.loads(body)
    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("Live learner response missing choices")
    content = choices[0].get("message", {}).get("content")
    if isinstance(content, list):
        raw = "".join(
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        ).strip()
    else:
        raw = str(content or "").strip()
    if not raw:
        raise RuntimeError("Live learner returned empty content")
    elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
    return _coerce_live_text_to_success_shape(raw, target_length=target_length, objective_name=objective_name), elapsed_ms


def _live_learner_fatigue_message(*, tutor_message: str) -> tuple[str, int]:
    api_key = (os.getenv("LIVE_LEARNER_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("LIVE_LEARNER_OPENAI_API_KEY (or OPENAI_API_KEY) is required for llm_live integration tests")

    base_url = (os.getenv("LIVE_LEARNER_OPENAI_BASE_URL") or "https://api.openai.com/v1").strip()
    model = (os.getenv("LIVE_LEARNER_OPENAI_MODEL") or "gpt-4.1-mini").strip()
    timeout_seconds = float(os.getenv("LIVE_LEARNER_OPENAI_TIMEOUT_SECONDS", "20"))
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are impersonating a tired human learner in a tutoring chat. "
                    "Reply in one short sentence saying you are fatigued but still engaged."
                ),
            },
            {"role": "user", "content": f"Tutor message:\n{tutor_message}\n\nWrite learner reply."},
        ],
        "temperature": 0.0,
    }
    request = Request(
        urljoin(base_url.rstrip("/") + "/", "chat/completions"),
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    ssl_context = ssl.create_default_context(cafile=certifi.where())
    started = time.perf_counter()
    try:
        with urlopen(request, timeout=timeout_seconds, context=ssl_context) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        raise RuntimeError(f"Live learner request failed: HTTP {exc.code}") from None
    except URLError as exc:
        raise RuntimeError(f"Live learner request failed: {exc.reason}") from None

    envelope = json.loads(body)
    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("Live learner response missing choices")
    content = choices[0].get("message", {}).get("content")
    text = str(content or "").strip() if not isinstance(content, list) else "".join(
        item.get("text", "")
        for item in content
        if isinstance(item, dict) and isinstance(item.get("text"), str)
    ).strip()
    elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
    return (text or "I am getting tired, but I still want one small step."), elapsed_ms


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
    assert "Expected resp" in stream_body

    updated = _wait_ready(client, session_id)
    assert updated["version"] > initial["version"]
    assert updated["objective_mastery"] > initial["objective_mastery"]


def test_e2e_submit_switches_out_of_diagnostic_and_into_runtime_practice_mode(client: TestClient) -> None:
    _register_user(client)
    bootstrap = client.post(
        "/session/bootstrap",
        headers={"x-api-key": _api_key(client)},
        json={"subject": "Foundational Buddhist concepts"},
    )
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]

    state = client.get(
        f"/session/{session_id}/state",
        headers={"x-api-key": _api_key(client)},
    ).json()
    assert state["active_mode"] == "DIAGNOSTIC"

    # Three stable successful diagnostic turns should trigger diagnostic exit.
    for _ in range(3):
        _submit_stream(
            client,
            {
                "session_id": session_id,
                "message": _targeted_success_message("1 sentence"),
            },
        )
        state = _wait_ready(client, session_id)

    assert state["active_mode"] == "CONCEPTUAL"

    # Next turn should be selected by stub mode policy and persisted on session state.
    _submit_stream(
        client,
        {
            "session_id": session_id,
            "message": _targeted_success_message(state.get("writing_target", {}).get("target_length")),
        },
    )
    after = _wait_ready(client, session_id)
    assert after["active_mode"] == "FACTUAL"


def test_submit_persists_selected_internal_modes(client: TestClient) -> None:
    _register_user(client)
    headers = {"x-api-key": _api_key(client)}

    bootstrap = client.post(
        "/session/bootstrap",
        headers=headers,
        json={"subject": "Foundational Buddhist concepts"},
    )
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]

    # Exit diagnostic first so subsequent selected_mode values are persisted directly.
    for _ in range(3):
        _submit_stream(
            client,
            {
                "session_id": session_id,
                "message": _targeted_success_message("1 sentence"),
            },
        )
        _wait_ready(client, session_id)

    class _ForcedModeLLM:
        def __init__(self, forced_mode: str) -> None:
            self._mode = forced_mode

        def classify_intent(self, _message: str, _signal: str | None) -> str:
            return "SUBMIT_ANSWER"

        def select_mode(self, _turn_brief, _message: str, _signal: str | None) -> str:
            return self._mode

        def plan_turn(self, _mode: str, _turn_brief, _message: str, _signal: str | None):
            return {"action": "ASK_EXAMPLE", "subtopic": None, "rationale": f"forced_mode={self._mode}"}

        def generate_tutor_response(self, mode: str, _turn_brief, _message: str, _signal: str | None) -> str:
            return f"Mode {mode} response."

        def evaluate_turn(
            self,
            exercised_concepts: list[UUID],
            _intent: str,
            _signal: str | None,
            _message: str,
            _mode: str,
            _response_contract: dict | None = None,
        ) -> EvaluationResult:
            return EvaluationResult(
                concepts_exercised=exercised_concepts,
                outcome="PARTIAL",
                error_type=None,
                suggested_next_action="RETEACH",
                correctness_score=0.6,
                format_adherence_score=0.7,
                completeness_score=0.6,
                structure_score=0.6,
                reasoning_clarity_score=0.6,
                evidence_use_score=0.4,
                confidence_score=0.6,
                low_stamina_guardrail=False,
                downshift_recommended=False,
                scored_at=datetime.now(UTC),
            )

    modes_to_force = [
        "FACTUAL",
        "CONCEPTUAL",
        "FORMAL_REASONING",
        "EXPRESSION",
        "COLLABORATIVE",
        "ADVERSARIAL",
        "DIAGNOSTIC",
    ]

    original_llm = app.state.llm
    try:
        for forced_mode in modes_to_force:
            app.state.llm = _ForcedModeLLM(forced_mode)
            _submit_stream(
                client,
                {
                    "session_id": session_id,
                    "message": _targeted_success_message("2-3 sentences"),
                },
            )
            state = _wait_ready(client, session_id)
            assert state["active_mode"] == forced_mode
    finally:
        app.state.llm = original_llm


def test_e2e_submit_advances_objective_concept_when_mastery_threshold_is_reached(client: TestClient) -> None:
    _register_user(client)
    bootstrap = client.post(
        "/session/bootstrap",
        headers={"x-api-key": _api_key(client)},
        json={"subject": "Foundational Buddhist concepts"},
    )
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]

    initial = client.get(
        f"/session/{session_id}/state",
        headers={"x-api-key": _api_key(client)},
    ).json()
    initial_objective_id = initial["objective_concept_id"]
    assert initial_objective_id is not None

    # Progress until objective shifts (mastery-gated ADVANCE). Cap turns to keep test bounded.
    shifted = None
    for _ in range(20):
        state = client.get(
            f"/session/{session_id}/state",
            headers={"x-api-key": _api_key(client)},
        ).json()
        target_length = (state.get("writing_target") or {}).get("target_length")
        _submit_stream(
            client,
            {
                "session_id": session_id,
                "message": _targeted_success_message(target_length),
            },
        )
        after = _wait_ready(client, session_id)
        if after["objective_concept_id"] != initial_objective_id:
            shifted = after
            break

    assert shifted is not None, "objective concept did not advance within bounded successful turns"
    assert shifted["objective_concept_id"] != initial_objective_id
    assert shifted["objective_mastery"] >= 0.0


@pytest.mark.llm_live
def test_e2e_live_learner_progression_invariant(client: TestClient) -> None:
    if not _live_tests_enabled():
        pytest.skip("Set RUN_LIVE_LEARNER_TESTS=1 to enable llm_live integration tests")

    _register_user(client)
    headers = {"x-api-key": _api_key(client)}
    bootstrap = client.post(
        "/session/bootstrap",
        headers=headers,
        json={"subject": "Foundational Buddhist concepts"},
    )
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]

    baseline = client.get(f"/session/{session_id}/state", headers=headers).json()
    baseline_objective = baseline["objective_concept_id"]
    baseline_domain_id = baseline["domain_id"]
    tutor_message = str(bootstrap.json().get("tutor_message") or "")
    submit_latencies_ms: list[int] = []
    learner_call_latencies_ms: list[int] = []

    shifted_state = None
    progression_turn = None
    for turn_no in range(1, LIVE_MAX_TURNS_TO_PROGRESSION + 1):
        state = client.get(f"/session/{session_id}/state", headers=headers).json()
        target_length = (state.get("writing_target") or {}).get("target_length")
        objective_name = state.get("objective_concept_name")
        learner_message, learner_latency_ms = _live_learner_message_for_success(
            tutor_message=tutor_message,
            target_length=target_length,
            objective_name=objective_name,
        )
        learner_call_latencies_ms.append(learner_latency_ms)
        assert learner_latency_ms <= LIVE_MAX_LEARNER_CALL_LATENCY_MS, (
            f"live learner call latency {learner_latency_ms}ms exceeded "
            f"{LIVE_MAX_LEARNER_CALL_LATENCY_MS}ms"
        )

        stream_body, submit_latency_ms = _submit_stream_timed(
            client,
            {"session_id": session_id, "message": learner_message},
        )
        submit_latencies_ms.append(submit_latency_ms)
        assert submit_latency_ms <= LIVE_MAX_SUBMIT_LATENCY_MS, (
            f"/submit latency {submit_latency_ms}ms exceeded {LIVE_MAX_SUBMIT_LATENCY_MS}ms"
        )
        assert "event: tutor_chunk" in stream_body
        assert "event: tutor_complete" in stream_body
        tutor_message = _extract_tutor_text_from_stream(stream_body) or tutor_message
        after = _wait_ready(client, session_id)
        if after["objective_concept_id"] != baseline_objective:
            shifted_state = after
            progression_turn = turn_no
            break

    assert shifted_state is not None, (
        "live learner did not trigger objective progression within bounded turns"
    )
    assert shifted_state["objective_concept_id"] != baseline_objective
    assert progression_turn is not None
    assert progression_turn <= LIVE_MAX_TURNS_TO_PROGRESSION

    snapshot = _fetch_pipeline_snapshot(client, str(session_id))
    _assert_pipeline_contract(snapshot)
    replay_readiness = _assert_trace_replay_readiness(snapshot)
    replay_result = _run_strict_replay(snapshot, domain_id=str(baseline_domain_id))
    assert replay_result.status == "ok"
    assert replay_result.deterministic_equivalence_asserted is True
    assert not replay_result.diagnostics

    _write_live_test_report(
        "test_e2e_live_learner_progression_invariant",
        {
            "session_id": str(session_id),
            "baseline_objective": baseline_objective,
            "shifted_objective": shifted_state["objective_concept_id"],
            "progression_turn": progression_turn,
            "submit_latency_ms": submit_latencies_ms,
            "max_submit_latency_ms": max(submit_latencies_ms),
            "learner_call_latency_ms": learner_call_latencies_ms,
            "max_learner_call_latency_ms": max(learner_call_latencies_ms),
            "max_turns_gate": LIVE_MAX_TURNS_TO_PROGRESSION,
            "max_submit_latency_gate_ms": LIVE_MAX_SUBMIT_LATENCY_MS,
            "max_learner_latency_gate_ms": LIVE_MAX_LEARNER_CALL_LATENCY_MS,
            "replay_readiness": replay_readiness,
            "replay_status": replay_result.status,
            "replay_legality_ok": replay_result.legality_ok,
            "replay_diagnostics_count": len(replay_result.diagnostics),
        },
    )


@pytest.mark.llm_live
def test_e2e_live_learner_fatigue_invariant(client: TestClient) -> None:
    if not _live_tests_enabled():
        pytest.skip("Set RUN_LIVE_LEARNER_TESTS=1 to enable llm_live integration tests")

    _register_user(client)
    headers = {"x-api-key": _api_key(client)}
    bootstrap = client.post("/session/bootstrap", headers=headers, json={"subject": "Foundational Buddhist concepts"})
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]
    tutor_message = str(bootstrap.json().get("tutor_message") or "")

    pre = client.get(f"/session/{session_id}/state", headers=headers).json()
    domain_id = pre["domain_id"]
    target_length = (pre.get("writing_target") or {}).get("target_length")
    objective_name = pre.get("objective_concept_name")
    success_message, learner_latency_ms = _live_learner_message_for_success(
        tutor_message=tutor_message,
        target_length=target_length,
        objective_name=objective_name,
    )
    assert learner_latency_ms <= LIVE_MAX_LEARNER_CALL_LATENCY_MS, (
        f"live learner call latency {learner_latency_ms}ms exceeded {LIVE_MAX_LEARNER_CALL_LATENCY_MS}ms"
    )
    success_stream, success_submit_latency_ms = _submit_stream_timed(
        client,
        {"session_id": session_id, "message": success_message},
    )
    assert success_submit_latency_ms <= LIVE_MAX_SUBMIT_LATENCY_MS, (
        f"/submit latency {success_submit_latency_ms}ms exceeded {LIVE_MAX_SUBMIT_LATENCY_MS}ms"
    )
    tutor_message = _extract_tutor_text_from_stream(success_stream) or tutor_message
    learned = _wait_ready(client, session_id)

    fatigue_message, fatigue_learner_latency_ms = _live_learner_fatigue_message(tutor_message=tutor_message)
    assert fatigue_learner_latency_ms <= LIVE_MAX_LEARNER_CALL_LATENCY_MS, (
        f"live fatigue learner call latency {fatigue_learner_latency_ms}ms exceeded "
        f"{LIVE_MAX_LEARNER_CALL_LATENCY_MS}ms"
    )
    fatigue_stream, fatigue_submit_latency_ms = _submit_stream_timed(
        client,
        {"session_id": session_id, "message": fatigue_message, "signal": "FATIGUE"},
    )
    assert fatigue_submit_latency_ms <= LIVE_MAX_SUBMIT_LATENCY_MS, (
        f"/submit fatigue latency {fatigue_submit_latency_ms}ms exceeded {LIVE_MAX_SUBMIT_LATENCY_MS}ms"
    )
    assert "data: EVALUATING" in fatigue_stream
    after_fatigue = _wait_ready(client, session_id)
    assert after_fatigue["objective_mastery"] == learned["objective_mastery"]
    assert after_fatigue["version"] > learned["version"]

    snapshot = _fetch_pipeline_snapshot(client, str(session_id))
    _assert_pipeline_contract(snapshot)
    replay_readiness = _assert_trace_replay_readiness(snapshot)
    replay_result = _run_strict_replay(snapshot, domain_id=str(domain_id))
    assert replay_result.status == "ok"
    assert replay_result.deterministic_equivalence_asserted is True
    assert not replay_result.diagnostics

    _write_live_test_report(
        "test_e2e_live_learner_fatigue_invariant",
        {
            "session_id": str(session_id),
            "learned_mastery": learned["objective_mastery"],
            "after_fatigue_mastery": after_fatigue["objective_mastery"],
            "success_submit_latency_ms": success_submit_latency_ms,
            "fatigue_submit_latency_ms": fatigue_submit_latency_ms,
            "success_learner_latency_ms": learner_latency_ms,
            "fatigue_learner_latency_ms": fatigue_learner_latency_ms,
            "max_submit_latency_gate_ms": LIVE_MAX_SUBMIT_LATENCY_MS,
            "max_learner_latency_gate_ms": LIVE_MAX_LEARNER_CALL_LATENCY_MS,
            "replay_readiness": replay_readiness,
            "replay_status": replay_result.status,
            "replay_legality_ok": replay_result.legality_ok,
            "replay_diagnostics_count": len(replay_result.diagnostics),
        },
    )


@pytest.mark.llm_live
def test_e2e_live_mode_transition_smoke(client: TestClient) -> None:
    if not _live_tests_enabled():
        pytest.skip("Set RUN_LIVE_LEARNER_TESTS=1 to enable llm_live integration tests")

    _register_user(client)
    headers = {"x-api-key": _api_key(client)}
    bootstrap = client.post(
        "/session/bootstrap",
        headers=headers,
        json={"subject": "Foundational Buddhist concepts"},
    )
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]
    tutor_message = str(bootstrap.json().get("tutor_message") or "")
    state = client.get(f"/session/{session_id}/state", headers=headers).json()
    domain_id = state["domain_id"]
    target_length = (state.get("writing_target") or {}).get("target_length")
    objective_name = state.get("objective_concept_name")

    message_1, learner_latency_1 = _live_learner_message_for_success(
        tutor_message=tutor_message,
        target_length=target_length,
        objective_name=objective_name,
    )
    assert learner_latency_1 <= LIVE_MAX_LEARNER_CALL_LATENCY_MS
    stream_1, submit_latency_1 = _submit_stream_timed(
        client,
        {"session_id": session_id, "message": message_1},
    )
    assert submit_latency_1 <= LIVE_MAX_SUBMIT_LATENCY_MS
    assert "event: tutor_complete" in stream_1
    tutor_message = _extract_tutor_text_from_stream(stream_1) or tutor_message
    _wait_ready(client, session_id)

    snapshot_1 = _fetch_pipeline_snapshot(client, str(session_id))
    _assert_pipeline_contract(snapshot_1)
    replay_1 = _run_strict_replay(snapshot_1, domain_id=str(domain_id))
    assert replay_1.status == "ok"
    assert not replay_1.diagnostics
    mode_1 = str(_latest_response_payload(snapshot_1).get("mode") or "")
    assert mode_1

    message_2, learner_latency_2 = _live_learner_fatigue_message(tutor_message=tutor_message)
    assert learner_latency_2 <= LIVE_MAX_LEARNER_CALL_LATENCY_MS
    stream_2, submit_latency_2 = _submit_stream_timed(
        client,
        {"session_id": session_id, "message": message_2, "signal": "FATIGUE"},
    )
    assert submit_latency_2 <= LIVE_MAX_SUBMIT_LATENCY_MS
    assert "data: EVALUATING" in stream_2
    _wait_ready(client, session_id)

    snapshot_2 = _fetch_pipeline_snapshot(client, str(session_id))
    _assert_pipeline_contract(snapshot_2)
    replay_2 = _run_strict_replay(snapshot_2, domain_id=str(domain_id))
    assert replay_2.status == "ok"
    assert not replay_2.diagnostics
    mode_2 = str(_latest_response_payload(snapshot_2).get("mode") or "")
    assert mode_2 == "reflect"
    assert mode_1 != mode_2

    _write_live_test_report(
        "test_e2e_live_mode_transition_smoke",
        {
            "session_id": str(session_id),
            "mode_before_fatigue": mode_1,
            "mode_after_fatigue": mode_2,
            "submit_latency_ms": [submit_latency_1, submit_latency_2],
            "learner_call_latency_ms": [learner_latency_1, learner_latency_2],
            "max_submit_latency_gate_ms": LIVE_MAX_SUBMIT_LATENCY_MS,
            "max_learner_latency_gate_ms": LIVE_MAX_LEARNER_CALL_LATENCY_MS,
            "replay_statuses": [replay_1.status, replay_2.status],
            "replay_diagnostics_count": [len(replay_1.diagnostics), len(replay_2.diagnostics)],
        },
    )


@pytest.mark.llm_live
@pytest.mark.canary
def test_e2e_live_learner_canary_20_to_50_turns_with_gates(client: TestClient) -> None:
    if not _live_tests_enabled():
        pytest.skip("Set RUN_LIVE_LEARNER_TESTS=1 to enable llm_live integration tests")
    if not _live_canary_enabled():
        pytest.skip("Set RUN_LIVE_LEARNER_CANARY=1 to enable manual canary test")

    assert 20 <= LIVE_CANARY_TURNS <= 50, "LIVE_CANARY_TURNS must be between 20 and 50"
    assert LIVE_CANARY_REPLAY_EVERY >= 1, "LIVE_CANARY_REPLAY_EVERY must be >= 1"

    _register_user(client)
    headers = {"x-api-key": _api_key(client)}
    bootstrap = client.post(
        "/session/bootstrap",
        headers=headers,
        json={"subject": "Foundational Buddhist concepts"},
    )
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]
    tutor_message = str(bootstrap.json().get("tutor_message") or "")

    initial_state = client.get(f"/session/{session_id}/state", headers=headers).json()
    domain_id = initial_state["domain_id"]
    submit_latencies_ms: list[int] = []
    learner_call_latencies_ms: list[int] = []
    mode_history: list[str] = []
    objective_shifts = 0
    replay_checks = 0
    fatigue_turns = 0

    for turn_no in range(1, LIVE_CANARY_TURNS + 1):
        before = client.get(f"/session/{session_id}/state", headers=headers).json()
        target_length = (before.get("writing_target") or {}).get("target_length")
        objective_name = before.get("objective_concept_name")

        is_fatigue_turn = (turn_no % 10) == 0
        if is_fatigue_turn:
            learner_message, learner_latency_ms = _live_learner_fatigue_message(tutor_message=tutor_message)
            payload = {"session_id": session_id, "message": learner_message, "signal": "FATIGUE"}
            fatigue_turns += 1
        else:
            learner_message, learner_latency_ms = _live_learner_message_for_success(
                tutor_message=tutor_message,
                target_length=target_length,
                objective_name=objective_name,
            )
            payload = {"session_id": session_id, "message": learner_message}

        learner_call_latencies_ms.append(learner_latency_ms)
        assert learner_latency_ms <= LIVE_MAX_LEARNER_CALL_LATENCY_MS, (
            f"live learner call latency {learner_latency_ms}ms exceeded {LIVE_MAX_LEARNER_CALL_LATENCY_MS}ms"
        )

        stream_body, submit_latency_ms = _submit_stream_timed(client, payload)
        submit_latencies_ms.append(submit_latency_ms)
        assert submit_latency_ms <= LIVE_MAX_SUBMIT_LATENCY_MS, (
            f"/submit latency {submit_latency_ms}ms exceeded {LIVE_MAX_SUBMIT_LATENCY_MS}ms"
        )
        assert "event: tutor_complete" in stream_body
        tutor_message = _extract_tutor_text_from_stream(stream_body) or tutor_message

        after = _wait_ready(client, session_id)
        if after["objective_concept_id"] != before["objective_concept_id"]:
            objective_shifts += 1
        if is_fatigue_turn:
            assert after["objective_mastery"] == before["objective_mastery"]

        snapshot = _fetch_pipeline_snapshot(client, str(session_id))
        _assert_pipeline_contract(snapshot)
        mode_history.append(str(_latest_response_payload(snapshot).get("mode") or ""))

        if turn_no % LIVE_CANARY_REPLAY_EVERY == 0 or turn_no == LIVE_CANARY_TURNS:
            replay = _run_strict_replay(snapshot, domain_id=str(domain_id))
            replay_checks += 1
            assert replay.status == "ok"
            assert replay.deterministic_equivalence_asserted is True
            assert not replay.diagnostics

    distinct_modes = sorted({mode for mode in mode_history if mode})
    assert len(distinct_modes) >= 2, "canary expected at least two distinct runtime modes"
    assert objective_shifts >= 1, "canary expected at least one objective concept progression"
    assert replay_checks >= 1
    assert fatigue_turns >= 1

    _write_live_test_report(
        "test_e2e_live_learner_canary_20_to_50_turns_with_gates",
        {
            "session_id": str(session_id),
            "turns": LIVE_CANARY_TURNS,
            "objective_shifts": objective_shifts,
            "distinct_modes": distinct_modes,
            "fatigue_turns": fatigue_turns,
            "replay_checks": replay_checks,
            "max_submit_latency_ms": max(submit_latencies_ms),
            "max_learner_call_latency_ms": max(learner_call_latencies_ms),
            "avg_submit_latency_ms": round(sum(submit_latencies_ms) / len(submit_latencies_ms), 2),
            "avg_learner_call_latency_ms": round(
                sum(learner_call_latencies_ms) / len(learner_call_latencies_ms), 2
            ),
            "max_submit_latency_gate_ms": LIVE_MAX_SUBMIT_LATENCY_MS,
            "max_learner_latency_gate_ms": LIVE_MAX_LEARNER_CALL_LATENCY_MS,
            "replay_every": LIVE_CANARY_REPLAY_EVERY,
        },
    )


@pytest.mark.asyncio
async def test_apply_background_updates_advances_objective(db_pool) -> None:
    user = await store.create_user(db_pool, "Progress User")
    ids = await store.bootstrap_default_session(
        db_pool,
        user_id=UUID(str(user["id"])),
        subject="Foundational Buddhist concepts",
    )
    session_id = UUID(str(ids["session_id"]))

    async with db_pool.acquire() as conn:
        session = await store.fetch_session(conn, session_id)
        assert session is not None
        domain_id = UUID(str(session["domain_id"]))
        first_objective = UUID(str(session["objective_concept_id"]))

        row = await conn.fetchrow(
            """
            SELECT e.child_id
            FROM concept_edges AS e
            JOIN concepts AS c ON c.id = e.parent_id
            WHERE c.domain_id = $1
              AND e.parent_id = $2
            ORDER BY e.child_id
            LIMIT 1
            """,
            domain_id,
            first_objective,
        )
        assert row is not None
        expected_next = UUID(str(row["child_id"]))

    evaluation = EvaluationResult(
        concepts_exercised=[first_objective],
        outcome="SUCCESS",
        error_type=None,
        suggested_next_action="ADVANCE",
        correctness_score=0.9,
        format_adherence_score=0.9,
        completeness_score=0.9,
        structure_score=0.9,
        reasoning_clarity_score=0.9,
        evidence_use_score=0.5,
        confidence_score=0.9,
        low_stamina_guardrail=False,
        downshift_recommended=False,
        scored_at=datetime.now(UTC),
    )

    await store.apply_background_updates(
        db_pool,
        session_id=session_id,
        selected_mode="CONCEPTUAL",
        evaluation=evaluation,
        mastery_decay_lambda=0.0,
        mastery_alpha=1.0,
        skip_mastery_update=False,
        learner_message_chars=120,
        tutor_response_chars=240,
        fatigue_signal=False,
    )

    async with db_pool.acquire() as conn:
        session = await store.fetch_session(conn, session_id)
        assert session is not None
        assert UUID(str(session["objective_concept_id"])) == expected_next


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


def test_profile_endpoints_round_trip(client: TestClient) -> None:
    _register_user(client)
    bootstrap = client.post("/session/bootstrap", headers={"x-api-key": _api_key(client)})
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]
    headers = {"x-api-key": _api_key(client)}

    profile_response = client.get(f"/profile?session_id={session_id}", headers=headers)
    assert profile_response.status_code == 200
    initial = profile_response.json()["profile"]
    assert initial["age_band"] == "adult"
    assert initial["ability_level"] == "intermediate"
    assert initial["writing_fluency"] == "developing"
    assert initial["cognitive_style"] == "mixed"

    update_response = client.patch(
        f"/profile?session_id={session_id}",
        headers=headers,
        json={
            "age_band": "teen",
            "ability_level": "advanced",
            "writing_fluency": "proficient",
            "cognitive_style": "story-first learner",
        },
    )
    assert update_response.status_code == 200
    updated = update_response.json()["profile"]
    assert updated["age_band"] == "teen"
    assert updated["ability_level"] == "advanced"
    assert updated["writing_fluency"] == "proficient"
    assert updated["cognitive_style"] == "story-first learner"

    reread_response = client.get(f"/profile?session_id={session_id}", headers=headers)
    assert reread_response.status_code == 200
    reread = reread_response.json()["profile"]
    assert reread == updated


def test_auth_me_returns_registered_user(client: TestClient) -> None:
    api_key = _register_user(client, name="Who Am I")
    response = client.get("/auth/me", headers={"x-api-key": api_key})
    assert response.status_code == 200
    payload = response.json()
    assert payload["display_name"] == "Who Am I"
    assert isinstance(payload["user_id"], str)


def test_session_state_writing_target_reflects_profile_and_adaptation(client: TestClient) -> None:
    _register_user(client)
    headers = {"x-api-key": _api_key(client)}

    bootstrap = client.post("/session/bootstrap", headers=headers)
    assert bootstrap.status_code == 200
    session_id = bootstrap.json()["session_id"]

    initial_state = client.get(f"/session/{session_id}/state", headers=headers)
    assert initial_state.status_code == 200
    initial_target = initial_state.json()["writing_target"]
    assert initial_target is not None
    assert initial_target["demand_level"] in {"L1", "L2", "L3", "L4"}

    update_profile = client.patch(
        f"/profile?session_id={session_id}",
        headers=headers,
        json={
            "age_band": "adult",
            "ability_level": "advanced",
            "writing_fluency": "advanced",
            "cognitive_style": "analytic",
        },
    )
    assert update_profile.status_code == 200

    updated_state = client.get(f"/session/{session_id}/state", headers=headers)
    assert updated_state.status_code == 200
    updated_target = updated_state.json()["writing_target"]
    assert updated_target is not None
    # DIAGNOSTIC mode caps writing demand at L2.
    assert updated_target["demand_level"] in {"L1", "L2"}

    _submit_stream(
        client,
        {
            "session_id": session_id,
            "message": "",
            "signal": "FATIGUE",
        },
    )
    post_fatigue = _wait_ready(client, session_id)
    assert post_fatigue["status"] == "READY"

    final_state = client.get(f"/session/{session_id}/state", headers=headers)
    assert final_state.status_code == 200
    final_target = final_state.json()["writing_target"]
    assert final_target is not None
    assert final_target["demand_level"] in {"L1", "L2"}
    assert "reduced" in final_target["rationale"].lower()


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


@pytest.mark.asyncio
async def test_bootstrap_creates_default_track_and_backfills_missing_track_ids(db_pool) -> None:
    user = await store.create_user(db_pool, "Track User")
    first_session = await store.bootstrap_default_session(
        db_pool,
        user_id=user["id"],
        subject="Scientific Thinking",
    )
    domain_id = first_session["domain_id"]

    async with db_pool.acquire() as conn:
        track = await conn.fetchrow(
            """
            SELECT id, name
            FROM tracks
            WHERE domain_id = $1
            """,
            domain_id,
        )
        assert track is not None
        assert track["name"] == "Foundations"

        total_concepts = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM concepts
            WHERE domain_id = $1
            """,
            domain_id,
        )
        tracked_concepts = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM concepts
            WHERE domain_id = $1
              AND track_id = $2
            """,
            domain_id,
            track["id"],
        )
        assert tracked_concepts == total_concepts

        await conn.execute(
            """
            UPDATE concepts
            SET track_id = NULL
            WHERE domain_id = $1
            """,
            domain_id,
        )

    await store.bootstrap_default_session(
        db_pool,
        user_id=user["id"],
        subject="Scientific Thinking",
    )

    async with db_pool.acquire() as conn:
        null_track_ids = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM concepts
            WHERE domain_id = $1
              AND track_id IS NULL
            """,
            domain_id,
        )
    assert null_track_ids == 0


@pytest.mark.asyncio
async def test_canonical_learner_events_and_traces_are_append_only(db_pool) -> None:
    async with db_pool.acquire() as conn:
        timeline_id = await conn.fetchval(
            """
            INSERT INTO learner_timelines (learner_id, curriculum_id, current_curriculum_version)
            VALUES ('u-append', 'calc-101', 1)
            RETURNING id
            """
        )
        assert timeline_id is not None

        await conn.execute(
            """
            INSERT INTO learner_events (
                timeline_id, sequence_no, event_id, learner_id, curriculum_id, payload
            )
            VALUES ($1, 1, 'evt-append', 'u-append', 'calc-101', '{"event_id":"evt-append","sequence_no":1}'::jsonb)
            """,
            timeline_id,
        )
        await conn.execute(
            """
            INSERT INTO learner_traces (
                timeline_id, trace_id, learner_id, curriculum_id, payload
            )
            VALUES ($1, 'tr-append', 'u-append', 'calc-101', '{"trace_id":"tr-append"}'::jsonb)
            """,
            timeline_id,
        )

        with pytest.raises(asyncpg.PostgresError):
            await conn.execute(
                """
                UPDATE learner_events
                SET payload = '{"event_id":"evt-mutated","sequence_no":1}'::jsonb
                WHERE timeline_id = $1 AND event_id = 'evt-append'
                """,
                timeline_id,
            )

        with pytest.raises(asyncpg.PostgresError):
            await conn.execute(
                """
                DELETE FROM learner_events
                WHERE timeline_id = $1 AND event_id = 'evt-append'
                """,
                timeline_id,
            )

        with pytest.raises(asyncpg.PostgresError):
            await conn.execute(
                """
                UPDATE learner_traces
                SET payload = '{"trace_id":"tr-mutated"}'::jsonb
                WHERE timeline_id = $1 AND trace_id = 'tr-append'
                """,
                timeline_id,
            )

        with pytest.raises(asyncpg.PostgresError):
            await conn.execute(
                """
                DELETE FROM learner_traces
                WHERE timeline_id = $1 AND trace_id = 'tr-append'
                """,
                timeline_id,
            )


@pytest.mark.asyncio
async def test_commit_tutor_turn_is_atomic_on_insert_failure(db_pool) -> None:
    with pytest.raises(asyncpg.PostgresError):
        await commit_tutor_turn(
            db_pool,
            turn_id="turn-atomic-1",
            learner_id="u-atomic",
            curriculum_id="calc-101",
            current_curriculum_version=1,
            as_of="2026-02-20T10:00:00Z",
            response_payload={
                "mode": "practice",
                "selected_node": "n-1",
                "learner_message": ["Try this"],
                "explicit_next_action": "continue",
                "options": ["continue"],
            },
            events_to_append=[
                {"event_id": "evt-dup", "event_type": "attempt", "node_id": "n-1", "evidence": {"score": 0.9}},
                {"event_id": "evt-dup", "event_type": "hint", "node_id": "n-1", "evidence": {}},
            ],
            decision_trace={
                "trace_id": "tr-atomic-1",
                "learner_id": "u-atomic",
                "curriculum_id": "calc-101",
                "view_basis": {"as_of": "2026-02-20T10:00:00Z"},
            },
        )

    async with db_pool.acquire() as conn:
        timeline_count = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM learner_timelines
            WHERE learner_id = 'u-atomic'
              AND curriculum_id = 'calc-101'
            """
        )
        event_count = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM learner_events
            WHERE learner_id = 'u-atomic'
              AND curriculum_id = 'calc-101'
            """
        )
        trace_count = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM learner_traces
            WHERE learner_id = 'u-atomic'
              AND curriculum_id = 'calc-101'
            """
        )
        response_count = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM learner_turn_responses
            WHERE learner_id = 'u-atomic'
              AND curriculum_id = 'calc-101'
            """
        )
    assert timeline_count == 0
    assert event_count == 0
    assert trace_count == 0
    assert response_count == 0


@pytest.mark.asyncio
async def test_submit_runtime_path_rolls_back_canonical_writes_on_commit_failure(db_pool, monkeypatch) -> None:
    fixed_uuid = UUID("00000000-0000-0000-0000-000000000123")
    monkeypatch.setattr(main, "uuid4", lambda: fixed_uuid)

    with TestClient(app) as test_client:
        _register_user(test_client)
        bootstrap = test_client.post("/session/bootstrap", headers={"x-api-key": _api_key(test_client)})
        assert bootstrap.status_code == 200
        session_id = bootstrap.json()["session_id"]
        submit_payload = {
            "session_id": session_id,
            "message": "Demonstrate atomic rollback on duplicate canonical commit identifiers.",
        }

        _submit_stream(test_client, submit_payload)
        _wait_ready(test_client, session_id)

        session_uuid = UUID(session_id)
        async with db_pool.acquire() as conn:
            session_row = await conn.fetchrow(
                """
                SELECT user_id, domain_id
                FROM session_state
                WHERE session_id = $1
                """,
                session_uuid,
            )
            assert session_row is not None
            learner_id = str(session_row["user_id"])
            curriculum_id = str(session_row["domain_id"])
            baseline_counts = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE table_name = 'learner_events') AS event_count,
                    COUNT(*) FILTER (WHERE table_name = 'learner_traces') AS trace_count,
                    COUNT(*) FILTER (WHERE table_name = 'learner_turn_responses') AS response_count
                FROM (
                    SELECT 'learner_events' AS table_name
                    FROM learner_events
                    WHERE learner_id = $1 AND curriculum_id = $2
                    UNION ALL
                    SELECT 'learner_traces' AS table_name
                    FROM learner_traces
                    WHERE learner_id = $1 AND curriculum_id = $2
                    UNION ALL
                    SELECT 'learner_turn_responses' AS table_name
                    FROM learner_turn_responses
                    WHERE learner_id = $1 AND curriculum_id = $2
                ) AS counts
                """,
                learner_id,
                curriculum_id,
            )
            assert baseline_counts is not None

        assert int(baseline_counts["trace_count"]) >= 1
        assert int(baseline_counts["response_count"]) >= 1

        failed_submit = test_client.post(
            "/submit",
            headers={"x-api-key": _api_key(test_client)},
            json=submit_payload,
        )
        assert failed_submit.status_code == 503
        _wait_ready(test_client, session_id)

        async with db_pool.acquire() as conn:
            after_counts = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE table_name = 'learner_events') AS event_count,
                    COUNT(*) FILTER (WHERE table_name = 'learner_traces') AS trace_count,
                    COUNT(*) FILTER (WHERE table_name = 'learner_turn_responses') AS response_count
                FROM (
                    SELECT 'learner_events' AS table_name
                    FROM learner_events
                    WHERE learner_id = $1 AND curriculum_id = $2
                    UNION ALL
                    SELECT 'learner_traces' AS table_name
                    FROM learner_traces
                    WHERE learner_id = $1 AND curriculum_id = $2
                    UNION ALL
                    SELECT 'learner_turn_responses' AS table_name
                    FROM learner_turn_responses
                    WHERE learner_id = $1 AND curriculum_id = $2
                ) AS counts
                """,
                learner_id,
                curriculum_id,
            )
            assert after_counts is not None

        assert int(after_counts["event_count"]) == int(baseline_counts["event_count"])
        assert int(after_counts["trace_count"]) == int(baseline_counts["trace_count"])
        assert int(after_counts["response_count"]) == int(baseline_counts["response_count"])


def _valid_content_body() -> dict:
    return {
        "explanation_blocks": [{"id": "exp-1", "text": "A limit describes nearby behavior."}],
        "worked_examples": [],
        "checks": [
            {
                "check_id": "chk-1",
                "type": "mcq",
                "intent": "assess",
                "prompt": "Which statement best describes a limit?",
                "estimated_seconds": 60,
                "options": ["Nearby trend", "Exact substitution only"],
                "expected_answer": {"mcq": {"correct_option_index": 0}},
                "rubric": {"criteria": [{"label": "Correct choice", "max_points": 1, "guidance": "Pick best definition"}]},
            }
        ],
        "hints": [{"hint_id": "hint-1", "text": "Focus on nearby values.", "level": 1}],
        "misconceptions": [],
    }


def _valid_content_integrity() -> dict:
    return {
        "canonical_hash": "sha256:test-hash",
        "schema_version": "1.0.1",
    }


def _valid_generate_content_request(*, request_id: str = "req-1") -> dict:
    return {
        "request_id": request_id,
        "curriculum_id": "calc-101",
        "curriculum_version": 1,
        "node_id": "limits-intuition",
        "mode": "practice",
        "locale": "en-US",
        "readability_profile": "default_13",
        "constraints": {"max_explanation_blocks": 2, "max_examples": 1, "max_checks": 3, "allow_bridge_note": False},
        "context": {"node_kind": "knowledge"},
        "policy_versions": {
            "generation_policy_version": "gen-v1",
            "safety_policy_version": "safety-v1",
        },
    }


def _valid_generate_content_response_ok(*, request_id: str = "req-1") -> dict:
    return {
        "request_id": request_id,
        "status": "ok",
        "draft_content_unit": {
            "curriculum_id": "calc-101",
            "curriculum_version": 1,
            "node_id": "limits-intuition",
            "mode": "practice",
            "locale": "en-US",
            "readability_profile": "default_13",
            "status": "draft",
            "body": _valid_content_body(),
            "metadata": {"difficulty": 0.4, "source_type": "generated"},
            "provenance": {
                "generated_by": {"provider": "stub", "model": "stub-v1", "temperature": 0.2},
                "prompt_template_version": "prompt-v1",
                "generation_policy_version": "gen-v1",
                "generated_at": "2026-02-20T10:00:00Z",
            },
            "integrity": _valid_content_integrity(),
        },
        "diagnostics": {
            "validator_precheck": {"passed": True, "errors": [], "warnings": []},
        },
    }


@pytest.mark.asyncio
async def test_content_unit_versions_increment_per_scope(db_pool) -> None:
    first = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.4},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )
    second = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.5},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )
    variant = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-GB",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.5},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )

    assert int(first["content_version"]) == 1
    assert int(second["content_version"]) == 2
    assert int(variant["content_version"]) == 1


@pytest.mark.asyncio
async def test_content_publish_retires_prior_published_variant_in_scope(db_pool) -> None:
    first = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.4},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )
    second = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.5},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )

    first_validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first["content_unit_id"],
        target_status="validated",
    )
    first_approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first_validated["content_unit_id"],
        target_status="approved",
    )
    first_published = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first_approved["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-1",
        approval_reason="manual approval for first publish",
    )
    assert first_published["status"] == "published"

    second_validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second["content_unit_id"],
        target_status="validated",
    )
    second_approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second_validated["content_unit_id"],
        target_status="approved",
    )
    second_published = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second_approved["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-2",
        approval_reason="manual approval for replacement publish",
    )
    assert second_published["status"] == "published"

    first_after = await store.fetch_content_unit(
        db_pool,
        content_unit_id=first["content_unit_id"],
    )
    assert first_after is not None
    assert first_after["status"] == "retired"
    assert first_after["retired_at"] is not None


@pytest.mark.asyncio
async def test_content_schema_validation_rejects_invalid_mcq_options(db_pool) -> None:
    invalid_body = _valid_content_body()
    invalid_body["checks"][0]["options"] = ["Only one option"]

    with pytest.raises(ValueError, match="at least 2 options"):
        await store.create_content_unit_draft(
            db_pool,
            curriculum_id="calc-101",
            curriculum_version=1,
            node_id="limits-intuition",
            mode="practice",
            locale="en-US",
            readability_profile="default_13",
            body=invalid_body,
            metadata={"difficulty": 0.4},
            provenance={"prompt_template_version": "v1"},
            integrity=_valid_content_integrity(),
        )


@pytest.mark.asyncio
async def test_generation_workflow_persists_traceable_run_and_draft(db_pool) -> None:
    result = await store.persist_generated_content_result(
        db_pool,
        request_payload=_valid_generate_content_request(request_id="req-ok-1"),
        response_payload=_valid_generate_content_response_ok(request_id="req-ok-1"),
    )
    run = result["generation_run"]
    content = result["content_unit"]
    assert run["status"] == "ok"
    assert run["request_id"] == "req-ok-1"
    assert run["content_unit_id"] is not None
    assert content is not None
    assert content["status"] == "draft"
    assert content["content_version"] == 1
    assert content["provenance"]["generation_policy_version"] == "gen-v1"

    fetched = await store.fetch_content_generation_run(db_pool, request_id="req-ok-1")
    assert fetched is not None
    assert fetched["content_unit_id"] == content["content_unit_id"]


@pytest.mark.asyncio
async def test_generation_workflow_blocked_status_persists_run_without_content(db_pool) -> None:
    response = {
        "request_id": "req-blocked-1",
        "status": "blocked",
        "diagnostics": {"block_reason": "policy_block"},
    }
    result = await store.persist_generated_content_result(
        db_pool,
        request_payload=_valid_generate_content_request(request_id="req-blocked-1"),
        response_payload=response,
    )
    run = result["generation_run"]
    assert run["status"] == "blocked"
    assert run["content_unit_id"] is None
    assert result["content_unit"] is None


@pytest.mark.asyncio
async def test_generation_artifacts_cannot_bypass_validation_and_publish_checks(db_pool) -> None:
    result = await store.persist_generated_content_result(
        db_pool,
        request_payload=_valid_generate_content_request(request_id="req-ok-2"),
        response_payload=_valid_generate_content_response_ok(request_id="req-ok-2"),
    )
    content = result["content_unit"]
    assert content is not None

    with pytest.raises(ValueError, match="Invalid content status transition"):
        await store.transition_content_unit_status(
            db_pool,
            content_unit_id=content["content_unit_id"],
            target_status="published",
        )

    validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=content["content_unit_id"],
        target_status="validated",
    )
    assert validated["status"] == "validated"
    approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=content["content_unit_id"],
        target_status="approved",
    )
    assert approved["status"] == "approved"
    published = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=content["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-3",
        approval_reason="manual approval for generated content publish",
    )
    assert published["status"] == "published"

    validation_runs = await store.fetch_content_validation_runs(
        db_pool,
        content_unit_id=content["content_unit_id"],
    )
    deterministic_runs = [row for row in validation_runs if row["gate"] == "deterministic"]
    assert deterministic_runs
    assert deterministic_runs[-1]["outcome"] == "passed"


@pytest.mark.asyncio
async def test_publish_requires_human_review_for_check_mode(db_pool) -> None:
    draft = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-check-review",
        mode="check",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.4},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )
    validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=draft["content_unit_id"],
        target_status="validated",
    )
    approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=validated["content_unit_id"],
        target_status="approved",
    )
    with pytest.raises(ValueError, match="human review is required"):
        await store.transition_content_unit_status(
            db_pool,
            content_unit_id=approved["content_unit_id"],
            target_status="published",
        )

    published = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=approved["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-check",
        approval_reason="manual check-mode approval",
    )
    review = published["provenance"]["publish_review"]
    assert review["review_policy_applied"] == "mandatory_human_review_mode"
    assert review["reviewer_id"] == "reviewer-check"
    assert review["approval_reason"] == "manual check-mode approval"


@pytest.mark.asyncio
async def test_publish_requires_human_review_when_safety_warning_exists(db_pool) -> None:
    node_id = "limits-safety-warning-review"
    first_draft = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id=node_id,
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.4},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )
    first_validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first_draft["content_unit_id"],
        target_status="validated",
    )
    first_approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first_validated["content_unit_id"],
        target_status="approved",
    )
    await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first_approved["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-initial",
        approval_reason="manual first publish approval",
    )

    second_draft = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id=node_id,
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.5},
        provenance={"prompt_template_version": "v2"},
        integrity=_valid_content_integrity(),
    )
    second_validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second_draft["content_unit_id"],
        target_status="validated",
    )
    second_approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second_validated["content_unit_id"],
        target_status="approved",
    )
    await store.record_content_validation_run(
        db_pool,
        content_unit_id=second_approved["content_unit_id"],
        gate="safety",
        outcome="warning",
        warnings=["contains borderline phrasing"],
    )
    with pytest.raises(ValueError, match="human review is required"):
        await store.transition_content_unit_status(
            db_pool,
            content_unit_id=second_approved["content_unit_id"],
            target_status="published",
        )

    published = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second_approved["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-safety",
        approval_reason="manual safety warning override",
    )
    review = published["provenance"]["publish_review"]
    assert review["review_policy_applied"] == "safety_warning_human_review"
    assert review["reviewer_id"] == "reviewer-safety"


@pytest.mark.asyncio
async def test_publish_auto_approval_after_safety_pass_when_not_first_publish(db_pool) -> None:
    node_id = "limits-auto-approve-0"
    for idx in range(200):
        candidate = f"limits-auto-approve-{idx}"
        key = f"calc-101:1:{candidate}:practice:en-US:default_13:2"
        bucket = int(hashlib.sha256(key.encode("utf-8")).hexdigest(), 16) % 100
        if bucket >= 10:
            node_id = candidate
            break

    first_draft = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id=node_id,
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.4},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )
    first_validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first_draft["content_unit_id"],
        target_status="validated",
    )
    first_approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first_validated["content_unit_id"],
        target_status="approved",
    )
    await store.transition_content_unit_status(
        db_pool,
        content_unit_id=first_approved["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-first",
        approval_reason="manual first publish approval",
    )

    second_draft = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id=node_id,
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=_valid_content_body(),
        metadata={"difficulty": 0.5},
        provenance={"prompt_template_version": "v2"},
        integrity=_valid_content_integrity(),
    )
    second_validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second_draft["content_unit_id"],
        target_status="validated",
    )
    second_approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second_validated["content_unit_id"],
        target_status="approved",
    )
    await store.record_content_validation_run(
        db_pool,
        content_unit_id=second_approved["content_unit_id"],
        gate="safety",
        outcome="passed",
        details={"source": "test"},
    )
    published = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=second_approved["content_unit_id"],
        target_status="published",
    )
    review = published["provenance"]["publish_review"]
    assert review["review_policy_applied"] == "auto_approved"
    assert review["reviewer_id"] is None
    assert isinstance(review["approval_reason"], str)
    assert review["approval_reason"]


async def _publish_content_unit(
    db_pool,
    *,
    curriculum_id: str = "calc-101",
    curriculum_version: int = 1,
    node_id: str = "limits-intuition",
    mode: str = "practice",
    locale: str = "en-US",
    readability_profile: str = "default_13",
) -> dict:
    draft = await store.create_content_unit_draft(
        db_pool,
        curriculum_id=curriculum_id,
        curriculum_version=curriculum_version,
        node_id=node_id,
        mode=mode,
        locale=locale,
        readability_profile=readability_profile,
        body=_valid_content_body(),
        metadata={"difficulty": 0.4},
        provenance={"prompt_template_version": "v1"},
        integrity=_valid_content_integrity(),
    )
    validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=draft["content_unit_id"],
        target_status="validated",
    )
    approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=validated["content_unit_id"],
        target_status="approved",
    )
    published = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=approved["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-4",
        approval_reason="manual approval for helper publish",
    )
    return published


@pytest.mark.asyncio
async def test_content_resolver_prefers_exact_published_match(db_pool) -> None:
    published = await _publish_content_unit(db_pool, locale="en-US", readability_profile="default_13")
    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
    )
    assert resolved["status"] == "ok"
    assert resolved["source"] == "published"
    assert resolved["content_unit"]["content_unit_id"] == published["content_unit_id"]


@pytest.mark.asyncio
async def test_content_resolver_fallback_order_profile_then_locale(db_pool) -> None:
    profile_fallback = await _publish_content_unit(
        db_pool,
        locale="fr-FR",
        readability_profile="default_13",
    )
    locale_fallback = await _publish_content_unit(
        db_pool,
        locale="en-US",
        readability_profile="advanced_15",
    )
    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="fr-FR",
        readability_profile="advanced_15",
    )
    assert resolved["status"] == "ok"
    assert resolved["source"] == "fallback_profile"
    assert resolved["content_unit"]["content_unit_id"] == profile_fallback["content_unit_id"]
    assert resolved["content_unit"]["content_unit_id"] != locale_fallback["content_unit_id"]


@pytest.mark.asyncio
async def test_content_resolver_returns_content_unavailable_when_no_sources(db_pool) -> None:
    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
    )
    assert resolved["status"] == "content_unavailable"
    assert resolved["source"] == "content_unavailable"
    assert resolved["content_unit"] is None


@pytest.mark.asyncio
async def test_content_resolver_uses_same_language_locale_map_before_cross_language(db_pool) -> None:
    same_language = await _publish_content_unit(
        db_pool,
        locale="fr-CA",
        readability_profile="advanced_15",
    )
    cross_language = await _publish_content_unit(
        db_pool,
        locale="en-US",
        readability_profile="advanced_15",
    )
    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="fr-FR",
        readability_profile="advanced_15",
        locale_fallback_map={"fr-FR": ["fr-CA"]},
        allow_cross_language_fallback=True,
    )
    assert resolved["status"] == "ok"
    assert resolved["source"] == "fallback_locale"
    assert resolved["content_unit"]["content_unit_id"] == same_language["content_unit_id"]
    assert resolved["content_unit"]["content_unit_id"] != cross_language["content_unit_id"]
    assert resolved["resolution"]["cross_language_fallback"] is False


@pytest.mark.asyncio
async def test_content_resolver_cross_language_fallback_is_policy_gated(db_pool) -> None:
    cross_language = await _publish_content_unit(
        db_pool,
        locale="en-US",
        readability_profile="advanced_15",
    )
    blocked = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="fr-FR",
        readability_profile="advanced_15",
        allow_cross_language_fallback=False,
    )
    assert blocked["status"] == "content_unavailable"
    allowed = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="fr-FR",
        readability_profile="advanced_15",
        allow_cross_language_fallback=True,
    )
    assert allowed["status"] == "ok"
    assert allowed["source"] == "fallback_locale"
    assert allowed["content_unit"]["content_unit_id"] == cross_language["content_unit_id"]
    assert allowed["resolution"]["cross_language_fallback"] is True


@pytest.mark.asyncio
async def test_content_resolver_ab_assignment_selects_variant_deterministically(db_pool) -> None:
    _ = await _publish_content_unit(
        db_pool,
        locale="en-US",
        readability_profile="default_13",
    )
    treatment = await _publish_content_unit(
        db_pool,
        locale="en-US",
        readability_profile="advanced_15",
    )
    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        learner_id="learner-123",
        ab_experiment={
            "enabled": True,
            "experiment_id": "exp-practice-1",
            "modes": ["practice"],
            "variants": [
                {"variant_id": "control", "weight": 0, "readability_profile": "default_13"},
                {"variant_id": "treatment", "weight": 100, "readability_profile": "advanced_15"},
            ],
        },
    )
    assert resolved["status"] == "ok"
    assert resolved["source"] == "published"
    assert resolved["content_unit"]["content_unit_id"] == treatment["content_unit_id"]
    assert resolved["resolution"]["experiment_id"] == "exp-practice-1"
    assert resolved["resolution"]["variant_id"] == "treatment"
    assert resolved["resolution"]["assignment_method"] == "sha256_bucket"
    assert resolved["resolution"]["variant_fallback"] is False


@pytest.mark.asyncio
async def test_content_resolver_ab_assignment_falls_back_to_control_when_variant_missing(db_pool) -> None:
    control = await _publish_content_unit(
        db_pool,
        locale="en-US",
        readability_profile="default_13",
    )
    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        learner_id="learner-123",
        ab_experiment={
            "enabled": True,
            "experiment_id": "exp-practice-2",
            "variants": [
                {"variant_id": "control", "weight": 1, "readability_profile": "default_13"},
                {"variant_id": "treatment", "weight": 100, "readability_profile": "advanced_15"},
            ],
        },
    )
    assert resolved["status"] == "ok"
    assert resolved["source"] == "published"
    assert resolved["content_unit"]["content_unit_id"] == control["content_unit_id"]
    assert resolved["resolution"]["variant_id"] == "control"
    assert resolved["resolution"]["assigned_variant_id"] == "treatment"
    assert resolved["resolution"]["variant_fallback"] is True


@pytest.mark.asyncio
async def test_content_resolver_uses_on_demand_generator_when_enabled(db_pool) -> None:
    generated_stub = {
        "content_unit_id": "generated-1",
        "mode": "practice",
    }

    async def fake_on_demand_generator(**kwargs):
        assert kwargs["curriculum_id"] == "calc-101"
        assert kwargs["mode"] == "practice"
        return generated_stub

    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-intuition",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        allow_on_demand=True,
        on_demand_generator=fake_on_demand_generator,
    )
    assert resolved["status"] == "ok"
    assert resolved["source"] == "generated_on_demand"
    assert resolved["content_unit"] == generated_stub


@pytest.mark.asyncio
async def test_content_unit_round_trip_preserves_payload_and_integrity(db_pool) -> None:
    body = _valid_content_body()
    integrity = _valid_content_integrity()
    draft = await store.create_content_unit_draft(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-roundtrip",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
        body=body,
        metadata={"difficulty": 0.42, "source_type": "generated"},
        provenance={"prompt_template_version": "v-roundtrip"},
        integrity=integrity,
    )
    validated = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=draft["content_unit_id"],
        target_status="validated",
    )
    approved = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=validated["content_unit_id"],
        target_status="approved",
    )
    published = await store.transition_content_unit_status(
        db_pool,
        content_unit_id=approved["content_unit_id"],
        target_status="published",
        reviewer_id="reviewer-roundtrip",
        approval_reason="manual round-trip check",
    )
    fetched = await store.fetch_content_unit(
        db_pool,
        content_unit_id=published["content_unit_id"],
    )
    assert fetched is not None
    assert fetched["body"] == body
    assert fetched["integrity"]["canonical_hash"] == integrity["canonical_hash"]
    assert fetched["provenance"]["prompt_template_version"] == "v-roundtrip"
    assert fetched["provenance"]["publish_review"]["review_policy_applied"]
    assert fetched["provenance"]["publish_review"]["approval_reason"] == "manual round-trip check"

    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-roundtrip",
        mode="practice",
        locale="en-US",
        readability_profile="default_13",
    )
    assert resolved["status"] == "ok"
    assert resolved["source"] == "published"
    assert resolved["content_unit"]["body"] == body
    assert resolved["content_unit"]["integrity"]["canonical_hash"] == integrity["canonical_hash"]


@pytest.mark.asyncio
async def test_content_resolver_source_attribution_is_deterministic_for_same_inputs(db_pool) -> None:
    await _publish_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-source-determinism",
        mode="practice",
        locale="fr-FR",
        readability_profile="default_13",
    )
    first = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-source-determinism",
        mode="practice",
        locale="fr-FR",
        readability_profile="advanced_15",
    )
    second = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-source-determinism",
        mode="practice",
        locale="fr-FR",
        readability_profile="advanced_15",
    )
    assert first["status"] == "ok"
    assert second["status"] == "ok"
    assert first["source"] == second["source"] == "fallback_profile"
    assert first["content_unit"]["content_unit_id"] == second["content_unit"]["content_unit_id"]
    assert first["resolution"] == second["resolution"]


@pytest.mark.asyncio
async def test_content_resolver_prefers_on_demand_before_cross_language_fallback(db_pool) -> None:
    await _publish_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-on-demand-ordering",
        mode="practice",
        locale="en-US",
        readability_profile="advanced_15",
    )
    generated_stub = {"content_unit_id": "generated-order-1", "mode": "practice"}

    async def fake_on_demand_generator(**kwargs):
        assert kwargs["locale"] == "fr-FR"
        return generated_stub

    resolved = await store.resolve_content_unit(
        db_pool,
        curriculum_id="calc-101",
        curriculum_version=1,
        node_id="limits-on-demand-ordering",
        mode="practice",
        locale="fr-FR",
        readability_profile="advanced_15",
        allow_on_demand=True,
        on_demand_generator=fake_on_demand_generator,
        allow_cross_language_fallback=True,
    )
    assert resolved["status"] == "ok"
    assert resolved["source"] == "generated_on_demand"
    assert resolved["content_unit"] == generated_stub


@pytest.mark.asyncio
async def test_runtime_turn_metrics_summary_includes_ops_telemetry(db_pool) -> None:
    user = await store.create_user(db_pool, "Telemetry User")
    ids = await store.bootstrap_default_session(
        db_pool,
        user_id=UUID(str(user["id"])),
        subject="Algebra Foundations",
    )
    session_id = UUID(str(ids["session_id"]))
    curriculum_id = UUID(str(ids["domain_id"]))
    learner_id = UUID(str(user["id"]))

    await store.record_runtime_turn_telemetry(
        db_pool,
        turn_id=f"{session_id}:turn:{uuid4()}",
        session_id=session_id,
        learner_id=learner_id,
        curriculum_id=curriculum_id,
        mode="learn",
        status="response",
        turn_latency_ms=1200,
        agent_latencies={"navigator": 140, "pedagogy": 900},
        navigator_fallback_used=False,
        legality_reject=False,
        safety_rewrite_attempts=1,
        safety_rewrite_final_pass=True,
        replay_validation_failure=False,
    )
    await store.record_runtime_turn_telemetry(
        db_pool,
        turn_id=f"{session_id}:turn:{uuid4()}",
        session_id=session_id,
        learner_id=learner_id,
        curriculum_id=curriculum_id,
        mode="learn",
        status="error",
        error_code="no_legal_move",
        turn_latency_ms=800,
        agent_latencies={"navigator": 90},
        navigator_fallback_used=True,
        legality_reject=True,
        safety_rewrite_attempts=0,
        safety_rewrite_final_pass=None,
        replay_validation_failure=False,
    )

    summary = await store.fetch_turn_metrics_summary(db_pool, since_hours=24)
    assert summary["telemetry_turns"] == 2
    assert summary["response_turns"] == 1
    assert summary["error_turns"] == 1
    assert summary["legality_reject_count"] == 1
    assert summary["safety_rewrite_turns"] == 1
    assert summary["navigator_fallback_rate"] == pytest.approx(0.5)
    assert summary["agent_latency_ms_avg"]["navigator"] == pytest.approx(115.0)
    assert summary["avg_turn_latency_ms"] == pytest.approx(1000.0)

    by_mode = {row["mode"]: row for row in summary["by_mode"]}
    assert "learn" in by_mode
    assert by_mode["learn"]["telemetry_turns"] == 2
    assert by_mode["learn"]["response_turns"] == 1
    assert by_mode["learn"]["error_turns"] == 1
    assert by_mode["learn"]["legality_reject_count"] == 1


@pytest.mark.asyncio
async def test_runtime_slo_dashboard_reports_error_budget_and_burn_rates(db_pool) -> None:
    user = await store.create_user(db_pool, "SLO User")
    ids = await store.bootstrap_default_session(
        db_pool,
        user_id=UUID(str(user["id"])),
        subject="Algebra Foundations",
    )
    session_id = UUID(str(ids["session_id"]))
    curriculum_id = UUID(str(ids["domain_id"]))
    learner_id = UUID(str(user["id"]))

    for idx in range(20):
        await store.record_runtime_turn_telemetry(
            db_pool,
            turn_id=f"{session_id}:turn:slo:{idx}:{uuid4()}",
            session_id=session_id,
            learner_id=learner_id,
            curriculum_id=curriculum_id,
            mode="practice",
            status="response" if idx < 15 else "error",
            error_code=None if idx < 15 else ("internal_error" if idx % 2 == 0 else "no_legal_move"),
            turn_latency_ms=900 + idx * 10,
            agent_latencies={"navigator": 120 + idx, "pedagogy": 800 + idx * 2},
            navigator_fallback_used=idx % 3 == 0,
            legality_reject=idx % 5 == 0,
            safety_rewrite_attempts=1 if idx % 4 == 0 else 0,
            safety_rewrite_final_pass=(idx % 4 == 0) or None,
            replay_validation_failure=(idx == 19),
        )

    dashboard = await store.fetch_runtime_slo_dashboard(db_pool, since_hours=24)
    assert dashboard["accepted_turns"] == 20
    assert dashboard["response_turns"] == 15
    assert dashboard["error_turns"] == 5
    assert dashboard["turn_success_rate"] == pytest.approx(75.0)
    assert dashboard["turn_availability"] < 99.5
    assert dashboard["replay_validation_pass_rate"] == pytest.approx(95.0)
    assert isinstance(dashboard["threshold_breaches"], list)
    assert any(item["metric"] == "turn_success_rate" for item in dashboard["threshold_breaches"])
    assert "navigator" in dashboard["agent_latency_ms_p95"]
    assert dashboard["error_budget"]["monthly_accepted_turns"] == 20
    assert dashboard["error_budget"]["success_failures_30d"] == 5
    assert len(dashboard["error_budget"]["burn_windows"]) == 3


@pytest.mark.asyncio
async def test_migration_artifact_persistence_for_shadow_runs(db_pool) -> None:
    persisted = await store.persist_migration_artifact(
        db_pool,
        artifact_type="shadow_comparison_run",
        batch_key="shadow-batch-42",
        payload={
            "result": {
                "compared_turns": 123,
                "hard_divergence_count": 0,
                "weighted_soft_divergence_rate_pct": 0.4,
                "switch_eligible": False,
            }
        },
    )
    assert persisted["artifact_id"]
    assert persisted["artifact_type"] == "shadow_comparison_run"
    assert persisted["batch_key"] == "shadow-batch-42"

    runs = await store.list_migration_artifacts(
        db_pool,
        artifact_type="shadow_comparison_run",
        limit=10,
    )
    assert len(runs) >= 1
    first = runs[0]
    assert first["artifact_type"] == "shadow_comparison_run"
    assert isinstance(first["payload"], dict)


@pytest.mark.asyncio
async def test_governance_latitude_metrics_aggregate_trace_signals_and_patch_expiry(db_pool) -> None:
    learner_id = "gov-user-1"
    curriculum_id = "gov-curriculum-1"

    await append_timeline_trace(
        db_pool,
        learner_id=learner_id,
        curriculum_id=curriculum_id,
        current_curriculum_version=1,
        trace_payload={
            "trace_id": "trace-gov-1",
            "resolution": {
                "extensions": {
                    "navigator": {
                        "selected_node": "n-2",
                        "selection_source": "agent",
                        "deterministic_ranked_candidates": [
                            {"node_id": "n-1", "score": 0.9},
                            {"node_id": "n-2", "score": 0.8},
                        ],
                    }
                }
            },
        },
    )
    await append_timeline_trace(
        db_pool,
        learner_id=learner_id,
        curriculum_id=curriculum_id,
        current_curriculum_version=1,
        trace_payload={
            "trace_id": "trace-gov-2",
            "resolution": {
                "extensions": {
                    "bridge": {
                        "step_decisions": [
                            {
                                "selected_node": "b-1",
                                "selection_source": "agent",
                                "deterministic_ranked_candidates": [{"node_id": "b-1", "score": 0.7}],
                            },
                            {
                                "selected_node": "b-2",
                                "selection_source": "deterministic_fallback",
                                "deterministic_ranked_candidates": [{"node_id": "b-2", "score": 0.6}],
                            },
                        ]
                    }
                }
            },
        },
    )

    await store.persist_migration_artifact(
        db_pool,
        artifact_type="temporary_policy_patch",
        payload={
            "owner": "ops",
            "reason": "temp mitigation",
            "expiry_date": "2026-02-23T00:00:00Z",
        },
    )

    metrics = await store.fetch_governance_latitude_metrics(
        db_pool,
        since_days=30,
        min_daily_decisions=1,
    )
    assert metrics["eligible_decisions"] == 3
    assert metrics["bridge_eligible_decisions"] == 2
    assert metrics["agent_override_events"] == 1
    assert metrics["bridge_agent_selection_events"] == 1
    assert metrics["deterministic_fallback_events"] == 1
    assert metrics["agent_override_rate"] == pytest.approx(1.0 / 3.0)
    assert metrics["bridge_agent_selection_rate"] == pytest.approx(0.5)
    assert metrics["patch_expiry"]["tracked_patches"] >= 1
