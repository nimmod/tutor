from __future__ import annotations

from uuid import UUID

from app.llm import OpenAILLMService, OllamaLLMService, StubLLMService, build_llm_service
from app.schemas import TurnBrief


def _brief() -> TurnBrief:
    return TurnBrief(
        age_band="adult",
        current_objective=UUID("10000000-0000-0000-0000-000000000001"),
        active_mode="CONCEPTUAL",
        mastery_snapshot={},
        recent_errors=[],
        scaffolding_level=1,
        fatigue_level=0.1,
        recent_dialogue=[],
    )


def test_build_llm_service_stub_default() -> None:
    service = build_llm_service(
        provider="stub",
        openai_api_key=None,
        openai_base_url="https://api.openai.com/v1",
        openai_model="gpt-4.1-mini",
        openai_timeout_seconds=10.0,
        ollama_base_url="http://127.0.0.1:11434",
        ollama_model="llama3.1:8b",
        ollama_timeout_seconds=10.0,
    )
    assert isinstance(service, StubLLMService)


def test_build_llm_service_ollama() -> None:
    service = build_llm_service(
        provider="ollama",
        openai_api_key=None,
        openai_base_url="https://api.openai.com/v1",
        openai_model="gpt-4.1-mini",
        openai_timeout_seconds=10.0,
        ollama_base_url="http://127.0.0.1:11434",
        ollama_model="llama3.1:8b",
        ollama_timeout_seconds=10.0,
    )
    assert isinstance(service, OllamaLLMService)


def test_build_llm_service_openai() -> None:
    service = build_llm_service(
        provider="openai",
        openai_api_key="sk-test",
        openai_base_url="https://api.openai.com/v1",
        openai_model="gpt-4.1-mini",
        openai_timeout_seconds=10.0,
        ollama_base_url="http://127.0.0.1:11434",
        ollama_model="llama3.1:8b",
        ollama_timeout_seconds=10.0,
    )
    assert isinstance(service, OpenAILLMService)


def test_build_llm_service_openai_without_key_falls_back() -> None:
    service = build_llm_service(
        provider="openai",
        openai_api_key=None,
        openai_base_url="https://api.openai.com/v1",
        openai_model="gpt-4.1-mini",
        openai_timeout_seconds=10.0,
        ollama_base_url="http://127.0.0.1:11434",
        ollama_model="llama3.1:8b",
        ollama_timeout_seconds=10.0,
    )
    assert isinstance(service, StubLLMService)


def test_ollama_generation_falls_back_when_request_fails(monkeypatch) -> None:
    service = OllamaLLMService(
        base_url="http://127.0.0.1:11434",
        model="llama3.1:8b",
        timeout_seconds=5.0,
        fallback=StubLLMService(),
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(service, "_ollama_generate", boom)

    text = service.generate_tutor_response(
        mode="CONCEPTUAL",
        turn_brief=_brief(),
        message="Explain by analogy",
        signal=None,
    )

    assert "Mode: CONCEPTUAL" in text


def test_ollama_evaluate_parses_valid_json(monkeypatch) -> None:
    service = OllamaLLMService(
        base_url="http://127.0.0.1:11434",
        model="llama3.1:8b",
        timeout_seconds=5.0,
        fallback=StubLLMService(),
    )

    monkeypatch.setattr(
        service,
        "_ollama_generate",
        lambda *_args, **_kwargs: '{"outcome":"SUCCESS","error_type":null,"suggested_next_action":"ADVANCE"}',
    )

    result = service.evaluate_turn(
        exercised_concepts=[UUID("10000000-0000-0000-0000-000000000001")],
        intent="SUBMIT_ANSWER",
        signal=None,
        message="Long answer",
    )

    assert result.outcome == "SUCCESS"
    assert result.suggested_next_action == "ADVANCE"


def test_openai_generation_falls_back_when_request_fails(monkeypatch) -> None:
    service = OpenAILLMService(
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        model="gpt-4.1-mini",
        timeout_seconds=5.0,
        fallback=StubLLMService(),
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(service, "_chat_completion", boom)

    text = service.generate_tutor_response(
        mode="CONCEPTUAL",
        turn_brief=_brief(),
        message="Explain by analogy",
        signal=None,
    )

    assert "Mode: CONCEPTUAL" in text


def test_openai_evaluate_parses_valid_json(monkeypatch) -> None:
    service = OpenAILLMService(
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        model="gpt-4.1-mini",
        timeout_seconds=5.0,
        fallback=StubLLMService(),
    )
    monkeypatch.setattr(
        service,
        "_chat_completion",
        lambda **_kwargs: '{"outcome":"SUCCESS","error_type":null,"suggested_next_action":"ADVANCE"}',
    )

    result = service.evaluate_turn(
        exercised_concepts=[UUID("10000000-0000-0000-0000-000000000001")],
        intent="SUBMIT_ANSWER",
        signal=None,
        message="Long answer",
    )
    assert result.outcome == "SUCCESS"
    assert result.suggested_next_action == "ADVANCE"


def test_stub_bootstrap_prompt_is_tutor_led() -> None:
    service = StubLLMService()
    text = service.generate_tutor_response(
        mode="DIAGNOSTIC",
        turn_brief=_brief(),
        message="",
        signal="BOOTSTRAP",
    )
    assert "Let's begin" in text
    assert "You wrote" not in text
