from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime


OUTCOME_SCORE = {"SUCCESS": 1.0, "PARTIAL": 0.5, "FAIL": 0.0}


@dataclass
class DiagnosticSnapshot:
    recent_scores: list[float]
    consecutive_completed: int
    concept_masteries: list[float]
    max_tasks_reached: bool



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
