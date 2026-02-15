from __future__ import annotations

from uuid import UUID

from app.llm import StubLLMService
from app.schemas import EvaluationResult, TurnBrief

_stub = StubLLMService()

def classify_intent(message: str, signal: str | None) -> str:
    return _stub.classify_intent(message, signal)



def select_mode(turn_brief: TurnBrief, message: str, signal: str | None) -> str:
    return _stub.select_mode(turn_brief, message, signal)



def generate_tutor_response(mode: str, turn_brief: TurnBrief, message: str, signal: str | None) -> str:
    return _stub.generate_tutor_response(mode, turn_brief, message, signal)



def evaluate_turn(
    exercised_concepts: list[UUID],
    intent: str,
    signal: str | None,
    message: str,
    mode: str,
    response_contract: dict | None = None,
) -> EvaluationResult:
    return _stub.evaluate_turn(exercised_concepts, intent, signal, message, mode, response_contract)
