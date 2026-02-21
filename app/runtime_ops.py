from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

AGENT_P95_SLO_MS: dict[str, float] = {
    "learner_modeler": 200.0,
    "navigator": 250.0,
    "bridge_planner": 600.0,
    "pedagogy": 2200.0,
    "assessor": 450.0,
    "safety_policy": 350.0,
    "response_editor": 300.0,
}


class RuntimeOpsController:
    def __init__(
        self,
        *,
        initial_level: int = 0,
        auto_degrade: bool = True,
        inflight_caps: dict[int, int] | None = None,
    ) -> None:
        self._lock = asyncio.Lock()
        self._inflight_turns = 0
        self._degradation_level = self._normalize_level(initial_level)
        self._manual_override = False
        self._last_reason: str | None = "startup"
        self._last_actor: str | None = "system"
        self._last_changed_at = datetime.now(UTC)
        self._active_alerts: list[dict[str, Any]] = []
        self._auto_degrade = bool(auto_degrade)
        self._inflight_caps = inflight_caps or {0: 400, 1: 250, 2: 120, 3: 40}

    def _normalize_level(self, level: int) -> int:
        return max(0, min(3, int(level)))

    def _max_inflight_for_level(self, level: int) -> int:
        normalized = self._normalize_level(level)
        return max(1, int(self._inflight_caps.get(normalized, self._inflight_caps.get(0, 400))))

    async def current_level(self) -> int:
        async with self._lock:
            return self._degradation_level

    async def try_acquire_turn(self) -> bool:
        async with self._lock:
            if self._inflight_turns >= self._max_inflight_for_level(self._degradation_level):
                return False
            self._inflight_turns += 1
            return True

    async def release_turn(self) -> None:
        async with self._lock:
            if self._inflight_turns > 0:
                self._inflight_turns -= 1

    async def snapshot(self) -> dict[str, Any]:
        async with self._lock:
            level = self._degradation_level
            return {
                "degradation_level": level,
                "degraded": level > 0,
                "manual_override": self._manual_override,
                "inflight_turns": self._inflight_turns,
                "max_inflight": self._max_inflight_for_level(level),
                "last_reason": self._last_reason,
                "last_actor": self._last_actor,
                "last_changed_at": self._last_changed_at,
                "active_alerts": list(self._active_alerts),
                "auto_degrade": self._auto_degrade,
            }

    async def set_level(
        self,
        *,
        level: int,
        reason: str,
        actor: str,
        manual_override: bool = True,
    ) -> dict[str, Any]:
        normalized = self._normalize_level(level)
        async with self._lock:
            self._degradation_level = normalized
            self._manual_override = bool(manual_override)
            self._last_reason = reason.strip() or None
            self._last_actor = actor.strip() or "unknown"
            self._last_changed_at = datetime.now(UTC)
        return await self.snapshot()

    async def clear_manual_override(self, *, actor: str, reason: str = "manual override cleared") -> dict[str, Any]:
        async with self._lock:
            self._manual_override = False
            self._last_reason = reason
            self._last_actor = actor.strip() or "unknown"
            self._last_changed_at = datetime.now(UTC)
        return await self.snapshot()

    async def evaluate_from_dashboard(
        self,
        dashboard: dict[str, Any],
        *,
        auto_apply: bool = True,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        alerts: list[dict[str, Any]] = []

        turn_availability = float(dashboard.get("turn_availability", 100.0) or 0.0)
        turn_latency_p95 = float(dashboard.get("turn_latency_p95_ms", 0.0) or 0.0)
        turn_latency_p99 = float(dashboard.get("turn_latency_p99_ms", 0.0) or 0.0)
        replay_pass = float(dashboard.get("replay_validation_pass_rate", 100.0) or 0.0)
        agent_p95 = dashboard.get("agent_latency_ms_p95")
        burn_windows = (
            dashboard.get("error_budget", {}).get("burn_windows", [])
            if isinstance(dashboard.get("error_budget"), dict)
            else []
        )

        def _emit(
            *,
            key: str,
            severity: str,
            message: str,
            metric: str,
            observed: float | None = None,
            target: float | None = None,
        ) -> None:
            alerts.append(
                {
                    "key": key,
                    "severity": severity,
                    "message": message,
                    "metric": metric,
                    "observed": observed,
                    "target": target,
                    "created_at": now,
                }
            )

        if turn_availability < 98.0:
            _emit(
                key="page_turn_availability",
                severity="page",
                message="Turn availability below 98.0% over alert window",
                metric="turn_availability",
                observed=turn_availability,
                target=98.0,
            )
        if turn_latency_p99 > 10000.0:
            _emit(
                key="page_turn_latency_p99",
                severity="page",
                message="Turn p99 latency above 10000ms over alert window",
                metric="turn_latency_p99_ms",
                observed=turn_latency_p99,
                target=10000.0,
            )
        if replay_pass < 99.0:
            _emit(
                key="page_replay_pass_rate",
                severity="page",
                message="Replay validation pass rate below 99.0%",
                metric="replay_validation_pass_rate",
                observed=replay_pass,
                target=99.0,
            )

        if turn_latency_p95 > 4000.0:
            _emit(
                key="ticket_turn_latency_p95",
                severity="ticket",
                message="Turn p95 latency above 4000ms over ticket window",
                metric="turn_latency_p95_ms",
                observed=turn_latency_p95,
                target=4000.0,
            )

        if isinstance(agent_p95, dict):
            for agent, target in AGENT_P95_SLO_MS.items():
                observed_raw = agent_p95.get(agent)
                if not isinstance(observed_raw, (int, float)):
                    continue
                observed = float(observed_raw)
                threshold = target * 1.2
                if observed > threshold:
                    _emit(
                        key=f"ticket_agent_p95_{agent}",
                        severity="ticket",
                        message=f"{agent} p95 latency exceeded 120% of SLO",
                        metric=f"agent_latency_p95_ms[{agent}]",
                        observed=observed,
                        target=threshold,
                    )

        if isinstance(burn_windows, list):
            for row in burn_windows:
                if not isinstance(row, dict):
                    continue
                hours = int(row.get("window_hours", 0) or 0)
                avail_alert = bool(row.get("availability_alert"))
                success_alert = bool(row.get("success_alert"))
                if not (avail_alert or success_alert):
                    continue
                if hours <= 1:
                    severity = "page"
                    key = "page_burn_fast"
                    message = "Fast error-budget burn threshold crossed (1h)"
                else:
                    severity = "ticket"
                    key = f"ticket_burn_{hours}h"
                    message = f"Error-budget burn threshold crossed ({hours}h)"
                _emit(
                    key=key,
                    severity=severity,
                    message=message,
                    metric="error_budget_burn_rate",
                    observed=float(
                        max(
                            float(row.get("availability_burn_rate", 0.0) or 0.0),
                            float(row.get("success_burn_rate", 0.0) or 0.0),
                        )
                    ),
                    target=1.0,
                )

        page_count = sum(1 for alert in alerts if alert.get("severity") == "page")
        ticket_count = sum(1 for alert in alerts if alert.get("severity") == "ticket")
        recommended_level = 0
        if page_count > 0:
            recommended_level = 3
        elif ticket_count > 0:
            recommended_level = 2

        applied_change = False
        previous_level: int
        async with self._lock:
            previous_level = self._degradation_level
            self._active_alerts = list(alerts)
            if auto_apply and self._auto_degrade and not self._manual_override:
                if self._degradation_level != recommended_level:
                    self._degradation_level = recommended_level
                    self._last_reason = "auto from alert evaluation"
                    self._last_actor = "system:auto_alert_eval"
                    self._last_changed_at = now
                    applied_change = True

            current_level = self._degradation_level

        return {
            "alerts_fired": len(alerts),
            "page_alerts": page_count,
            "ticket_alerts": ticket_count,
            "recommended_level": recommended_level,
            "previous_level": previous_level,
            "current_level": current_level,
            "applied_change": applied_change,
            "manual_override": (await self.snapshot())["manual_override"],
            "active_alerts": list(alerts),
        }
