from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from uuid import UUID

from app.schemas import EvaluationResult, LearnerProfile, TurnBrief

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

ALLOWED_TUTOR_ACTIONS = {
    "ASK_DEFINITION",
    "ASK_EXAMPLE",
    "ASK_CONTRAST",
    "ASK_APPLICATION",
    "RETRIEVAL_CHECK",
    "RETEACH",
}


class LLMService(Protocol):
    def classify_intent(self, message: str, signal: str | None) -> str: ...

    def select_mode(self, turn_brief: TurnBrief, message: str, signal: str | None) -> str: ...

    def plan_turn(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> dict[str, Any]: ...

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

    def generate_builder_artifact(
        self,
        *,
        stage_key: str,
        stage_title: str,
        stage_description: str,
        subject: str,
        profile: LearnerProfile,
        subject_context: str | None,
        user_message: str,
        stage_messages: list[dict[str, str]],
        latest_artifacts: dict[str, dict[str, Any]],
    ) -> dict[str, str]: ...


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

    def plan_turn(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> dict[str, Any]:
        if signal == "BOOTSTRAP":
            return {"action": "ASK_DEFINITION", "subtopic": None, "rationale": "bootstrap"}
        if signal == "FATIGUE":
            return {"action": "ASK_DEFINITION", "subtopic": None, "rationale": "fatigue_downshift"}

        trimmed = (message or "").strip()
        word_count = len([t for t in trimmed.replace("\n", " ").split(" ") if t])
        if not trimmed:
            return {"action": "ASK_DEFINITION", "subtopic": None, "rationale": "empty_message"}
        if word_count < 12:
            return {"action": "ASK_EXAMPLE", "subtopic": None, "rationale": "too_short"}
        lower = trimmed.lower()
        if "compare" in lower or "difference" in lower or "contrast" in lower:
            return {"action": "ASK_CONTRAST", "subtopic": None, "rationale": "contrast_signal"}
        if any(token in lower for token in ("apply", "practice", "in daily life", "in life")):
            return {"action": "ASK_APPLICATION", "subtopic": None, "rationale": "application_signal"}
        return {"action": "ASK_EXAMPLE", "subtopic": None, "rationale": "default"}

    def generate_tutor_response(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> str:
        objective = _objective_label(turn_brief)
        domain = (turn_brief.domain_name or "").strip()
        low_load_profile = _is_low_load_turn_brief(turn_brief)
        context_line = ""
        if turn_brief.subject_context:
            context_line = turn_brief.subject_context.replace("\n", " | ")
        expected_shape = _expected_response_shape(turn_brief) or "short explanation"
        mode_template = _mode_template_line(mode)
        done_when = _stub_done_when(turn_brief)
        learning_path = _learning_path_for_turn(turn_brief)
        current_step_index = _current_learning_step_index(turn_brief, signal)
        current_step = f"Step {current_step_index}/3 - {learning_path[current_step_index - 1]}"
        sequence_line = (
            "You need to learn this in order: "
            f"1) {learning_path[0]}; 2) {learning_path[1]}; 3) {learning_path[2]}."
        )
        intent = self.classify_intent(message, signal)
        plan = turn_brief.tutor_plan or {}
        plan_action = str(plan.get("action") or "").strip().upper()
        if plan_action not in ALLOWED_TUTOR_ACTIONS:
            plan_action = ""

        if signal == "BOOTSTRAP":
            if low_load_profile:
                teach = (
                    f"{sequence_line} Start with {current_step}. "
                    f"Keep it simple in {domain or 'this subject'}: one idea and one reason."
                )
                check = f"What is one simple idea about {objective}?"
                work = "Write 1 sentence: I think ___ because ___."
                next_step = "Send it. Then we do one small next step."
            else:
                teach = (
                    f"{sequence_line} Start with {current_step}. "
                    f"Let’s begin with {objective} in {domain or 'this subject'}."
                )
                check = f"What do you think is the most important core idea in {objective}?"
                work = f"Now try this: {mode_template}"
                next_step = "Send that, and I’ll decide whether to advance or reteach with you."
            return _structured_stub_response(
                mode=mode,
                objective=objective,
                context_line=context_line,
                learning_path=learning_path,
                current_step=current_step,
                expected_shape=expected_shape,
                feedback="(none yet; this is your first prompt)",
                teach=teach,
                check=check,
                work=work,
                done_when=done_when,
                next_step=next_step,
            )

        if signal == "FATIGUE":
            teach = (
                f"{sequence_line} Stay on {current_step}. "
                f"No rush: for {objective}, we just need one clear idea stated correctly."
            )
            check = "What is one point you feel confident stating right now?"
            work = "Write 1 sentence: one claim and one reason."
            next_step = "If that still feels heavy, send 'I\\'m Stuck' and we’ll downshift further."
            return _structured_stub_response(
                mode=mode,
                objective=objective,
                context_line=context_line,
                learning_path=learning_path,
                current_step=current_step,
                expected_shape="one short sentence",
                feedback="Thanks. We’ll keep this light and just get one clear sentence on the page.",
                teach=teach,
                check=check,
                work=work,
                done_when=["one clear claim", "one reason", "keep it to one sentence"],
                next_step=next_step,
            )

        learner_input = message.strip() or ""
        rubric = _deterministic_rubric(
            learner_input,
            turn_brief.response_contract,
            signal=signal,
            intent=intent,
        )
        min_sent, max_sent = _expected_sentence_band(turn_brief.response_contract)
        sent_count = _sentence_count(learner_input)

        if not learner_input:
            if low_load_profile:
                feedback = "Write one short try. It can be rough."
            else:
                feedback = "I didn’t receive an answer yet. Write one attempt, even if it’s rough."
        else:
            parts: list[str] = []
            # Format feedback is reliable even for the stub evaluator.
            if min_sent <= sent_count <= max_sent:
                parts.append(
                    "Length is on target." if low_load_profile else "Format looks on-target for the requested length."
                )
            else:
                parts.append(
                    (
                        f"Keep it short: aim for {min_sent}-{max_sent} sentence(s)."
                        if low_load_profile
                        else f"Adjust the length: aim for {min_sent}-{max_sent} sentence(s) (you wrote {sent_count})."
                    )
                )

            if rubric.get("outcome") == "SUCCESS":
                parts.append("Nice work." if low_load_profile else "Nice: you included enough detail to work with.")
            elif rubric.get("outcome") == "PARTIAL":
                parts.append(
                    "Good start. Add one detail."
                    if low_load_profile
                    else "You’ve got the idea; add one concrete supporting detail."
                )
            else:
                parts.append(
                    "Add one clear claim and one reason."
                    if low_load_profile
                    else "Right now it’s too thin; add a clear claim plus a reason."
                )
            feedback = " ".join(parts)

        if low_load_profile:
            teach = f"{sequence_line} Today we are on {current_step}. Keep it simple for {objective}: one clear idea and one reason."
        else:
            teach = (
                f"{sequence_line} Today we are on {current_step}. "
                f"In {objective}, I’m looking for one clear claim "
                "and one specific support that shows you understand what the claim means."
            )
        target_length = _target_length_instruction(turn_brief.response_contract)
        one_sentence_target = _is_one_sentence_target(turn_brief.response_contract)
        if plan_action == "ASK_DEFINITION":
            check = (
                f"What does {objective} mean?"
                if low_load_profile
                else f"One check question: what does {objective} mean?"
            )
            if one_sentence_target or low_load_profile:
                work = f"Answer in one sentence with one reason, using this template: {mode_template}"
            else:
                work = (
                    f"Write {target_length}: define {objective} clearly and include one reason, "
                    f"using this template: {mode_template}"
                )
        elif plan_action == "ASK_CONTRAST":
            if low_load_profile:
                check = f"Name two things in {objective} and one key difference."
                work = "Write 1 sentence: ___ and ___ are different because ___."
            else:
                check = f"One check question: name two things in {objective} and one important difference between them."
                work = (
                    f"Write {target_length}: two items, one key difference, and one reason the difference matters."
                )
        elif plan_action == "ASK_APPLICATION":
            if low_load_profile:
                check = f"Where would you use {objective} in real life?"
                work = "Write 1 sentence: In ___, I would ___ because ___."
            else:
                check = f"One check question: how would you apply {objective} to a real situation?"
                work = f"Write {target_length}: a real situation, what you’d do, and why."
        elif plan_action == "RETRIEVAL_CHECK":
            check = (
                f"What is the key point of {objective} in 10 words?"
                if low_load_profile
                else f"Quick recall: what’s the key point of {objective} in 10-15 words?"
            )
            if one_sentence_target or low_load_profile:
                work = "Write one sentence that gives the recall point and a short reason."
            else:
                work = f"Write {target_length}: the recall point and a brief explanation."
        else:
            if low_load_profile:
                check = f"Give one real example of {objective}."
                work = "Write 1 sentence: I think ___ because ___."
            else:
                check = f"One check question: what is one concrete example (or consequence) of {objective}?"
                work = f"Answer the check question using this template: {mode_template}"
        next_step = (
            "Send it. Then we do one small next step."
            if low_load_profile
            else "After you send it, I’ll tell you what to keep, what to fix, and then we’ll move to the next concept."
        )
        return _structured_stub_response(
            mode=mode,
            objective=objective,
            context_line=context_line,
            learning_path=learning_path,
            current_step=current_step,
            expected_shape=expected_shape,
            feedback=feedback,
            teach=teach,
            check=check,
            work=work,
            done_when=done_when,
            next_step=next_step,
            learner_input=learner_input,
        )

    def generate_builder_artifact(
        self,
        *,
        stage_key: str,
        stage_title: str,
        stage_description: str,
        subject: str,
        profile: LearnerProfile,
        subject_context: str | None,
        user_message: str,
        stage_messages: list[dict[str, str]],
        latest_artifacts: dict[str, dict[str, Any]],
    ) -> dict[str, str]:
        return _stub_builder_artifact(
            stage_key=stage_key,
            stage_title=stage_title,
            stage_description=stage_description,
            subject=subject,
            profile=profile,
            subject_context=subject_context,
            user_message=user_message,
            stage_messages=stage_messages,
            latest_artifacts=latest_artifacts,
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
        strict_failures: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.fallback = fallback
        self.strict_failures = strict_failures

    def classify_intent(self, message: str, signal: str | None) -> str:
        # Deterministic/cheap classification preserves one foreground generation call.
        return self.fallback.classify_intent(message, signal)

    def select_mode(self, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
        # Deterministic mode pre-selection preserves bounded foreground behavior.
        return self.fallback.select_mode(turn_brief, message, signal)

    def plan_turn(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> dict[str, Any]:
        if signal == "FATIGUE":
            return self.fallback.plan_turn(mode, turn_brief, message, signal)
        try:
            raw = self._ollama_generate(
                _prompt_plan(mode, turn_brief, message, signal),
                system=_system_plan(),
            )
            parsed = _parse_json_dict(raw)
            return _validate_plan(parsed, fallback=self.fallback.plan_turn(mode, turn_brief, message, signal))
        except Exception:
            if self.strict_failures:
                logger.exception("Ollama planning failed with strict mode enabled")
                raise
            logger.exception("Ollama planning failed; falling back to stub planning")
            return self.fallback.plan_turn(mode, turn_brief, message, signal)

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
            if self.strict_failures:
                logger.exception("Ollama generation failed with strict mode enabled")
                raise
            logger.exception("Ollama generation failed; falling back to stub output")
            return self.fallback.generate_tutor_response(mode, turn_brief, message, signal)

    def generate_builder_artifact(
        self,
        *,
        stage_key: str,
        stage_title: str,
        stage_description: str,
        subject: str,
        profile: LearnerProfile,
        subject_context: str | None,
        user_message: str,
        stage_messages: list[dict[str, str]],
        latest_artifacts: dict[str, dict[str, Any]],
    ) -> dict[str, str]:
        try:
            raw = self._ollama_generate(
                _prompt_builder_artifact(
                    stage_key=stage_key,
                    stage_title=stage_title,
                    stage_description=stage_description,
                    subject=subject,
                    profile=profile,
                    subject_context=subject_context,
                    user_message=user_message,
                    stage_messages=stage_messages,
                    latest_artifacts=latest_artifacts,
                ),
                system=_system_builder_artifact(),
            )
            return _validate_builder_artifact_json(raw)
        except Exception:
            if self.strict_failures:
                logger.exception("Ollama builder generation failed with strict mode enabled")
                raise
            logger.exception("Ollama builder generation failed; falling back to stub builder output")
            return self.fallback.generate_builder_artifact(
                stage_key=stage_key,
                stage_title=stage_title,
                stage_description=stage_description,
                subject=subject,
                profile=profile,
                subject_context=subject_context,
                user_message=user_message,
                stage_messages=stage_messages,
                latest_artifacts=latest_artifacts,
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
            if self.strict_failures:
                logger.exception("Ollama evaluation failed with strict mode enabled")
                raise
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
        strict_failures: bool = False,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/") + "/"
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.fallback = fallback
        self.strict_failures = strict_failures

    def classify_intent(self, message: str, signal: str | None) -> str:
        # Deterministic/cheap classification preserves one foreground generation call.
        return self.fallback.classify_intent(message, signal)

    def select_mode(self, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
        # Deterministic mode pre-selection preserves bounded foreground behavior.
        return self.fallback.select_mode(turn_brief, message, signal)

    def plan_turn(
        self,
        mode: str,
        turn_brief: TurnBrief,
        message: str,
        signal: str | None,
    ) -> dict[str, Any]:
        if signal == "FATIGUE":
            return self.fallback.plan_turn(mode, turn_brief, message, signal)
        try:
            raw = self._chat_completion(
                system=_system_plan(),
                prompt=_prompt_plan(mode, turn_brief, message, signal),
                json_mode=True,
            )
            parsed = _parse_json_dict(raw)
            return _validate_plan(parsed, fallback=self.fallback.plan_turn(mode, turn_brief, message, signal))
        except Exception:
            if self.strict_failures:
                logger.exception("OpenAI planning failed with strict mode enabled")
                raise
            logger.exception("OpenAI planning failed; falling back to stub planning")
            return self.fallback.plan_turn(mode, turn_brief, message, signal)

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
            if self.strict_failures:
                logger.exception("OpenAI generation failed with strict mode enabled")
                raise
            logger.exception("OpenAI generation failed; falling back to stub output")
            return self.fallback.generate_tutor_response(mode, turn_brief, message, signal)

    def generate_builder_artifact(
        self,
        *,
        stage_key: str,
        stage_title: str,
        stage_description: str,
        subject: str,
        profile: LearnerProfile,
        subject_context: str | None,
        user_message: str,
        stage_messages: list[dict[str, str]],
        latest_artifacts: dict[str, dict[str, Any]],
    ) -> dict[str, str]:
        try:
            raw = self._chat_completion(
                system=_system_builder_artifact(),
                prompt=_prompt_builder_artifact(
                    stage_key=stage_key,
                    stage_title=stage_title,
                    stage_description=stage_description,
                    subject=subject,
                    profile=profile,
                    subject_context=subject_context,
                    user_message=user_message,
                    stage_messages=stage_messages,
                    latest_artifacts=latest_artifacts,
                ),
                json_mode=True,
            )
            return _validate_builder_artifact_json(raw)
        except Exception:
            if self.strict_failures:
                logger.exception("OpenAI builder generation failed with strict mode enabled")
                raise
            logger.exception("OpenAI builder generation failed; falling back to stub builder output")
            return self.fallback.generate_builder_artifact(
                stage_key=stage_key,
                stage_title=stage_title,
                stage_description=stage_description,
                subject=subject,
                profile=profile,
                subject_context=subject_context,
                user_message=user_message,
                stage_messages=stage_messages,
                latest_artifacts=latest_artifacts,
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
            if self.strict_failures:
                logger.exception("OpenAI evaluation failed with strict mode enabled")
                raise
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
    strict_failures: bool = False,
) -> LLMService:
    normalized = provider.strip().lower()
    fallback = StubLLMService()

    if normalized in {"", "stub"}:
        return fallback
    if normalized == "openai":
        if not openai_api_key:
            if strict_failures:
                raise ValueError("LLM_PROVIDER=openai but OPENAI_API_KEY is missing")
            logger.warning("LLM_PROVIDER=openai but OPENAI_API_KEY is missing; using stub provider")
            return fallback
        return OpenAILLMService(
            api_key=openai_api_key,
            base_url=openai_base_url,
            model=openai_model,
            timeout_seconds=openai_timeout_seconds,
            fallback=fallback,
            strict_failures=strict_failures,
        )
    if normalized == "ollama":
        return OllamaLLMService(
            base_url=ollama_base_url,
            model=ollama_model,
            timeout_seconds=ollama_timeout_seconds,
            fallback=fallback,
            strict_failures=strict_failures,
        )

    if strict_failures:
        raise ValueError(f"Unknown LLM provider '{provider}'")
    logger.warning("Unknown LLM provider '%s'; using stub provider", provider)
    return fallback


def _system_builder_artifact() -> str:
    return (
        "You are a curriculum architect building a step-by-step subject plan. "
        "Return strict JSON only with keys: summary, content. "
        "summary must be one concise line (5-12 words). "
        "content must be markdown and include these headings exactly: "
        "'## Stage Goal', '## Proposed Output', '## Acceptance Checks', '## Next Action'. "
        "Use numbered items where sequence matters. "
        "Honor learner profile constraints, especially reading load and age appropriateness."
    )


def _prompt_builder_artifact(
    *,
    stage_key: str,
    stage_title: str,
    stage_description: str,
    subject: str,
    profile: LearnerProfile,
    subject_context: str | None,
    user_message: str,
    stage_messages: list[dict[str, str]],
    latest_artifacts: dict[str, dict[str, Any]],
) -> str:
    context = (subject_context or "(none)").strip()
    directive = (user_message or "").strip() or "(no new directives)"
    messages_block = _compact_builder_messages(stage_messages)
    artifacts_block = _compact_builder_artifacts(latest_artifacts)
    return (
        "Build the next stage artifact for a guided content-planning workflow.\n\n"
        f"Stage key: {stage_key}\n"
        f"Stage title: {stage_title}\n"
        f"Stage description: {stage_description}\n"
        f"Subject: {subject}\n"
        f"Learner profile: age_band={profile.age_band}, ability_level={profile.ability_level}, "
        f"writing_fluency={profile.writing_fluency}, cognitive_style={profile.cognitive_style}\n"
        f"Subject context: {context}\n"
        f"Latest user directive: {directive}\n\n"
        "Recent stage messages (oldest to newest):\n"
        f"{messages_block}\n\n"
        "Latest approved or draft artifacts by stage:\n"
        f"{artifacts_block}\n\n"
        "Rules:\n"
        "- Keep language plain and explicit.\n"
        "- Show strict ordering where sequence matters.\n"
        "- If there is revision feedback in recent messages, incorporate it directly.\n"
        "- Keep output implementation-oriented and concrete.\n"
        "- Do not include markdown outside the JSON string fields."
    )


def _validate_builder_artifact_json(raw: str) -> dict[str, str]:
    parsed = _parse_json_dict(raw)
    summary = str(parsed.get("summary", "")).strip()
    content = str(parsed.get("content", "")).strip()
    if not summary:
        raise ValueError("Builder artifact JSON missing summary")
    if not content:
        raise ValueError("Builder artifact JSON missing content")
    return {"summary": summary, "content": content}


def _compact_builder_messages(stage_messages: list[dict[str, str]], *, limit: int = 8) -> str:
    rows = stage_messages[-limit:]
    if not rows:
        return "- (none)"
    chunks: list[str] = []
    for item in rows:
        role = str(item.get("role") or "unknown").strip().lower()[:20]
        content = str(item.get("content") or "").strip().replace("\n", " ")
        if len(content) > 260:
            content = content[:257] + "..."
        chunks.append(f"- {role}: {content}")
    return "\n".join(chunks)


def _compact_builder_artifacts(latest_artifacts: dict[str, dict[str, Any]]) -> str:
    if not latest_artifacts:
        return "- (none)"
    lines: list[str] = []
    for stage in sorted(latest_artifacts.keys()):
        row = latest_artifacts.get(stage) or {}
        summary = str(row.get("summary") or "(no summary)").strip()
        if len(summary) > 160:
            summary = summary[:157] + "..."
        content = str(row.get("content") or "").strip().replace("\n", " ")
        if len(content) > 240:
            content = content[:237] + "..."
        lines.append(f"- {stage}: {summary}")
        if content:
            lines.append(f"  excerpt: {content}")
    return "\n".join(lines)


def _stub_builder_artifact(
    *,
    stage_key: str,
    stage_title: str,
    stage_description: str,
    subject: str,
    profile: LearnerProfile,
    subject_context: str | None,
    user_message: str,
    stage_messages: list[dict[str, str]],
    latest_artifacts: dict[str, dict[str, Any]],
) -> dict[str, str]:
    subject_ctx = (subject_context or "(none)").strip()
    directive = (user_message or "").strip() or "(no new directives)"
    recent_revision = ""
    for msg in reversed(stage_messages):
        content = str(msg.get("content") or "").strip()
        if "revision" in content.lower():
            recent_revision = content
            break

    previous_summary = ""
    if stage_key == "concept_map":
        previous_summary = str((latest_artifacts.get("intake") or {}).get("summary") or "")
    elif stage_key == "learning_sequence":
        previous_summary = str((latest_artifacts.get("concept_map") or {}).get("summary") or "")
    elif stage_key == "assessments":
        previous_summary = str((latest_artifacts.get("learning_sequence") or {}).get("summary") or "")
    elif stage_key == "review_publish":
        previous_summary = str((latest_artifacts.get("assessments") or {}).get("summary") or "")

    summary = f"{stage_title} draft for {subject}"
    proposed_output = [
        "1. Define the concrete deliverable for this stage.",
        "2. List the ordered steps the learner or author must follow.",
        "3. Add one adaptation for reading load and age-appropriateness.",
    ]
    if previous_summary:
        proposed_output.insert(0, f"0. Anchor this stage to prior artifact: {previous_summary}.")

    checks = [
        "Contains explicit ordering with numbered steps.",
        "Uses plain language and avoids dense paragraphs.",
        "Directly references learner profile constraints.",
    ]
    if recent_revision:
        checks.append("Revision feedback from the previous turn is explicitly incorporated.")

    next_action = "Reply with APPROVE to advance, or REVISE plus one change request."
    content = (
        "## Stage Goal\n"
        f"- {stage_title}: {stage_description}\n"
        f"- Subject: {subject}\n"
        f"- Learner profile: {profile.age_band}/{profile.ability_level}/{profile.writing_fluency}/{profile.cognitive_style}\n"
        f"- Subject context: {subject_ctx}\n\n"
        "## Proposed Output\n"
        + "\n".join(f"- {line}" for line in proposed_output)
        + f"\n- Latest directive: {directive}\n"
        + (f"- Revision note in context: {recent_revision}\n" if recent_revision else "")
        + "\n## Acceptance Checks\n"
        + "\n".join(f"- {line}" for line in checks)
        + "\n\n## Next Action\n"
        f"- {next_action}\n"
    )
    return {"summary": summary, "content": content}


def _parse_json_dict(text: str) -> dict[str, Any]:
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object")
    return parsed


def _system_plan() -> str:
    return (
        "You are a teaching strategist. Return strict JSON only: a single JSON object, no prose. "
        "Choose the next micro-action for the tutor that will best move the learner forward without repetition."
    )


def _validate_plan(parsed: dict[str, Any], *, fallback: dict[str, Any]) -> dict[str, Any]:
    action = str(parsed.get("action") or "").strip().upper()
    if action not in ALLOWED_TUTOR_ACTIONS:
        return fallback
    subtopic = parsed.get("subtopic")
    if subtopic is not None and not isinstance(subtopic, str):
        subtopic = None
    rationale = parsed.get("rationale")
    if rationale is not None and not isinstance(rationale, str):
        rationale = None
    return {"action": action, "subtopic": subtopic, "rationale": rationale}


def _prompt_plan(mode: str, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
    objective = _objective_label(turn_brief)
    domain = (turn_brief.domain_name or "").strip() or "Unknown Domain"
    recent = [f"{turn.role}: {turn.content}" for turn in turn_brief.recent_dialogue]
    recent_block = "\n".join(recent) if recent else "(none)"
    contract_block = _format_contract_block(turn_brief.response_contract or {})
    cognitive_style = (turn_brief.cognitive_style or "mixed").strip()
    low_load_profile = _is_low_load_turn_brief(turn_brief)

    # Keep this small: the goal is to pick a micro-action, not write the lesson.
    return (
        "Return JSON with keys: action, subtopic, rationale.\n"
        f"Allowed action values: {sorted(ALLOWED_TUTOR_ACTIONS)}.\n"
        "Rules:\n"
        "- Pick ONE action that reduces repetition and targets the learner's weakest point.\n"
        "- Prefer variety: do not pick the same action as the last tutor turn if recent dialogue shows repetition.\n"
        "- subtopic is optional (string). If present, it should be a short noun phrase aligned to the Objective.\n"
        "- If low-load profile is true, choose an action that can be answered in ONE short sentence.\n"
        "- If low-load profile is true, prefer concrete examples over abstract tasks.\n"
        "\n"
        f"Mode: {mode}\n"
        f"Domain: {domain}\n"
        f"Objective: {objective}\n"
        f"Low-load profile: {'YES' if low_load_profile else 'NO'}\n"
        f"Fatigue signal: {signal or 'NONE'}\n"
        f"Response contract:\n{contract_block}\n"
        f"Learner cognitive-style brief:\n{cognitive_style}\n"
        f"Learner message: {message or '(empty)'}\n"
        f"Recent dialogue:\n{recent_block}\n"
    )



def _system_generate() -> str:
    return (
        "You are a practical tutor. Sound human and teacher-like: warm, direct, and conversational. "
        "Explain briefly before assigning work. Avoid robotic phrasing, but stay concise and specific. "
        "Do not include scoring math."
    )



def _prompt_generate(mode: str, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
    objective = _objective_label(turn_brief)
    domain = (turn_brief.domain_name or "").strip() or "Unknown Domain"
    recent = [f"{turn.role}: {turn.content}" for turn in turn_brief.recent_dialogue]
    recent_block = "\n".join(recent) if recent else "(none)"
    subject_context = turn_brief.subject_context or "(none)"
    cognitive_style = turn_brief.cognitive_style.strip() or "mixed"
    response_contract = turn_brief.response_contract or {}
    low_load_profile = _is_low_load_turn_brief(turn_brief)
    contract_block = _format_contract_block(response_contract)
    plan_block = "(none)"
    if isinstance(turn_brief.tutor_plan, dict) and turn_brief.tutor_plan:
        try:
            plan_block = json.dumps(turn_brief.tutor_plan, ensure_ascii=True)
        except Exception:
            plan_block = "(unavailable)"
    mode_template = _mode_template_line(mode)
    expected_shape = _expected_response_shape(turn_brief) or "short explanation"
    learning_path = _learning_path_for_turn(turn_brief)
    current_step_index = _current_learning_step_index(turn_brief, signal)
    current_step = learning_path[current_step_index - 1]
    learning_path_block = "\n".join(f"{index + 1}. {step}" for index, step in enumerate(learning_path))

    normalized_objective = (objective or "").lower()
    subtopic_menu = ""
    subtopic_options: list[str] = []
    if "core foundations" in normalized_objective:
        subtopic_options = [
            "anicca (impermanence)",
            "dukkha (suffering/unsatisfactoriness)",
            "anatta (non-self)",
            "Four Noble Truths",
            "Noble Eightfold Path",
            "dependent origination (paticcasamuppada)",
        ]
        subtopic_menu = (
            "Subtopic menu (pick ONE and avoid repeating the last turn): "
            + ", ".join(subtopic_options)
            + "."
        )
    elif "historical development" in normalized_objective:
        subtopic_options = [
            "early Buddhist councils",
            "early schools and schisms",
            "canon formation and transmission",
            "rise of Mahayana (key ideas and dates)",
            "development of Vajrayana",
            "monastic institutions over time",
        ]
        subtopic_menu = (
            "Subtopic menu (pick ONE and avoid repeating the last turn): "
            + ", ".join(subtopic_options)
            + "."
        )
    elif "regional perspectives" in normalized_objective:
        subtopic_options = [
            "Sri Lanka and Theravada",
            "Southeast Asia",
            "China (Chan)",
            "Korea",
            "Japan (Zen/Pure Land)",
            "Tibet (Gelug/Nyingma)",
        ]
        subtopic_menu = (
            "Subtopic menu (pick ONE and avoid repeating the last turn): "
            + ", ".join(subtopic_options)
            + "."
        )

    recent_text = f"{message or ''}\n{recent_block}".lower()
    last_subtopic = None
    keyword_map = {
        "council": "early Buddhist councils",
        "councils": "early Buddhist councils",
        "schism": "early schools and schisms",
        "schools": "early schools and schisms",
        "sect": "early schools and schisms",
        "canon": "canon formation and transmission",
        "pali": "canon formation and transmission",
        "tripitaka": "canon formation and transmission",
        "mahayana": "rise of Mahayana (key ideas and dates)",
        "bodhisattva": "rise of Mahayana (key ideas and dates)",
        "vajrayana": "development of Vajrayana",
        "tantra": "development of Vajrayana",
        "monastic": "monastic institutions over time",
        "sangha": "monastic institutions over time",
        "anicca": "anicca (impermanence)",
        "dukkha": "dukkha (suffering/unsatisfactoriness)",
        "anatta": "anatta (non-self)",
        "eightfold": "Noble Eightfold Path",
        "four noble": "Four Noble Truths",
        "dependent origination": "dependent origination (paticcasamuppada)",
        "sri lanka": "Sri Lanka and Theravada",
        "theravada": "Sri Lanka and Theravada",
        "chan": "China (Chan)",
        "china": "China (Chan)",
        "korea": "Korea",
        "japan": "Japan (Zen/Pure Land)",
        "tibet": "Tibet (Gelug/Nyingma)",
        "zen": "Japan (Zen/Pure Land)",
    }
    for needle, topic in keyword_map.items():
        if needle in recent_text:
            last_subtopic = topic
            break

    subtopic_target = None
    if subtopic_options:
        for option in subtopic_options:
            if option != last_subtopic:
                subtopic_target = option
                break
        subtopic_target = subtopic_target or subtopic_options[0]

    mode_instruction = (
        f"Mode template guidance: {mode_template}\n"
        "Use this template explicitly in the tutor task."
    )
    bootstrap_instruction = ""
    output_shape_instruction = "Use the response contract details exactly."
    section_template = (
        "Use EXACT section headings in this order:\n"
        "Learning path:\n1. ...\n2. ...\n3. ...\n"
        "Current step: Step N/3 - ...\n"
        "Expected response shape: ...\n"
        "Feedback: ...\n"
        "Teach: ...\n"
        "Check: ...\n"
        "Work: ...\n"
        "Done when:\n- ...\n- ...\n"
        "Next: ...\n"
    )
    style_instruction = (
        "Cognitive-style brief: treat it as binding and reflect it directly in your task framing."
    )
    sequence_instruction = (
        "Sequence policy (STRICT): be directive, not optional. "
        "State that the learner needs to complete Step 1 -> Step 2 -> Step 3 in that order, "
        "and keep the same step order across turns."
    )
    step_focus_instruction = (
        "Current-step policy (STRICT): Teach, Check, and Work must target only the Current step for this turn."
    )
    mode_switching_instruction = (
        "Mode-switch policy: always honor the Mode value for this turn. "
        "If mode changes in later turns, keep the same learning-path order and only change instructional style."
    )
    tone_instruction = (
        "Tone: teacher-like and conversational. Give ideas a little room to breathe, "
        "use natural transitions, and avoid robotic command chains."
    )
    alignment_instruction = (
        "Objective alignment (strict): The ONLY allowed topic for this turn is the Objective above. "
        "Do not drift to a different concept name (e.g., do not keep talking about anicca if the objective is "
        "Historical Development). If the learner message mentions an earlier subtopic, acknowledge it briefly in Feedback "
        "then pivot back to the Objective. "
        "If recent dialogue already used a subtopic (e.g., anicca), pick a different subtopic from the menu below."
    )
    rotation_instruction = ""
    if subtopic_target:
        rotation_instruction = (
            f"Subtopic target for this turn: {subtopic_target}. "
            "Stay on this subtopic unless the learner explicitly asks a different one. "
            "If the learner keeps answering about the previous subtopic, acknowledge briefly then redirect."
        )
    anti_overanswer_instruction = (
        "Do NOT write the learner's answer for them. "
        "Teach should be 1-3 sentences that explain a mechanism or distinction, not a full worked response. "
        "Check must be exactly one question sentence. "
        "Work must be exactly one instruction sentence, and it must not simply restate the Check."
    )
    subtopic_block = f"{subtopic_menu}\n" if subtopic_menu else ""
    low_load_instruction = ""
    if low_load_profile and signal != "FATIGUE":
        low_load_instruction = (
            "Low-load profile (STRICT): Use simple words and short sentences. "
            "Keep each section to one short sentence. "
            "Work must be one step only. "
            "Use one idea per section. "
            "Keep each learning-path step short and concrete. "
            "Avoid abstract phrasing and multi-clause instructions."
        )
    if signal == "BOOTSTRAP":
        bootstrap_instruction = (
            "This is the first tutor message in a new session. "
            "Do not mention missing learner input. "
            "Set up the first learning cycle with a clear teach/check/work sequence. "
            f"Set a clear first expectation: {expected_shape}. "
            "Ground all content in the Domain and Objective below; do not use generic stock examples unrelated to them. "
            "Teach must explain one mechanism only (1-2 sentences). "
            "Feedback must be '(none yet; this is your first prompt)'. "
            "Check must be exactly one question sentence. "
            "Work must be a direct instruction (not a re-explanation). "
            "Done when must have no more than 2 bullets."
        )
    elif signal == "FATIGUE":
        output_shape_instruction = "Downshift load: keep each section short and low-friction."
        section_template = (
            "Use EXACT section headings in this order:\n"
            "Learning path:\n1. ...\n2. ...\n3. ...\n"
            "Current step: Step N/3 - ...\n"
            "Expected response shape: one short sentence\n"
            "Feedback: one supportive line\n"
            "Teach: one short teaching line\n"
            "Check: one low-load check question\n"
            "Work: one short constrained task\n"
            "Done when:\n- one claim\n- one reason\n"
            "Next: one calming next step\n"
        )

    return (
        f"Mode: {mode}\n"
        f"Domain: {domain}\n"
        f"Objective: {objective}\n"
        f"Demand level: {turn_brief.demand_level}\n"
        f"Tutor plan (must follow): {plan_block}\n"
        f"Response contract:\n{contract_block}\n"
        f"Learner cognitive-style brief:\n{cognitive_style}\n"
        f"Subject context:\n{subject_context}\n"
        f"Fatigue signal: {signal or 'NONE'}\n"
        f"Required learning path (keep order exactly):\n{learning_path_block}\n"
        f"Current step target: Step {current_step_index}/3 - {current_step}\n"
        f"Learner message: {message or '(empty)'}\n"
        f"Recent dialogue:\n{recent_block}\n\n"
        f"{mode_instruction}\n"
        f"{section_template}\n"
        "Feedback requirements: give 1-2 sentences responding to the learner message specifically. "
        "Do not restate the question; say what was good, what was missing, and one concrete fix.\n"
        f"{sequence_instruction}\n"
        f"{step_focus_instruction}\n"
        f"{mode_switching_instruction}\n"
        f"{alignment_instruction}\n"
        f"{rotation_instruction}\n"
        f"{subtopic_block}"
        f"{anti_overanswer_instruction}\n"
        f"{low_load_instruction}\n"
        f"{output_shape_instruction}\n"
        f"{tone_instruction}\n"
        f"{style_instruction}\n"
        f"{bootstrap_instruction}\n"
        "Write one tutor response that: (1) advances the objective, (2) teaches and assigns work, "
        "(3) uses all required sections exactly, (4) stays efficient but human-sounding."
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


def _target_length_instruction(response_contract: dict[str, Any] | None) -> str:
    if not response_contract:
        return "2-3 sentences"
    target_length = str(response_contract.get("target_length", "")).strip()
    return target_length or "2-3 sentences"


def _is_one_sentence_target(response_contract: dict[str, Any] | None) -> bool:
    minimum, maximum = _expected_sentence_band(response_contract)
    return minimum == 1 and maximum == 1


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


def _stub_done_when(turn_brief: TurnBrief) -> list[str]:
    contract = turn_brief.response_contract or {}
    elements = contract.get("required_elements")
    if isinstance(elements, list):
        normalized = [str(item).strip() for item in elements if str(item).strip()]
        if normalized:
            return normalized[:3]
    return ["direct answer", "one supporting reason", "follow target length"]


def _structured_stub_response(
    *,
    mode: str,
    objective: str,
    context_line: str,
    learning_path: list[str],
    current_step: str,
    expected_shape: str,
    feedback: str | None,
    teach: str,
    check: str,
    work: str,
    done_when: list[str],
    next_step: str,
    learner_input: str | None = None,
) -> str:
    lines = [f"Mode: {mode}. Objective: {objective}."]
    if context_line:
        lines.append(f"Context: {context_line}")
    lines.append("Learning path:")
    for index, step in enumerate((learning_path or [])[:3]):
        lines.append(f"{index + 1}. {step}")
    lines.append(f"Current step: {current_step}")
    lines.append(f"Expected response shape: {expected_shape}.")
    if feedback is not None:
        lines.append(f"Feedback: {feedback}")
    if learner_input is not None:
        lines.append(f"You wrote: {learner_input}")
    lines.append(f"Teach: {teach}")
    lines.append(f"Check: {check}")
    lines.append(f"Work: {work}")
    lines.append("Done when:")
    for item in done_when[:2]:
        lines.append(f"- {item}")
    lines.append(f"Next: {next_step}")
    return "\n".join(lines)


def _objective_label(turn_brief: TurnBrief) -> str:
    if turn_brief.current_objective_name and turn_brief.current_objective_name.strip():
        return turn_brief.current_objective_name.strip()
    if turn_brief.current_objective is not None:
        return str(turn_brief.current_objective)
    return "current concept"


def _is_low_load_turn_brief(turn_brief: TurnBrief) -> bool:
    age_band = (turn_brief.age_band or "").strip().lower()
    ability_level = (turn_brief.ability_level or "").strip().lower()
    writing_fluency = (turn_brief.writing_fluency or "").strip().lower()
    if age_band != "teen":
        return False
    return ability_level == "foundational" or writing_fluency == "emerging"


def _learning_path_for_turn(turn_brief: TurnBrief) -> list[str]:
    objective = _objective_label(turn_brief)
    if _is_low_load_turn_brief(turn_brief):
        return [
            f"Name the key idea in {objective}",
            f"Give one real example of {objective}",
            "Explain why your example fits",
        ]
    return [
        f"Define the core claim for {objective}",
        f"Apply {objective} to one concrete case",
        "Defend the claim with one clear reason",
    ]


def _current_learning_step_index(turn_brief: TurnBrief, signal: str | None) -> int:
    if signal == "BOOTSTRAP":
        return 1
    objective = turn_brief.current_objective
    objective_key = str(objective) if objective is not None else ""
    mastery_value = 0.0
    if objective_key:
        mastery_value = float(turn_brief.mastery_snapshot.get(objective_key, 0.0) or 0.0)
    if mastery_value >= 0.67:
        return 3
    if mastery_value >= 0.34:
        return 2
    return 1
