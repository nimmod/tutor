from __future__ import annotations

from uuid import UUID

from app import llm
from app.llm import OpenAILLMService, OllamaLLMService, StubLLMService, build_llm_service
from app.schemas import DialogueTurn, TurnBrief


def _brief() -> TurnBrief:
    return TurnBrief(
        domain_name="General Reasoning",
        age_band="adult",
        ability_level="intermediate",
        writing_fluency="developing",
        cognitive_style="mixed",
        current_objective=UUID("10000000-0000-0000-0000-000000000001"),
        current_objective_name="Inference",
        active_mode="CONCEPTUAL",
        mastery_snapshot={},
        recent_outcomes=[],
        recent_errors=[],
        scaffolding_level=1,
        fatigue_level=0.1,
        demand_level="L2",
        response_contract={
            "demand_level": "L2",
            "response_type": "short explanation",
            "target_length": "2-3 sentences",
            "structure": "direct answer plus brief support",
            "required_elements": ["direct answer", "supporting reason or example"],
            "prompt_hint": "Reply in 2-3 sentences and include one supporting example.",
            "downshift_applied": False,
            "rationale": "mode=CONCEPTUAL",
        },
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
        mode="FACTUAL",
    )

    assert result.outcome == "SUCCESS"
    assert result.suggested_next_action == "ADVANCE"
    assert 0.0 <= result.format_adherence_score <= 1.0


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
        mode="FACTUAL",
    )
    assert result.outcome == "SUCCESS"
    assert result.suggested_next_action == "ADVANCE"
    assert 0.0 <= result.confidence_score <= 1.0


def test_stub_bootstrap_prompt_is_tutor_led() -> None:
    service = StubLLMService()
    text = service.generate_tutor_response(
        mode="DIAGNOSTIC",
        turn_brief=_brief(),
        message="",
        signal="BOOTSTRAP",
    )
    assert "Teach:" in text
    assert "Check:" in text
    assert "Work:" in text
    assert "Done when:" in text
    assert "Next:" in text
    assert "Expected response shape:" in text
    assert "You wrote" not in text


def test_stub_non_fatigue_response_surfaces_shape_and_mode_template() -> None:
    service = StubLLMService()
    text = service.generate_tutor_response(
        mode="ADVERSARIAL",
        turn_brief=_brief(),
        message="Here is my draft answer.",
        signal=None,
    )
    assert "Expected response shape:" in text
    assert "Feedback:" in text
    assert "Teach:" in text
    assert "Check:" in text
    assert "Work:" in text
    assert "Done when:" in text
    assert "Next:" in text
    assert "counterargument" in text.lower()


def test_prompt_generate_includes_contract_and_mode_template() -> None:
    brief = _brief().model_copy(
        update={"cognitive_style": "Teach me with artifacts, map first, then checkpoints."}
    )
    prompt = llm._prompt_generate(
        mode="FORMAL_REASONING",
        turn_brief=brief,
        message="I think this follows logically.",
        signal=None,
    )
    assert "Response contract:" in prompt
    assert "Mode template guidance:" in prompt
    assert "Domain: General Reasoning" in prompt
    assert "Objective: Inference" in prompt
    assert "Expected response shape:" in prompt
    assert "Use EXACT section headings in this order:" in prompt
    assert "Done when:" in prompt
    assert "Learner cognitive-style brief:" in prompt


def test_prompt_generate_rotates_subtopic_when_recent_mentions_councils() -> None:
    brief = _brief().model_copy(
        update={
            "domain_name": "Foundational Buddhist concepts",
            "current_objective_name": "Foundational Buddhist concepts: Historical Development",
            "recent_dialogue": [
                DialogueTurn(role="tutor", content="We just covered early Buddhist councils."),
                DialogueTurn(role="learner", content="Tell me more about the councils."),
            ],
        }
    )
    prompt = llm._prompt_generate(
        mode="CONCEPTUAL",
        turn_brief=brief,
        message="I think the councils were important.",
        signal=None,
    )
    assert "Subtopic target for this turn:" in prompt
    assert "early Buddhist councils" not in prompt.split("Subtopic target for this turn:")[1].split("\n")[0]


def test_prompt_generate_bootstrap_constrains_generic_output() -> None:
    prompt = llm._prompt_generate(
        mode="DIAGNOSTIC",
        turn_brief=_brief(),
        message="",
        signal="BOOTSTRAP",
    )
    assert "do not use generic stock examples unrelated to them" in prompt
    assert "Check must be exactly one question sentence." in prompt


def test_stub_evaluate_turn_returns_rubric_dimensions() -> None:
    service = StubLLMService()
    result = service.evaluate_turn(
        exercised_concepts=[UUID("10000000-0000-0000-0000-000000000001")],
        intent="SUBMIT_ANSWER",
        signal=None,
        message="First, define the claim. Next, support it with evidence and conclude clearly.",
        mode="CONCEPTUAL",
        response_contract=_brief().response_contract,
    )
    assert result.outcome in {"SUCCESS", "PARTIAL", "FAIL"}
    assert 0.0 <= result.correctness_score <= 1.0
    assert 0.0 <= result.format_adherence_score <= 1.0
    assert 0.0 <= result.completeness_score <= 1.0
    assert 0.0 <= result.structure_score <= 1.0
    assert 0.0 <= result.reasoning_clarity_score <= 1.0
    assert 0.0 <= result.evidence_use_score <= 1.0
    assert 0.0 <= result.confidence_score <= 1.0


def test_stub_evaluate_turn_fatigue_sets_low_stamina_guardrail() -> None:
    service = StubLLMService()
    result = service.evaluate_turn(
        exercised_concepts=[UUID("10000000-0000-0000-0000-000000000001")],
        intent="META",
        signal="FATIGUE",
        message="",
        mode="FACTUAL",
        response_contract=_brief().response_contract,
    )
    assert result.low_stamina_guardrail is True
    assert result.downshift_recommended is True
