from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from uuid import UUID

from app.schemas import EvaluationResult, TurnBrief

logger = logging.getLogger(__name__)

ALLOWED_INTENTS = {"SUBMIT_ANSWER", "CLARIFICATION", "META"}
ALLOWED_MODES = {
    "DIAGNOSTIC",
    "FACTUAL",
    "CONCEPTUAL",
    "FORMAL_REASONING",
    "EXPRESSION",
    "COLLABORATIVE",
    "ADVERSARIAL",
}
ALLOWED_OUTCOMES = {"SUCCESS", "PARTIAL", "FAIL"}


class LLMService(Protocol):
    def classify_intent(self, message: str, signal: str | None) -> str: ...

    def select_mode(self, turn_brief: TurnBrief, message: str, signal: str | None) -> str: ...

    def generate_tutor_response(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> str: ...

    def evaluate_turn(
        self,
        exercised_concepts: list[UUID],
        intent: str,
        signal: str | None,
        message: str,
        mode: str,
        response_contract: dict[str, Any] | None = None,
    ) -> EvaluationResult: ...


class StubLLMService:
    def classify_intent(self, message: str, signal: str | None) -> str:
        if signal == "FATIGUE":
            return "META"
        trimmed = message.strip()
        if not trimmed:
            return "META"
        if trimmed.endswith("?"):
            return "CLARIFICATION"
        return "SUBMIT_ANSWER"

    def select_mode(self, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
        if turn_brief.active_mode == "DIAGNOSTIC":
            return "DIAGNOSTIC"
        if signal == "FATIGUE":
            return "CONCEPTUAL"
        if any(token in message.lower() for token in ["prove", "therefore", "logic"]):
            return "FORMAL_REASONING"
        if any(token in message.lower() for token in ["example", "analogy", "explain"]):
            return "CONCEPTUAL"
        return "FACTUAL"

    def generate_tutor_response(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> str:
        objective = str(turn_brief.current_objective) if turn_brief.current_objective else "current concept"
        context_prefix = ""
        if turn_brief.subject_context:
            context_line = turn_brief.subject_context.replace("\n", " | ")
            context_prefix = f"Context: {context_line}. "
        expected_shape = _expected_response_shape(turn_brief)
        mode_template = _mode_template_line(mode)
        shape_prefix = f"Expected response shape: {expected_shape}. " if expected_shape else ""
        if signal == "BOOTSTRAP":
            return (
                f"Mode: {mode}. Objective: {objective}. {context_prefix}"
                f"{shape_prefix}"
                f"First task: {mode_template}"
            )
        if signal == "FATIGUE":
            return (
                f"Mode: {mode}. We will downshift the task on {objective}. "
                "Expected response shape: one short sentence. "
                "Start with one short step and focus on correctness, not speed."
            )
        trimmed = message.strip() or "No learner input received"
        return (
            f"Mode: {mode}. Objective: {objective}. {context_prefix}"
            f"{shape_prefix}"
            f"You wrote: '{trimmed}'. "
            f"Next task: {mode_template}"
        )

    def evaluate_turn(
        self,
        exercised_concepts: list[UUID],
        intent: str,
        signal: str | None,
        message: str,
        mode: str,
        response_contract: dict[str, Any] | None = None,
    ) -> EvaluationResult:
        rubric = _deterministic_rubric(message, response_contract, signal=signal, intent=intent)
        return EvaluationResult(
            concepts_exercised=exercised_concepts,
            outcome=rubric["outcome"],
            error_type=rubric["error_type"],
            suggested_next_action=rubric["suggested_next_action"],
            correctness_score=rubric["correctness_score"],
            format_adherence_score=rubric["format_adherence_score"],
            completeness_score=rubric["completeness_score"],
            structure_score=rubric["structure_score"],
            reasoning_clarity_score=rubric["reasoning_clarity_score"],
            evidence_use_score=rubric["evidence_use_score"],
            confidence_score=rubric["confidence_score"],
            low_stamina_guardrail=rubric["low_stamina_guardrail"],
            downshift_recommended=rubric["downshift_recommended"],
            scored_at=datetime.now(UTC),
        )


class OllamaLLMService:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        timeout_seconds: float,
        fallback: LLMService,
    ) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.fallback = fallback

    def classify_intent(self, message: str, signal: str | None) -> str:
        # Deterministic/cheap classification preserves one foreground generation call.
        return self.fallback.classify_intent(message, signal)

    def select_mode(self, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
        # Deterministic mode pre-selection preserves bounded foreground behavior.
        return self.fallback.select_mode(turn_brief, message, signal)

    def generate_tutor_response(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> str:
        try:
            prompt = _prompt_generate(mode, turn_brief, message, signal)
            text = self._ollama_generate(prompt, system=_system_generate())
            cleaned = text.strip()
            if cleaned:
                return cleaned
            raise ValueError("Empty generation response")
        except Exception:
            logger.exception("Ollama generation failed; falling back to stub output")
            return self.fallback.generate_tutor_response(mode, turn_brief, message, signal)

    def evaluate_turn(
        self,
        exercised_concepts: list[UUID],
        intent: str,
        signal: str | None,
        message: str,
        mode: str,
        response_contract: dict[str, Any] | None = None,
    ) -> EvaluationResult:
        if signal == "FATIGUE" or intent in {"CLARIFICATION", "META"}:
            return self.fallback.evaluate_turn(
                exercised_concepts,
                intent,
                signal,
                message,
                mode,
                response_contract,
            )

        try:
            prompt = _prompt_evaluate(message, mode=mode, response_contract=response_contract)
            raw = self._ollama_generate(prompt, system=_system_evaluate())
            parsed = _parse_json_dict(raw)
            outcome = str(parsed.get("outcome", "")).upper()
            error_type = parsed.get("error_type")
            next_action = str(parsed.get("suggested_next_action", "RETEACH")).upper()

            if outcome not in ALLOWED_OUTCOMES:
                raise ValueError(f"Invalid outcome: {outcome}")
            if next_action not in {"ADVANCE", "RETEACH"}:
                next_action = "RETEACH"
            if error_type is not None:
                error_type = str(error_type).upper()

            rubric = _merge_evaluation_rubric(
                parsed=parsed,
                message=message,
                response_contract=response_contract,
                signal=signal,
                intent=intent,
            )
            return EvaluationResult(
                concepts_exercised=exercised_concepts,
                outcome=outcome,
                error_type=error_type,
                suggested_next_action=next_action,
                correctness_score=rubric["correctness_score"],
                format_adherence_score=rubric["format_adherence_score"],
                completeness_score=rubric["completeness_score"],
                structure_score=rubric["structure_score"],
                reasoning_clarity_score=rubric["reasoning_clarity_score"],
                evidence_use_score=rubric["evidence_use_score"],
                confidence_score=rubric["confidence_score"],
                low_stamina_guardrail=rubric["low_stamina_guardrail"],
                downshift_recommended=rubric["downshift_recommended"],
                scored_at=datetime.now(UTC),
            )
        except Exception:
            logger.exception("Ollama evaluation failed; falling back to stub evaluation")
            return self.fallback.evaluate_turn(
                exercised_concepts,
                intent,
                signal,
                message,
                mode,
                response_contract,
            )

    def _ollama_generate(self, prompt: str, *, system: str) -> str:
        url = urljoin(self.base_url, "api/generate")
        payload = {
            "model": self.model,
            "system": system,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.2},
        }
        request = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except (HTTPError, URLError, TimeoutError) as exc:
            raise RuntimeError(f"Ollama request failed: {exc}") from exc

        envelope = _parse_json_dict(raw)
        text = envelope.get("response")
        if not isinstance(text, str):
            raise ValueError("Ollama response missing 'response' text")
        return text


class OpenAILLMService:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float,
        fallback: LLMService,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/") + "/"
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.fallback = fallback

    def classify_intent(self, message: str, signal: str | None) -> str:
        # Deterministic/cheap classification preserves one foreground generation call.
        return self.fallback.classify_intent(message, signal)

    def select_mode(self, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
        # Deterministic mode pre-selection preserves bounded foreground behavior.
        return self.fallback.select_mode(turn_brief, message, signal)

    def generate_tutor_response(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> str:
        try:
            prompt = _prompt_generate(mode, turn_brief, message, signal)
            text = self._chat_completion(
                system=_system_generate(),
                prompt=prompt,
                json_mode=False,
            )
            cleaned = text.strip()
            if cleaned:
                return cleaned
            raise ValueError("Empty OpenAI generation response")
        except Exception:
            logger.exception("OpenAI generation failed; falling back to stub output")
            return self.fallback.generate_tutor_response(mode, turn_brief, message, signal)

    def evaluate_turn(
        self,
        exercised_concepts: list[UUID],
        intent: str,
        signal: str | None,
        message: str,
        mode: str,
        response_contract: dict[str, Any] | None = None,
    ) -> EvaluationResult:
        if signal == "FATIGUE" or intent in {"CLARIFICATION", "META"}:
            return self.fallback.evaluate_turn(
                exercised_concepts,
                intent,
                signal,
                message,
                mode,
                response_contract,
            )

        try:
            raw = self._chat_completion(
                system=_system_evaluate(),
                prompt=_prompt_evaluate(message, mode=mode, response_contract=response_contract),
                json_mode=True,
            )
            parsed = _parse_json_dict(raw)
            outcome = str(parsed.get("outcome", "")).upper()
            error_type = parsed.get("error_type")
            next_action = str(parsed.get("suggested_next_action", "RETEACH")).upper()

            if outcome not in ALLOWED_OUTCOMES:
                raise ValueError(f"Invalid outcome: {outcome}")
            if next_action not in {"ADVANCE", "RETEACH"}:
                next_action = "RETEACH"
            if error_type is not None:
                error_type = str(error_type).upper()

            rubric = _merge_evaluation_rubric(
                parsed=parsed,
                message=message,
                response_contract=response_contract,
                signal=signal,
                intent=intent,
            )
            return EvaluationResult(
                concepts_exercised=exercised_concepts,
                outcome=outcome,
                error_type=error_type,
                suggested_next_action=next_action,
                correctness_score=rubric["correctness_score"],
                format_adherence_score=rubric["format_adherence_score"],
                completeness_score=rubric["completeness_score"],
                structure_score=rubric["structure_score"],
                reasoning_clarity_score=rubric["reasoning_clarity_score"],
                evidence_use_score=rubric["evidence_use_score"],
                confidence_score=rubric["confidence_score"],
                low_stamina_guardrail=rubric["low_stamina_guardrail"],
                downshift_recommended=rubric["downshift_recommended"],
                scored_at=datetime.now(UTC),
            )
        except Exception:
            logger.exception("OpenAI evaluation failed; falling back to stub evaluation")
            return self.fallback.evaluate_turn(
                exercised_concepts,
                intent,
                signal,
                message,
                mode,
                response_contract,
            )

    def _chat_completion(self, *, system: str, prompt: str, json_mode: bool) -> str:
        url = urljoin(self.base_url, "chat/completions")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        request = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except (HTTPError, URLError, TimeoutError) as exc:
            raise RuntimeError(f"OpenAI request failed: {exc}") from exc

        envelope = _parse_json_dict(raw)
        choices = envelope.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("OpenAI response missing choices")
        message = choices[0].get("message", {})
        content = message.get("content")

        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            if parts:
                return "".join(parts)
        raise ValueError("OpenAI response missing text content")



def build_llm_service(
    *,
    provider: str,
    openai_api_key: str | None,
    openai_base_url: str,
    openai_model: str,
    openai_timeout_seconds: float,
    ollama_base_url: str,
    ollama_model: str,
    ollama_timeout_seconds: float,
) -> LLMService:
    normalized = provider.strip().lower()
    fallback = StubLLMService()

    if normalized in {"", "stub"}:
        return fallback
    if normalized == "openai":
        if not openai_api_key:
            logger.warning("LLM_PROVIDER=openai but OPENAI_API_KEY is missing; using stub provider")
            return fallback
        return OpenAILLMService(
            api_key=openai_api_key,
            base_url=openai_base_url,
            model=openai_model,
            timeout_seconds=openai_timeout_seconds,
            fallback=fallback,
        )
    if normalized == "ollama":
        return OllamaLLMService(
            base_url=ollama_base_url,
            model=ollama_model,
            timeout_seconds=ollama_timeout_seconds,
            fallback=fallback,
        )

    logger.warning("Unknown LLM provider '%s'; using stub provider", provider)
    return fallback



def _parse_json_dict(text: str) -> dict[str, Any]:
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object")
    return parsed



def _system_generate() -> str:
    return (
        "You are a deterministic tutoring assistant. Keep responses concise, specific, and instructional. "
        "Do not include scoring math."
    )



def _prompt_generate(mode: str, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
    objective = str(turn_brief.current_objective) if turn_brief.current_objective else "current concept"
    recent = [f"{turn.role}: {turn.content}" for turn in turn_brief.recent_dialogue]
    recent_block = "\\n".join(recent) if recent else "(none)"
    subject_context = turn_brief.subject_context or "(none)"
    cognitive_style = turn_brief.cognitive_style.strip() or "mixed"
    response_contract = turn_brief.response_contract or {}
    contract_block = _format_contract_block(response_contract)
    mode_template = _mode_template_line(mode)
    expected_shape = _expected_response_shape(turn_brief) or "short explanation"

    mode_instruction = (
        f"Mode template guidance: {mode_template}\\n"
        "Use this template explicitly in the tutor task."
    )
    bootstrap_instruction = ""
    output_shape_instruction = (
        "Begin your response with 'Expected response shape: ...' using the contract details."
    )
    style_instruction = (
        "Cognitive-style brief: treat it as binding and reflect it directly in your task framing."
    )
    if signal == "BOOTSTRAP":
        bootstrap_instruction = (
            "This is the first tutor message in a new session. "
            "Do not mention missing learner input. "
            f"Give one concise opening prompt/question to start the lesson, and set a clear first expectation: {expected_shape}."
        )
    elif signal == "FATIGUE":
        output_shape_instruction = (
            "Do not enforce the full contract; downshift to one short step with low load."
        )

    return (
        f"Mode: {mode}\\n"
        f"Objective: {objective}\\n"
        f"Demand level: {turn_brief.demand_level}\\n"
        f"Response contract:\\n{contract_block}\\n"
        f"Learner cognitive-style brief:\\n{cognitive_style}\\n"
        f"Subject context:\\n{subject_context}\\n"
        f"Fatigue signal: {signal or 'NONE'}\\n"
        f"Learner message: {message or '(empty)'}\\n"
        f"Recent dialogue:\\n{recent_block}\\n\\n"
        f"{mode_instruction}\\n"
        f"{output_shape_instruction}\\n"
        f"{style_instruction}\\n"
        f"{bootstrap_instruction}\\n"
        "Write one tutor response that: (1) advances the objective, (2) is clear and short, "
        "(3) uses the mode template, (4) ends with a concrete next check or prompt."
    )



def _system_evaluate() -> str:
    return (
        "You are an evaluator that returns strict JSON only. "
        "Never include markdown or prose, only a single JSON object."
    )



def _prompt_evaluate(
    message: str,
    *,
    mode: str,
    response_contract: dict[str, Any] | None,
) -> str:
    contract_block = _format_contract_block(response_contract or {})
    return (
        "Evaluate learner response quality and return JSON with keys: "
        "outcome, error_type, suggested_next_action, correctness_score, format_adherence_score, "
        "completeness_score, structure_score, reasoning_clarity_score, evidence_use_score, confidence_score, "
        "low_stamina_guardrail, downshift_recommended. "
        "Allowed outcome: SUCCESS, PARTIAL, FAIL. "
        "Allowed suggested_next_action: ADVANCE, RETEACH. "
        "All score fields must be between 0 and 1. "
        "If no clear error, set error_type to null. "
        f"Mode: {mode}. "
        f"Response contract:\n{contract_block}\n"
        f"Learner message: {message!r}"
    )


def _merge_evaluation_rubric(
    *,
    parsed: dict[str, Any],
    message: str,
    response_contract: dict[str, Any] | None,
    signal: str | None,
    intent: str,
) -> dict[str, Any]:
    baseline = _deterministic_rubric(message, response_contract, signal=signal, intent=intent)
    rubric = dict(baseline)
    for key in (
        "correctness_score",
        "format_adherence_score",
        "completeness_score",
        "structure_score",
        "reasoning_clarity_score",
        "evidence_use_score",
        "confidence_score",
    ):
        if key in parsed:
            rubric[key] = _as_score(parsed.get(key), baseline[key])

    if "low_stamina_guardrail" in parsed:
        rubric["low_stamina_guardrail"] = bool(parsed.get("low_stamina_guardrail"))
    if "downshift_recommended" in parsed:
        rubric["downshift_recommended"] = bool(parsed.get("downshift_recommended"))
    return rubric


def _deterministic_rubric(
    message: str,
    response_contract: dict[str, Any] | None,
    *,
    signal: str | None,
    intent: str,
) -> dict[str, Any]:
    trimmed = message.strip()
    words = [token for token in trimmed.replace("\n", " ").split(" ") if token]
    word_count = len(words)
    sentence_count = _sentence_count(trimmed)

    if signal == "FATIGUE" or intent in {"CLARIFICATION", "META"}:
        return {
            "outcome": "PARTIAL",
            "error_type": None,
            "suggested_next_action": "RETEACH",
            "correctness_score": 0.5,
            "format_adherence_score": 0.7,
            "completeness_score": 0.4,
            "structure_score": 0.5,
            "reasoning_clarity_score": 0.5,
            "evidence_use_score": 0.3,
            "confidence_score": 0.45,
            "low_stamina_guardrail": True,
            "downshift_recommended": True,
        }

    if word_count >= 30:
        outcome = "SUCCESS"
        correctness = 0.82
    elif word_count >= 12:
        outcome = "PARTIAL"
        correctness = 0.58
    else:
        outcome = "FAIL"
        correctness = 0.28

    min_sent, max_sent = _expected_sentence_band(response_contract)
    if min_sent <= sentence_count <= max_sent:
        format_score = 0.85
    elif sentence_count == 0:
        format_score = 0.1
    else:
        distance = min(abs(sentence_count - min_sent), abs(sentence_count - max_sent))
        format_score = _clamp_score(0.75 - (0.15 * distance))

    completeness = _clamp_score(min(1.0, word_count / 45.0))
    structure_markers = sum(
        1
        for marker in ("first", "next", "because", "therefore", "however", "finally")
        if marker in trimmed.lower()
    )
    structure = _clamp_score(0.25 + min(0.5, 0.15 * sentence_count) + min(0.25, 0.08 * structure_markers))
    reasoning = _clamp_score(0.25 + min(0.45, 0.08 * structure_markers) + min(0.3, 0.01 * word_count))

    evidence_markers = sum(
        1
        for marker in ("for example", "for instance", "evidence", "source", "according to", "%", "data")
        if marker in trimmed.lower()
    )
    evidence = _clamp_score(0.15 + min(0.75, 0.2 * evidence_markers))

    confidence = _clamp_score(
        (correctness * 0.35)
        + (format_score * 0.2)
        + (completeness * 0.15)
        + (structure * 0.15)
        + (reasoning * 0.1)
        + (evidence * 0.05)
    )
    low_stamina_guardrail = word_count < 6 or confidence < 0.35
    downshift_recommended = low_stamina_guardrail or format_score < 0.45 or confidence < 0.4
    next_action = "ADVANCE" if (correctness >= 0.75 and format_score >= 0.55) else "RETEACH"

    if correctness >= 0.7 and format_score < 0.45:
        error_type = "FORMAT"
    elif outcome == "SUCCESS":
        error_type = None
    else:
        error_type = "BOUNDARY"

    return {
        "outcome": outcome,
        "error_type": error_type,
        "suggested_next_action": next_action,
        "correctness_score": correctness,
        "format_adherence_score": format_score,
        "completeness_score": completeness,
        "structure_score": structure,
        "reasoning_clarity_score": reasoning,
        "evidence_use_score": evidence,
        "confidence_score": confidence,
        "low_stamina_guardrail": low_stamina_guardrail,
        "downshift_recommended": downshift_recommended,
    }


def _expected_sentence_band(response_contract: dict[str, Any] | None) -> tuple[int, int]:
    if not response_contract:
        return (2, 3)
    value = str(response_contract.get("target_length", "")).lower()
    if "1 sentence" in value:
        return (1, 1)
    if "2-3" in value:
        return (2, 3)
    if "4-6" in value:
        return (4, 6)
    if "8-12" in value:
        return (8, 12)
    return (2, 3)


def _sentence_count(text: str) -> int:
    if not text.strip():
        return 0
    count = sum(1 for token in text.replace("?", ".").replace("!", ".").split(".") if token.strip())
    return max(1, count)


def _as_score(value: Any, fallback: float) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return fallback
    return _clamp_score(numeric)


def _clamp_score(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _expected_response_shape(turn_brief: TurnBrief) -> str:
    if not turn_brief.response_contract:
        return ""
    response_type = str(turn_brief.response_contract.get("response_type", "")).strip()
    target_length = str(turn_brief.response_contract.get("target_length", "")).strip()
    structure = str(turn_brief.response_contract.get("structure", "")).strip()

    parts = [part for part in [response_type, target_length, structure] if part]
    return "; ".join(parts)


def _mode_template_line(mode: str) -> str:
    normalized = (mode or "").strip().upper()
    templates = {
        "DIAGNOSTIC": "Answer one concrete check question and include one reason.",
        "FACTUAL": "Give a concise explanation with one specific supporting detail.",
        "CONCEPTUAL": "Write one paragraph that explains the concept and includes one analogy or example.",
        "FORMAL_REASONING": "Present premises, inference steps, and a conclusion.",
        "EXPRESSION": "Write a coherent mini-essay with a clear opening, development, and closing.",
        "COLLABORATIVE": "Start with a brief outline, then draft the answer.",
        "ADVERSARIAL": "State a claim, then provide a counterargument and rebuttal.",
    }
    return templates.get(normalized, "Give a clear response with one supporting reason.")


def _format_contract_block(contract: dict[str, Any]) -> str:
    if not contract:
        return "(none)"

    level = str(contract.get("demand_level", "L2"))
    response_type = str(contract.get("response_type", "short explanation"))
    target_length = str(contract.get("target_length", "2-3 sentences"))
    structure = str(contract.get("structure", "direct answer plus brief support"))

    elements = contract.get("required_elements")
    if isinstance(elements, list):
        required = [str(item) for item in elements if isinstance(item, str) and item.strip()]
    else:
        required = []
    required_text = ", ".join(required) if required else "(none)"

    hint = contract.get("prompt_hint")
    hint_text = str(hint).strip() if isinstance(hint, str) else "(none)"
    return (
        f"level={level}\n"
        f"response_type={response_type}\n"
        f"target_length={target_length}\n"
        f"structure={structure}\n"
        f"required_elements={required_text}\n"
        f"prompt_hint={hint_text}"
    )
