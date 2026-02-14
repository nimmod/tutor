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
        if signal == "BOOTSTRAP":
            return (
                f"Mode: {mode}. Objective: {objective}. {context_prefix}"
                "Let's begin: in 1-2 sentences, explain what this subject covers and why it matters."
            )
        if signal == "FATIGUE":
            return (
                f"Mode: {mode}. We will downshift the task on {objective}. "
                "Start with one short step and focus on correctness, not speed."
            )
        trimmed = message.strip() or "No learner input received"
        return (
            f"Mode: {mode}. Objective: {objective}. {context_prefix}"
            f"You wrote: '{trimmed}'. "
            "Next: answer one concrete check question, then we will decide whether to advance or reteach."
        )

    def evaluate_turn(
        self,
        exercised_concepts: list[UUID],
        intent: str,
        signal: str | None,
        message: str,
    ) -> EvaluationResult:
        if signal == "FATIGUE" or intent in {"CLARIFICATION", "META"}:
            return EvaluationResult(
                concepts_exercised=exercised_concepts,
                outcome="PARTIAL",
                error_type=None,
                suggested_next_action="RETEACH",
                scored_at=datetime.now(UTC),
            )

        size = len(message.strip())
        if size > 80:
            outcome = "SUCCESS"
        elif size > 25:
            outcome = "PARTIAL"
        else:
            outcome = "FAIL"

        error_type = None if outcome == "SUCCESS" else "BOUNDARY"
        next_action = "ADVANCE" if outcome == "SUCCESS" else "RETEACH"

        return EvaluationResult(
            concepts_exercised=exercised_concepts,
            outcome=outcome,
            error_type=error_type,
            suggested_next_action=next_action,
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
    ) -> EvaluationResult:
        if signal == "FATIGUE" or intent in {"CLARIFICATION", "META"}:
            return self.fallback.evaluate_turn(exercised_concepts, intent, signal, message)

        try:
            prompt = _prompt_evaluate(message)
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

            return EvaluationResult(
                concepts_exercised=exercised_concepts,
                outcome=outcome,
                error_type=error_type,
                suggested_next_action=next_action,
                scored_at=datetime.now(UTC),
            )
        except Exception:
            logger.exception("Ollama evaluation failed; falling back to stub evaluation")
            return self.fallback.evaluate_turn(exercised_concepts, intent, signal, message)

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
    ) -> EvaluationResult:
        if signal == "FATIGUE" or intent in {"CLARIFICATION", "META"}:
            return self.fallback.evaluate_turn(exercised_concepts, intent, signal, message)

        try:
            raw = self._chat_completion(
                system=_system_evaluate(),
                prompt=_prompt_evaluate(message),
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

            return EvaluationResult(
                concepts_exercised=exercised_concepts,
                outcome=outcome,
                error_type=error_type,
                suggested_next_action=next_action,
                scored_at=datetime.now(UTC),
            )
        except Exception:
            logger.exception("OpenAI evaluation failed; falling back to stub evaluation")
            return self.fallback.evaluate_turn(exercised_concepts, intent, signal, message)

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

    bootstrap_instruction = ""
    if signal == "BOOTSTRAP":
        bootstrap_instruction = (
            "This is the first tutor message in a new session. "
            "Do not mention missing learner input. "
            "Give one concise opening prompt/question to start the lesson."
        )

    return (
        f"Mode: {mode}\\n"
        f"Objective: {objective}\\n"
        f"Subject context:\\n{subject_context}\\n"
        f"Fatigue signal: {signal or 'NONE'}\\n"
        f"Learner message: {message or '(empty)'}\\n"
        f"Recent dialogue:\\n{recent_block}\\n\\n"
        f"{bootstrap_instruction}\\n"
        "Write one tutor response that: (1) advances the objective, (2) is clear and short, "
        "(3) ends with a concrete next check or prompt."
    )



def _system_evaluate() -> str:
    return (
        "You are an evaluator that returns strict JSON only. "
        "Never include markdown or prose, only a single JSON object."
    )



def _prompt_evaluate(message: str) -> str:
    return (
        "Evaluate learner response quality and return JSON with keys: "
        "outcome, error_type, suggested_next_action. "
        "Allowed outcome: SUCCESS, PARTIAL, FAIL. "
        "Allowed suggested_next_action: ADVANCE, RETEACH. "
        "If no clear error, set error_type to null. "
        f"Learner message: {message!r}"
    )
