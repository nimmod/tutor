from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime


OUTCOME_SCORE = {"SUCCESS": 1.0, "PARTIAL": 0.5, "FAIL": 0.0}
MODE_BASE_LEVEL = {
    "DIAGNOSTIC": 1,
    "FACTUAL": 2,
    "CONCEPTUAL": 3,
    "FORMAL_REASONING": 4,
    "EXPRESSION": 4,
    "COLLABORATIVE": 3,
    "ADVERSARIAL": 4,
}


@dataclass
class DiagnosticSnapshot:
    recent_scores: list[float]
    consecutive_completed: int
    concept_masteries: list[float]
    max_tasks_reached: bool


@dataclass(frozen=True)
class DemandContract:
    demand_level: str
    response_type: str
    target_length: str
    structure: str
    required_elements: list[str]
    prompt_hint: str
    downshift_applied: bool
    rationale: str



def apply_decay(old_mastery: float, last_updated: datetime, now: datetime, lam: float) -> float:
    if old_mastery <= 0:
        return 0.0
    dt = max((now - last_updated).total_seconds() / 86400.0, 0.0)
    return old_mastery * math.exp(-lam * dt)



def apply_ema(decayed_mastery: float, outcome_score: float, alpha: float) -> float:
    return decayed_mastery + alpha * (outcome_score - decayed_mastery)



def should_exit_diagnostic(snapshot: DiagnosticSnapshot) -> bool:
    if snapshot.max_tasks_reached:
        return True
    if snapshot.consecutive_completed >= 5:
        return True
    if sum(1 for value in snapshot.concept_masteries if value >= 0.7) >= 3:
        return True
    if len(snapshot.recent_scores) >= 3:
        tail = snapshot.recent_scores[-3:]
        mean = sum(tail) / 3
        variance = sum((x - mean) ** 2 for x in tail) / 3
        if variance < 0.1:
            return True
    return False



def difficulty_action(last_five_scores: Iterable[float]) -> str:
    scores = list(last_five_scores)
    if len(scores) < 5:
        return "HOLD"
    success_rate = sum(scores[-5:]) / 5
    if success_rate > 0.9:
        return "INCREASE"
    if success_rate < 0.7:
        return "DECREASE"
    return "HOLD"



def now_utc() -> datetime:
    return datetime.now(UTC)



def chunk_text(content: str, chunk_size: int = 80) -> list[str]:
    content = content.strip()
    if not content:
        return []
    return [content[idx : idx + chunk_size] for idx in range(0, len(content), chunk_size)]


