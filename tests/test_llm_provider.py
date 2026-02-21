from __future__ import annotations

from uuid import UUID

import pytest

from app import llm
from app.llm import OpenAILLMService, OllamaLLMService, StubLLMService, build_llm_service
from app.schemas import DialogueTurn, LearnerProfile, TurnBrief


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


def _builder_kwargs() -> dict:
    return {
        "stage_key": "intake",
        "stage_title": "Intake",
        "stage_description": "Clarify scope and constraints.",
        "subject": "science_fundamentals",
        "profile": LearnerProfile(
            age_band="teen",
            ability_level="foundational",
            writing_fluency="emerging",
            cognitive_style="stepwise",
        ),
        "subject_context": None,
        "user_message": "Keep this short and explicit for a 13-year-old.",
        "stage_messages": [{"role": "user", "stage_key": "intake", "content": "Please make it simple."}],
        "latest_artifacts": {},
    }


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


def test_build_llm_service_openai_without_key_raises_when_strict_enabled() -> None:
    with pytest.raises(ValueError, match="OPENAI_API_KEY is missing"):
        build_llm_service(
            provider="openai",
            openai_api_key=None,
            openai_base_url="https://api.openai.com/v1",
            openai_model="gpt-4.1-mini",
            openai_timeout_seconds=10.0,
            ollama_base_url="http://127.0.0.1:11434",
            ollama_model="llama3.1:8b",
            ollama_timeout_seconds=10.0,
            strict_failures=True,
        )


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


def test_ollama_generation_raises_when_request_fails_in_strict_mode(monkeypatch) -> None:
    service = OllamaLLMService(
        base_url="http://127.0.0.1:11434",
        model="llama3.1:8b",
        timeout_seconds=5.0,
        fallback=StubLLMService(),
        strict_failures=True,
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(service, "_ollama_generate", boom)

    with pytest.raises(RuntimeError, match="offline"):
        service.generate_tutor_response(
            mode="CONCEPTUAL",
            turn_brief=_brief(),
            message="Explain by analogy",
            signal=None,
        )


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


def test_openai_generation_raises_when_request_fails_in_strict_mode(monkeypatch) -> None:
    service = OpenAILLMService(
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        model="gpt-4.1-mini",
        timeout_seconds=5.0,
        fallback=StubLLMService(),
        strict_failures=True,
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(service, "_chat_completion", boom)

    with pytest.raises(RuntimeError, match="offline"):
        service.generate_tutor_response(
            mode="CONCEPTUAL",
            turn_brief=_brief(),
            message="Explain by analogy",
            signal=None,
        )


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


def test_openai_builder_generation_falls_back_when_request_fails(monkeypatch) -> None:
    service = OpenAILLMService(
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        model="gpt-4.1-mini",
        timeout_seconds=5.0,
        fallback=StubLLMService(),
    )
    monkeypatch.setattr(service, "_chat_completion", lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("offline")))
    artifact = service.generate_builder_artifact(**_builder_kwargs())
    assert "summary" in artifact
    assert "content" in artifact
    assert "## Stage Goal" in artifact["content"]


def test_openai_builder_generation_raises_when_request_fails_in_strict_mode(monkeypatch) -> None:
    service = OpenAILLMService(
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        model="gpt-4.1-mini",
        timeout_seconds=5.0,
        fallback=StubLLMService(),
        strict_failures=True,
    )
    monkeypatch.setattr(service, "_chat_completion", lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("offline")))
    with pytest.raises(RuntimeError, match="offline"):
        service.generate_builder_artifact(**_builder_kwargs())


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
    assert "Learning path:" in text
    assert "Current step:" in text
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
    assert "Learning path:" in text
    assert "Current step:" in text
    assert "Done when:" in text
    assert "Next:" in text
    assert "counterargument" in text.lower()


def test_stub_work_instruction_respects_l1_target_length_for_contrast_action() -> None:
    service = StubLLMService()
    brief = _brief().model_copy(
        update={
            "response_contract": {
                "demand_level": "L1",
                "response_type": "targeted short answer",
                "target_length": "1 sentence",
                "structure": "one claim plus one reason",
                "required_elements": ["one concrete claim", "one supporting reason"],
                "prompt_hint": "Reply in 1 sentence with one claim and one reason.",
                "downshift_applied": True,
                "rationale": "fatigue_forced_l1",
            },
            "tutor_plan": {"action": "ASK_CONTRAST"},
        }
    )
    text = service.generate_tutor_response(
        mode="FACTUAL",
        turn_brief=brief,
        message="I compared two ideas.",
        signal=None,
    )
    assert "Expected response shape: targeted short answer; 1 sentence; one claim plus one reason." in text
    assert "Work: Write 1 sentence:" in text
    assert "2-3 sentences" not in text


def test_stub_low_load_profile_forces_one_sentence_work() -> None:
    service = StubLLMService()
    brief = _brief().model_copy(
        update={
            "age_band": "teen",
            "ability_level": "foundational",
            "writing_fluency": "emerging",
            "response_contract": {
                "demand_level": "L3",
                "response_type": "paragraph explanation",
                "target_length": "4-6 sentences",
                "structure": "topic statement, explanation, evidence/example, wrap-up",
                "required_elements": ["clear topic statement", "one concrete example", "short wrap-up"],
                "prompt_hint": "Write one paragraph (4-6 sentences) with a clear example.",
                "downshift_applied": False,
                "rationale": "mode=CONCEPTUAL",
            },
            "tutor_plan": {"action": "ASK_APPLICATION"},
        }
    )
    text = service.generate_tutor_response(
        mode="CONCEPTUAL",
        turn_brief=brief,
        message="I can apply this in class.",
        signal=None,
    )
    assert "Check: Where would you use Inference in real life?" in text
    assert "Work: Write 1 sentence: In ___, I would ___ because ___." in text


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
    assert "Learning path:" in prompt
    assert "Current step:" in prompt
    assert "Mode-switch policy:" in prompt
    assert "Done when:" in prompt
    assert "Learner cognitive-style brief:" in prompt


def test_prompt_generate_adds_low_load_constraints_for_teen_foundational() -> None:
    brief = _brief().model_copy(
        update={
            "age_band": "teen",
            "ability_level": "foundational",
            "writing_fluency": "emerging",
        }
    )
    prompt = llm._prompt_generate(
        mode="CONCEPTUAL",
        turn_brief=brief,
        message="Short answer",
        signal=None,
    )
    assert "Low-load profile (STRICT):" in prompt
    assert "Work must be one step only." in prompt
    assert "Avoid abstract phrasing and multi-clause instructions." in prompt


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


def test_prompt_generate_sets_current_step_from_mastery_snapshot() -> None:
    objective_id = UUID("10000000-0000-0000-0000-000000000001")
    brief = _brief().model_copy(update={"mastery_snapshot": {str(objective_id): 0.8}})
    prompt = llm._prompt_generate(
        mode="FACTUAL",
        turn_brief=brief,
        message="I think I understand this now.",
        signal=None,
    )
    assert "Current step target: Step 3/3 -" in prompt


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