def build_demand_contract(
    *,
    mode: str,
    age_band: str,
    ability_level: str,
    writing_fluency: str,
    cognitive_style: str,
    recent_outcomes: Iterable[str],
    recent_format_scores: Iterable[float] = (),
    recent_confidence_scores: Iterable[float] = (),
    low_stamina_recent: bool = False,
    fatigue_signal: bool,
) -> DemandContract:
    normalized_mode = (mode or "").strip().upper() or "FACTUAL"
    normalized_age = (age_band or "").strip().lower() or "adult"
    normalized_ability = (ability_level or "").strip().lower() or "intermediate"
    normalized_writing = (writing_fluency or "").strip().lower() or "developing"
    normalized_style = (cognitive_style or "").strip().lower() or "mixed"

    level = MODE_BASE_LEVEL.get(normalized_mode, 2)
    reasons: list[str] = [f"mode={normalized_mode}"]

    if normalized_age == "child":
        level -= 1
        reasons.append("age_downshift")
    elif normalized_age == "adult":
        reasons.append("age_neutral")

    if normalized_ability == "foundational":
        level -= 1
        reasons.append("ability_downshift")
    elif normalized_ability == "advanced":
        level += 1
        reasons.append("ability_upshift")
    else:
        reasons.append("ability_neutral")

    if normalized_writing == "emerging":
        level -= 1
        reasons.append("writing_downshift")
    elif normalized_writing in {"proficient", "advanced"}:
        level += 1
        reasons.append("writing_upshift")
    else:
        reasons.append("writing_neutral")

    level = _clamp(level, low=1, high=4)

    normalized_recent = _normalize_outcomes(recent_outcomes)
    format_scores = _normalize_scores(recent_format_scores)
    confidence_scores = _normalize_scores(recent_confidence_scores)
    downshift_applied = False
    if fatigue_signal:
        level = 1
        downshift_applied = True
        reasons.append("fatigue_forced_l1")
    else:
        fail_streak = _trailing_fail_streak(normalized_recent)
        window = normalized_recent[:5]
        fail_count = sum(1 for item in window if item == "FAIL")
        success_count = sum(1 for item in window if item == "SUCCESS")
        total_count = len(window)

        if fail_streak >= 2:
            level = _clamp(level - 1, low=1, high=4)
            downshift_applied = True
            reasons.append("fail_streak_downshift")

        if total_count >= 3 and (fail_count / total_count) >= 0.6:
            level = _clamp(level - 1, low=1, high=4)
            downshift_applied = True
            reasons.append("high_fail_ratio_downshift")

        if total_count >= 4 and fail_count == 0 and (success_count / total_count) >= 0.75:
            level = _clamp(level + 1, low=1, high=4)
            reasons.append("high_success_ratio_upshift")

        if low_stamina_recent:
            level = _clamp(level - 1, low=1, high=4)
            downshift_applied = True
            reasons.append("recent_low_stamina_downshift")

        if len(format_scores) >= 2:
            avg_format = sum(format_scores) / len(format_scores)
            if avg_format < 0.5:
                level = _clamp(level - 1, low=1, high=4)
                downshift_applied = True
                reasons.append("low_format_adherence_downshift")

        if len(confidence_scores) >= 2:
            avg_confidence = sum(confidence_scores) / len(confidence_scores)
            if avg_confidence < 0.45:
                level = _clamp(level - 1, low=1, high=4)
                downshift_applied = True
                reasons.append("low_confidence_downshift")

    if normalized_mode == "DIAGNOSTIC" and level > 2:
        level = 2
        reasons.append("diagnostic_cap_l2")

    contract = _contract_template(
        level=level,
        mode=normalized_mode,
        cognitive_style=normalized_style,
        downshift_applied=downshift_applied,
        rationale=", ".join(reasons),
    )
    return contract


def _contract_template(
    *,
    level: int,
    mode: str,
    cognitive_style: str,
    downshift_applied: bool,
    rationale: str,
) -> DemandContract:
    base = {
        1: {
            "response_type": "targeted short answer",
            "target_length": "1 sentence",
            "structure": "one claim plus one reason",
            "required_elements": ["one concrete claim", "one supporting reason"],
            "prompt_hint": "Reply in 1 sentence with one claim and one reason.",
        },
        2: {
            "response_type": "short explanation",
            "target_length": "2-3 sentences",
            "structure": "direct answer plus brief support",
            "required_elements": ["direct answer", "supporting reason or example"],
            "prompt_hint": "Reply in 2-3 sentences and include one supporting example.",
        },
        3: {
            "response_type": "paragraph explanation",
            "target_length": "4-6 sentences",
            "structure": "topic statement, explanation, evidence/example, wrap-up",
            "required_elements": ["clear topic statement", "one concrete example", "short wrap-up"],
            "prompt_hint": "Write one paragraph (4-6 sentences) with a clear example.",
        },
        4: {
            "response_type": "structured extended response",
            "target_length": "8-12 sentences",
            "structure": "claim, reasoning chain, counterpoint, conclusion",
            "required_elements": ["main claim", "step-by-step reasoning", "counterpoint", "conclusion"],
            "prompt_hint": "Write an extended response (8-12 sentences) with explicit reasoning.",
        },
    }[level]

    required_elements = list(base["required_elements"])
    response_type = str(base["response_type"])
    structure = str(base["structure"])
    prompt_hint = str(base["prompt_hint"])

    if mode == "DIAGNOSTIC":
        response_type = "diagnostic check response"
        structure = "short answer plus one reason"
    elif mode == "FORMAL_REASONING":
        required_elements.append("explicit premise and conclusion labels")
        structure = "premises, inference steps, and conclusion"
    elif mode == "ADVERSARIAL":
        required_elements.append("counterargument and rebuttal")
    elif mode == "COLLABORATIVE":
        required_elements.append("brief outline before final answer")
    elif mode == "EXPRESSION":
        required_elements.append("clear voice and coherent flow")

    if cognitive_style == "analytic":
        required_elements.append("number key points if helpful")
    elif cognitive_style == "narrative":
        required_elements.append("use a coherent narrative flow")
    elif cognitive_style == "example_first":
        required_elements.append("begin with a concrete example")
    elif cognitive_style == "visual_first":
        required_elements.append("use explicit signposts (first, next, finally)")

    style_requirements = _derive_style_requirements(cognitive_style)
    for requirement in style_requirements:
        if requirement not in required_elements:
            required_elements.append(requirement)

    if style_requirements:
        response_type = "constrained making response"
        structure = "map first, then micro-steps with checkpoints, ending in a verified output"
        prompt_hint = (
            "Teach through constrained making: map -> micro-steps -> verified output -> iteration."
        )

    return DemandContract(
        demand_level=f"L{level}",
        response_type=response_type,
        target_length=str(base["target_length"]),
        structure=structure,
        required_elements=required_elements,
        prompt_hint=prompt_hint,
        downshift_applied=downshift_applied,
        rationale=rationale,
    )


def _normalize_outcomes(outcomes: Iterable[str]) -> list[str]:
    normalized: list[str] = []
    for outcome in outcomes:
        candidate = str(outcome).strip().upper()
        if candidate in OUTCOME_SCORE:
            normalized.append(candidate)
    return normalized


def _normalize_scores(scores: Iterable[float]) -> list[float]:
    normalized: list[float] = []
    for score in scores:
        try:
            numeric = float(score)
        except (TypeError, ValueError):
            continue
        if 0.0 <= numeric <= 1.0:
            normalized.append(numeric)
    return normalized


def _trailing_fail_streak(outcomes: list[str]) -> int:
    streak = 0
    for outcome in outcomes:
        if outcome != "FAIL":
            break
        streak += 1
    return streak


def _clamp(value: int, *, low: int, high: int) -> int:
    return max(low, min(high, value))


def _derive_style_requirements(cognitive_style: str) -> list[str]:
    style = (cognitive_style or "").strip().lower()
    if not style or style == "mixed":
        return []

    requirements: list[str] = []
    if _style_has_any(style, "artifact", "artifacts", "prototype", "spec", "model", "outline", "build"):
        requirements.append("produce a concrete artifact output")
    if _style_has_any(style, "top-level", "top level", "map"):
        requirements.append("start with a top-level map before detail")
    if _style_has_any(style, "a/b", "contrast", "competing", "choose"):
        requirements.append("compare two approaches, force a choice, then refine")
    if _style_has_any(style, "define terms", "assumptions", "constraints", "done"):
        requirements.append("define terms, assumptions, constraints, and done criteria up front")
    if _style_has_any(style, "small", "micro-steps", "checkpoint", "testable", "scaffold"):
        requirements.append("use small testable steps with checkpoints")
    if _style_has_any(style, "checklist", "table", "diagram", "state so far", "externalize"):
        requirements.append("externalize state with written checklist/table/diagram summary")
    if _style_has_any(style, "mechanism", "how it works", "how to use"):
        requirements.append("emphasize mechanisms and practical use over labels")
    if _style_has_any(style, "deliverable", "output", "recap", "end every session"):
        requirements.append("end with a concrete deliverable and reusable recap")
    if _style_has_any(style, "overbuild", "freeze", "minimal working version", "mvp"):
        requirements.append("force a minimal working version early before expanding")
    if _style_has_any(style, "time box", "timebox", "stop rule"):
        requirements.append("apply stop rules and time boxes")
    return requirements[:8]


def _style_has_any(style: str, *needles: str) -> bool:
    return any(needle in style for needle in needles)
