from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from collections.abc import Awaitable, Callable

import asyncpg

from app.timeline_store import commit_turn_atomic

Mode = Literal["learn", "practice", "check", "reflect", "bridge"]
EventType = Literal["attempt", "hint", "skip", "bridge", "reflection"]
AgentName = Literal[
    "learner_modeler",
    "navigator",
    "bridge_planner",
    "pedagogy",
    "assessor",
    "safety_policy",
    "response_editor",
]
AgentStatus = Literal["ok", "abstain", "timeout", "invalid_output", "hard_fail"]

ALLOWED_MODES: set[str] = {"learn", "practice", "check", "reflect", "bridge"}
ALLOWED_EVENT_TYPES: set[str] = {"attempt", "hint", "skip", "bridge", "reflection"}
ALLOWED_AGENTS: set[str] = {
    "learner_modeler",
    "navigator",
    "bridge_planner",
    "pedagogy",
    "assessor",
    "safety_policy",
    "response_editor",
}
ALLOWED_AGENT_STATUSES: set[str] = {"ok", "abstain", "timeout", "invalid_output", "hard_fail"}
ALLOWED_ADMISSION_TAGS: set[str] = {"safety", "legality", "replay_integrity"}
TUTOR_TURN_ERROR_CODES: set[str] = {
    "no_legal_move",
    "bridge_too_long",
    "goal_unavailable",
    "safety_blocked",
    "agent_timeout",
    "internal_error",
}

BRIDGE_PLANNING_TO_TUTOR_ERROR: dict[str, str] = {
    "invalid_goal_missing": "internal_error",
    "invalid_goal_retired_or_unavailable": "goal_unavailable",
    "no_legal_move": "no_legal_move",
    "bridge_too_long": "bridge_too_long",
}
MAX_SAFETY_REWRITE_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class RuntimeContractError(Exception):
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def _safe_fallback_message_for_error(code: str) -> str:
    mapping = {
        "no_legal_move": "I cannot move to that goal yet. Let's choose the closest legal next step.",
        "bridge_too_long": "That route is too long right now. Let's pick a nearer stepping stone.",
        "goal_unavailable": "That goal is unavailable in this curriculum version. Let's choose an alternative.",
        "safety_blocked": "I cannot send that response safely. Let's try a safer phrasing.",
        "agent_timeout": "I hit a timeout deciding the next step. Please try again.",
        "internal_error": "I ran into an internal error. Please try again.",
    }
    return mapping.get(code, mapping["internal_error"])


def make_tutor_turn_error(
    *,
    code: str,
    message: str,
    retryable: bool,
    safe_fallback_message: str | None = None,
) -> dict[str, Any]:
    if code not in TUTOR_TURN_ERROR_CODES:
        raise RuntimeContractError(
            code="TUTOR_TURN_ERROR_INVALID",
            message=f"Unsupported TutorTurnError code '{code}'",
        )
    return {
        "code": code,
        "message": message,
        "safe_fallback_message": safe_fallback_message or _safe_fallback_message_for_error(code),
        "retryable": bool(retryable),
    }


def map_bridge_planning_error_to_tutor_error(planning_error: dict[str, Any]) -> dict[str, Any]:
    payload = _require_dict(
        planning_error,
        code="BRIDGE_ERROR_INVALID",
        message="Bridge planning error must be an object",
    )
    bridge_code = _require_str(payload.get("code"), field="code", code="BRIDGE_ERROR_INVALID")
    tutor_code = BRIDGE_PLANNING_TO_TUTOR_ERROR.get(bridge_code, "internal_error")
    retryable = bool(payload.get("retryable", False))
    message = _require_str(payload.get("message"), field="message", code="BRIDGE_ERROR_INVALID")
    return make_tutor_turn_error(code=tutor_code, message=message, retryable=retryable)


def annotate_stagnation_replan_trace(
    decision_trace: dict[str, Any],
    *,
    replan_triggered: bool = True,
) -> dict[str, Any]:
    trace = _require_dict(
        decision_trace,
        code="DECISION_TRACE_INVALID",
        message="decision_trace must be an object",
    )
    resolution = trace.get("resolution")
    if not isinstance(resolution, dict):
        resolution = {}
        trace["resolution"] = resolution

    extensions = resolution.get("extensions")
    if not isinstance(extensions, dict):
        extensions = {}
        resolution["extensions"] = extensions

    bridge = extensions.get("bridge")
    if not isinstance(bridge, dict):
        bridge = {}
        extensions["bridge"] = bridge

    bridge["execution_signal"] = "stagnation"
    bridge["replan_triggered"] = bool(replan_triggered)
    return trace


def handle_bridge_execution_signal(
    *,
    signal: dict[str, Any],
    decision_trace: dict[str, Any],
    replanning_error: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    payload = _require_dict(
        signal,
        code="BRIDGE_SIGNAL_INVALID",
        message="Bridge execution signal must be an object",
    )
    code = _require_str(payload.get("code"), field="code", code="BRIDGE_SIGNAL_INVALID")
    if code != "stagnation":
        raise RuntimeContractError(
            code="BRIDGE_SIGNAL_INVALID",
            message=f"Unsupported bridge execution signal '{code}'",
        )

    annotate_stagnation_replan_trace(decision_trace, replan_triggered=True)
    if replanning_error is None:
        # Runtime should continue with replanning and return normal TutorTurnResponse if successful.
        return None
    return map_bridge_planning_error_to_tutor_error(replanning_error)


def annotate_safety_retry_trace(
    decision_trace: dict[str, Any],
    *,
    attempts: int,
    failure_reasons: list[str],
    final_pass: bool,
) -> dict[str, Any]:
    trace = _require_dict(
        decision_trace,
        code="DECISION_TRACE_INVALID",
        message="decision_trace must be an object",
    )
    trace["safety_retry"] = {
        "attempts": int(attempts),
        "failure_reasons": [reason for reason in failure_reasons if isinstance(reason, str) and reason.strip()],
        "final_pass": bool(final_pass),
    }
    return trace


def _normalize_blocking_reasons(decision: dict[str, Any]) -> list[str]:
    reasons = decision.get("blocking_reasons")
    if not isinstance(reasons, list):
        return ["safety_rejected"]
    out: list[str] = []
    for item in reasons:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out or ["safety_rejected"]


async def run_safety_rewrite_loop(
    *,
    initial_draft: dict[str, Any],
    evaluate_safety: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    rewrite_draft: Callable[[dict[str, Any], list[str]], Awaitable[dict[str, Any]]],
    max_rewrites: int = MAX_SAFETY_REWRITE_ATTEMPTS,
) -> dict[str, Any]:
    draft = _require_dict(
        initial_draft,
        code="TUTOR_RESPONSE_INVALID",
        message="initial_draft must be an object",
    )
    attempts = 0
    failure_reasons: list[str] = []

    while True:
        decision = _require_dict(
            await evaluate_safety(draft),
            code="SAFETY_POLICY_INVALID",
            message="safety policy result must be an object",
        )
        permitted = bool(decision.get("permitted"))
        if permitted:
            return {
                "final_draft": draft,
                "safety_retry": {
                    "attempts": attempts,
                    "failure_reasons": failure_reasons,
                    "final_pass": True,
                },
            }

        failure_reasons.extend(_normalize_blocking_reasons(decision))
        if attempts >= max_rewrites:
            return {
                "final_draft": None,
                "safety_retry": {
                    "attempts": attempts,
                    "failure_reasons": failure_reasons,
                    "final_pass": False,
                },
                "error": make_tutor_turn_error(
                    code="safety_blocked",
                    message="Safety policy rejected all rewrite attempts",
                    retryable=False,
                ),
            }

        draft = _require_dict(
            await rewrite_draft(draft, _normalize_blocking_reasons(decision)),
            code="TUTOR_RESPONSE_INVALID",
            message="rewrite_draft must return an object",
        )
        attempts += 1


def _require_dict(value: Any, *, code: str, message: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RuntimeContractError(code=code, message=message)
    return value


def _require_str(value: Any, *, field: str, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeContractError(code=code, message=f"{field} is required")
    return value.strip()


def _require_int(value: Any, *, field: str, code: str, minimum: int | None = None) -> int:
    if not isinstance(value, int):
        raise RuntimeContractError(code=code, message=f"{field} must be an integer")
    if minimum is not None and value < minimum:
        raise RuntimeContractError(code=code, message=f"{field} must be >= {minimum}")
    return value


def _require_bool(value: Any, *, field: str, code: str) -> bool:
    if not isinstance(value, bool):
        raise RuntimeContractError(code=code, message=f"{field} must be a boolean")
    return value


def _require_text(value: Any, *, field: str, code: str) -> str:
    if not isinstance(value, str):
        raise RuntimeContractError(code=code, message=f"{field} must be a string")
    return value


def _require_str_list(value: Any, *, field: str, code: str) -> list[str]:
    if not isinstance(value, list):
        raise RuntimeContractError(code=code, message=f"{field} must be a list")
    parsed: list[str] = []
    for idx, item in enumerate(value):
        parsed.append(_require_str(item, field=f"{field}[{idx}]", code=code))
    return parsed


def _validate_message_draft(payload: dict[str, Any], *, field: str, code: str) -> None:
    validate_tutor_turn_response_contract(
        {
            "mode": payload.get("mode"),
            "selected_node": payload.get("selected_node"),
            "learner_message": payload.get("learner_message"),
            "explicit_next_action": payload.get("explicit_next_action"),
            "options": payload.get("options"),
        }
    )


def _validate_agent_request_payload(agent: str, payload: dict[str, Any]) -> None:
    if agent == "learner_modeler":
        projection_input = _require_dict(
            payload.get("projection_input"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.projection_input is required",
        )
        spec_ref = _require_dict(
            projection_input.get("spec_ref"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.projection_input.spec_ref is required",
        )
        _require_str(
            spec_ref.get("curriculum_id"),
            field="payload.projection_input.spec_ref.curriculum_id",
            code="AGENT_ENVELOPE_INVALID",
        )
        _require_int(
            spec_ref.get("curriculum_version"),
            field="payload.projection_input.spec_ref.curriculum_version",
            code="AGENT_ENVELOPE_INVALID",
            minimum=1,
        )
        lineage_versions = projection_input.get("lineage_chain_versions")
        if not isinstance(lineage_versions, list):
            raise RuntimeContractError(
                code="AGENT_ENVELOPE_INVALID",
                message="payload.projection_input.lineage_chain_versions must be a list",
            )
        for idx, item in enumerate(lineage_versions):
            _require_int(
                item,
                field=f"payload.projection_input.lineage_chain_versions[{idx}]",
                code="AGENT_ENVELOPE_INVALID",
                minimum=1,
            )
        events_prefix = _require_dict(
            projection_input.get("events_prefix"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.projection_input.events_prefix is required",
        )
        _require_int(
            events_prefix.get("through_sequence_no"),
            field="payload.projection_input.events_prefix.through_sequence_no",
            code="AGENT_ENVELOPE_INVALID",
            minimum=0,
        )
        return

    if agent == "navigator":
        _require_dict(
            payload.get("learner_view"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.learner_view is required",
        )
        _require_text(
            payload.get("learner_input"),
            field="payload.learner_input",
            code="AGENT_ENVELOPE_INVALID",
        )
        requested_node = payload.get("requested_node")
        if requested_node is not None:
            _require_str(
                requested_node,
                field="payload.requested_node",
                code="AGENT_ENVELOPE_INVALID",
            )
        current_mode = payload.get("current_mode")
        if current_mode is not None:
            _require_str(
                current_mode,
                field="payload.current_mode",
                code="AGENT_ENVELOPE_INVALID",
            )
        max_candidates = payload.get("max_candidates")
        if max_candidates is not None:
            _require_int(
                max_candidates,
                field="payload.max_candidates",
                code="AGENT_ENVELOPE_INVALID",
                minimum=1,
            )
        return

    if agent == "bridge_planner":
        _require_str(
            payload.get("goal_node"),
            field="payload.goal_node",
            code="AGENT_ENVELOPE_INVALID",
        )
        learner_view_basis = _require_dict(
            payload.get("learner_view_basis"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.learner_view_basis is required",
        )
        _require_int(
            learner_view_basis.get("last_event_sequence_no"),
            field="payload.learner_view_basis.last_event_sequence_no",
            code="AGENT_ENVELOPE_INVALID",
            minimum=0,
        )
        _require_str(
            learner_view_basis.get("projection_version"),
            field="payload.learner_view_basis.projection_version",
            code="AGENT_ENVELOPE_INVALID",
        )
        _require_str(
            learner_view_basis.get("scoring_model_version"),
            field="payload.learner_view_basis.scoring_model_version",
            code="AGENT_ENVELOPE_INVALID",
        )
        _require_dict(
            payload.get("learner_view_nodes"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.learner_view_nodes is required",
        )
        return

    if agent == "pedagogy":
        _require_dict(
            payload.get("learner_view"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.learner_view is required",
        )
        _require_str(
            payload.get("selected_node"),
            field="payload.selected_node",
            code="AGENT_ENVELOPE_INVALID",
        )
        mode = _require_str(
            payload.get("mode"),
            field="payload.mode",
            code="AGENT_ENVELOPE_INVALID",
        )
        if mode not in ALLOWED_MODES:
            raise RuntimeContractError(code="AGENT_ENVELOPE_INVALID", message=f"Unsupported payload.mode '{mode}'")
        _require_text(
            payload.get("learner_input"),
            field="payload.learner_input",
            code="AGENT_ENVELOPE_INVALID",
        )
        _require_str(
            payload.get("cognitive_profile"),
            field="payload.cognitive_profile",
            code="AGENT_ENVELOPE_INVALID",
        )
        bridge_context = payload.get("bridge_context")
        if bridge_context is not None:
            context = _require_dict(
                bridge_context,
                code="AGENT_ENVELOPE_INVALID",
                message="payload.bridge_context must be an object",
            )
            _require_str(
                context.get("goal_node"),
                field="payload.bridge_context.goal_node",
                code="AGENT_ENVELOPE_INVALID",
            )
            remaining = context.get("remaining_path")
            if remaining is not None:
                _require_str_list(
                    remaining,
                    field="payload.bridge_context.remaining_path",
                    code="AGENT_ENVELOPE_INVALID",
                )
        content_context = payload.get("content_context")
        if content_context is not None:
            context = _require_dict(
                content_context,
                code="AGENT_ENVELOPE_INVALID",
                message="payload.content_context must be an object",
            )
            _require_str(
                context.get("content_unit_id"),
                field="payload.content_context.content_unit_id",
                code="AGENT_ENVELOPE_INVALID",
            )
            _require_int(
                context.get("content_version"),
                field="payload.content_context.content_version",
                code="AGENT_ENVELOPE_INVALID",
                minimum=1,
            )
            _require_dict(
                context.get("content_body"),
                code="AGENT_ENVELOPE_INVALID",
                message="payload.content_context.content_body must be an object",
            )
            source = _require_str(
                context.get("content_source"),
                field="payload.content_context.content_source",
                code="AGENT_ENVELOPE_INVALID",
            )
            if source not in {
                "published",
                "generated_on_demand",
                "fallback_locale",
                "fallback_profile",
            }:
                raise RuntimeContractError(
                    code="AGENT_ENVELOPE_INVALID",
                    message=f"Unsupported payload.content_context.content_source '{source}'",
                )
        return

    if agent == "assessor":
        _require_str(
            payload.get("selected_node"),
            field="payload.selected_node",
            code="AGENT_ENVELOPE_INVALID",
        )
        mode = _require_str(
            payload.get("mode"),
            field="payload.mode",
            code="AGENT_ENVELOPE_INVALID",
        )
        if mode not in ALLOWED_MODES:
            raise RuntimeContractError(code="AGENT_ENVELOPE_INVALID", message=f"Unsupported payload.mode '{mode}'")
        _require_text(
            payload.get("learner_input"),
            field="payload.learner_input",
            code="AGENT_ENVELOPE_INVALID",
        )
        pedagogy_output = _require_dict(
            payload.get("pedagogy_output"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.pedagogy_output is required",
        )
        _validate_message_draft(
            pedagogy_output,
            field="payload.pedagogy_output",
            code="AGENT_ENVELOPE_INVALID",
        )
        return

    if agent == "safety_policy":
        draft = _require_dict(
            payload.get("draft_response"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.draft_response is required",
        )
        _validate_message_draft(
            draft,
            field="payload.draft_response",
            code="AGENT_ENVELOPE_INVALID",
        )
        validate_event_intents(payload.get("event_intents") if isinstance(payload.get("event_intents"), list) else [])
        learner_context = _require_dict(
            payload.get("learner_context"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.learner_context is required",
        )
        _require_str(
            learner_context.get("readability_profile"),
            field="payload.learner_context.readability_profile",
            code="AGENT_ENVELOPE_INVALID",
        )
        _require_str_list(
            learner_context.get("safety_flags"),
            field="payload.learner_context.safety_flags",
            code="AGENT_ENVELOPE_INVALID",
        )
        _require_int(
            learner_context.get("recent_safety_events"),
            field="payload.learner_context.recent_safety_events",
            code="AGENT_ENVELOPE_INVALID",
            minimum=0,
        )
        return

    if agent == "response_editor":
        safe_draft = _require_dict(
            payload.get("safe_draft"),
            code="AGENT_ENVELOPE_INVALID",
            message="payload.safe_draft is required",
        )
        _validate_message_draft(
            safe_draft,
            field="payload.safe_draft",
            code="AGENT_ENVELOPE_INVALID",
        )
        _require_str(
            payload.get("readability_profile"),
            field="payload.readability_profile",
            code="AGENT_ENVELOPE_INVALID",
        )
        return

    raise RuntimeContractError(code="AGENT_ENVELOPE_INVALID", message=f"Unsupported agent '{agent}'")


def _validate_agent_response_payload(agent: str, status: str, payload: dict[str, Any]) -> None:
    if status != "ok":
        return

    if agent == "learner_modeler":
        _require_dict(
            payload.get("learner_view"),
            code="AGENT_RESPONSE_INVALID",
            message="payload.learner_view is required",
        )
        deterministic_artifacts = payload.get("deterministic_artifacts")
        if deterministic_artifacts is not None:
            _require_dict(
                deterministic_artifacts,
                code="AGENT_RESPONSE_INVALID",
                message="payload.deterministic_artifacts must be an object",
            )
        return

    if agent == "navigator":
        candidates = payload.get("candidates")
        if not isinstance(candidates, list):
            raise RuntimeContractError(code="AGENT_RESPONSE_INVALID", message="payload.candidates must be a list")
        for idx, candidate in enumerate(candidates):
            item = _require_dict(
                candidate,
                code="AGENT_RESPONSE_INVALID",
                message=f"payload.candidates[{idx}] must be an object",
            )
            _require_str(
                item.get("node_id"),
                field=f"payload.candidates[{idx}].node_id",
                code="AGENT_RESPONSE_INVALID",
            )
            if "mode_hint" in item and item["mode_hint"] is not None:
                mode_hint = _require_str(
                    item.get("mode_hint"),
                    field=f"payload.candidates[{idx}].mode_hint",
                    code="AGENT_RESPONSE_INVALID",
                )
                if mode_hint not in ALLOWED_MODES:
                    raise RuntimeContractError(
                        code="AGENT_RESPONSE_INVALID",
                        message=f"payload.candidates[{idx}].mode_hint '{mode_hint}' is unsupported",
                    )
            confidence = item.get("confidence")
            if not isinstance(confidence, (int, float)):
                raise RuntimeContractError(
                    code="AGENT_RESPONSE_INVALID",
                    message=f"payload.candidates[{idx}].confidence must be numeric",
                )
            _require_str(
                item.get("rationale"),
                field=f"payload.candidates[{idx}].rationale",
                code="AGENT_RESPONSE_INVALID",
            )
        _validate_deterministic_ranked_candidates(
            payload.get("deterministic_ranked_candidates"),
            field="payload.deterministic_ranked_candidates",
            code="AGENT_RESPONSE_INVALID",
        )
        return

    if agent == "bridge_planner":
        _require_str(
            payload.get("goal_node"),
            field="payload.goal_node",
            code="AGENT_RESPONSE_INVALID",
        )
        path = _require_str_list(
            payload.get("bridge_path"),
            field="payload.bridge_path",
            code="AGENT_RESPONSE_INVALID",
        )
        if not path:
            raise RuntimeContractError(code="AGENT_RESPONSE_INVALID", message="payload.bridge_path must be non-empty")
        _require_int(
            payload.get("estimated_events"),
            field="payload.estimated_events",
            code="AGENT_RESPONSE_INVALID",
            minimum=0,
        )
        _require_str(
            payload.get("rationale"),
            field="payload.rationale",
            code="AGENT_RESPONSE_INVALID",
        )
        _require_dict(
            payload.get("planning_metadata"),
            code="AGENT_RESPONSE_INVALID",
            message="payload.planning_metadata is required",
        )
        return

    if agent == "pedagogy":
        draft = _require_dict(
            payload.get("draft"),
            code="AGENT_RESPONSE_INVALID",
            message="payload.draft is required",
        )
        _validate_message_draft(
            draft,
            field="payload.draft",
            code="AGENT_RESPONSE_INVALID",
        )
        _require_str(
            payload.get("pedagogy_strategy_class"),
            field="payload.pedagogy_strategy_class",
            code="AGENT_RESPONSE_INVALID",
        )
        return

    if agent == "assessor":
        event_intents = payload.get("event_intents")
        if not isinstance(event_intents, list):
            raise RuntimeContractError(code="AGENT_RESPONSE_INVALID", message="payload.event_intents must be a list")
        validate_event_intents(event_intents)
        evidence_summary = _require_dict(
            payload.get("evidence_summary"),
            code="AGENT_RESPONSE_INVALID",
            message="payload.evidence_summary is required",
        )
        confidence = evidence_summary.get("confidence")
        if not isinstance(confidence, (int, float)):
            raise RuntimeContractError(code="AGENT_RESPONSE_INVALID", message="payload.evidence_summary.confidence must be numeric")
        _require_str(
            evidence_summary.get("rationale"),
            field="payload.evidence_summary.rationale",
            code="AGENT_RESPONSE_INVALID",
        )
        return

    if agent == "safety_policy":
        decision = _require_dict(
            payload.get("decision"),
            code="AGENT_RESPONSE_INVALID",
            message="payload.decision is required",
        )
        _require_bool(
            decision.get("permitted"),
            field="payload.decision.permitted",
            code="AGENT_RESPONSE_INVALID",
        )
        reasons = decision.get("blocking_reasons")
        if not isinstance(reasons, list):
            raise RuntimeContractError(code="AGENT_RESPONSE_INVALID", message="payload.decision.blocking_reasons must be a list")
        for idx, item in enumerate(reasons):
            _require_str(
                item,
                field=f"payload.decision.blocking_reasons[{idx}]",
                code="AGENT_RESPONSE_INVALID",
            )
        rewrite_guidance = decision.get("rewrite_guidance")
        if rewrite_guidance is not None:
            _require_str_list(
                rewrite_guidance,
                field="payload.decision.rewrite_guidance",
                code="AGENT_RESPONSE_INVALID",
            )
        return

    if agent == "response_editor":
        final_draft = _require_dict(
            payload.get("final_draft"),
            code="AGENT_RESPONSE_INVALID",
            message="payload.final_draft is required",
        )
        _validate_message_draft(
            final_draft,
            field="payload.final_draft",
            code="AGENT_RESPONSE_INVALID",
        )
        edit_summary = _require_dict(
            payload.get("edit_summary"),
            code="AGENT_RESPONSE_INVALID",
            message="payload.edit_summary is required",
        )
        _require_bool(
            edit_summary.get("changed"),
            field="payload.edit_summary.changed",
            code="AGENT_RESPONSE_INVALID",
        )
        rules_applied = edit_summary.get("rules_applied")
        if not isinstance(rules_applied, list):
            raise RuntimeContractError(code="AGENT_RESPONSE_INVALID", message="payload.edit_summary.rules_applied must be a list")
        for idx, item in enumerate(rules_applied):
            _require_str(
                item,
                field=f"payload.edit_summary.rules_applied[{idx}]",
                code="AGENT_RESPONSE_INVALID",
            )
        return

    raise RuntimeContractError(code="AGENT_RESPONSE_INVALID", message=f"Unsupported agent '{agent}'")


def _validate_deterministic_ranked_candidates(
    ranked_candidates: Any,
    *,
    field: str,
    code: str,
) -> list[dict[str, Any]]:
    if not isinstance(ranked_candidates, list) or not ranked_candidates:
        raise RuntimeContractError(code=code, message=f"{field} must be a non-empty list")
    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(ranked_candidates):
        payload = _require_dict(
            item,
            code=code,
            message=f"{field}[{idx}] must be an object",
        )
        _require_str(
            payload.get("node_id"),
            field=f"{field}[{idx}].node_id",
            code=code,
        )
        score = payload.get("score")
        if not isinstance(score, (int, float)):
            raise RuntimeContractError(code=code, message=f"{field}[{idx}].score must be numeric")
        parsed.append(payload)
    return parsed


def validate_navigator_trace_extension(decision_trace: dict[str, Any]) -> dict[str, Any]:
    trace = _require_dict(
        decision_trace,
        code="DECISION_TRACE_INVALID",
        message="decision_trace must be an object",
    )
    resolution = trace.get("resolution")
    if not isinstance(resolution, dict):
        return trace
    extensions = resolution.get("extensions")
    if not isinstance(extensions, dict):
        return trace
    navigator = extensions.get("navigator")
    if not isinstance(navigator, dict):
        return trace

    _require_str(
        navigator.get("selected_node"),
        field="decision_trace.resolution.extensions.navigator.selected_node",
        code="DECISION_TRACE_INVALID",
    )
    selection_source = _require_str(
        navigator.get("selection_source"),
        field="decision_trace.resolution.extensions.navigator.selection_source",
        code="DECISION_TRACE_INVALID",
    )
    if selection_source not in {"agent", "deterministic_fallback"}:
        raise RuntimeContractError(
            code="DECISION_TRACE_INVALID",
            message="decision_trace.resolution.extensions.navigator.selection_source must be agent|deterministic_fallback",
        )

    legal_candidates = navigator.get("legal_candidates")
    if not isinstance(legal_candidates, list) or not legal_candidates or not all(
        isinstance(item, str) and item.strip() for item in legal_candidates
    ):
        raise RuntimeContractError(
            code="DECISION_TRACE_INVALID",
            message="decision_trace.resolution.extensions.navigator.legal_candidates must be a non-empty list of node ids",
        )

    _validate_deterministic_ranked_candidates(
        navigator.get("deterministic_ranked_candidates"),
        field="decision_trace.resolution.extensions.navigator.deterministic_ranked_candidates",
        code="DECISION_TRACE_INVALID",
    )

    policy = navigator.get("fallback_policy")
    if isinstance(policy, dict):
        _require_str(
            policy.get("rule_id"),
            field="decision_trace.resolution.extensions.navigator.fallback_policy.rule_id",
            code="DECISION_TRACE_INVALID",
        )
        tag = _require_str(
            policy.get("admission_tag"),
            field="decision_trace.resolution.extensions.navigator.fallback_policy.admission_tag",
            code="DECISION_TRACE_INVALID",
        )
        if tag not in ALLOWED_ADMISSION_TAGS:
            raise RuntimeContractError(
                code="DECISION_TRACE_INVALID",
                message="fallback_policy.admission_tag must be one of safety|legality|replay_integrity",
            )

    agent_selection = navigator.get("agent_selection")
    if not isinstance(agent_selection, dict):
        raise RuntimeContractError(
            code="DECISION_TRACE_INVALID",
            message="decision_trace.resolution.extensions.navigator.agent_selection is required",
        )
    status = _require_str(
        agent_selection.get("status"),
        field="decision_trace.resolution.extensions.navigator.agent_selection.status",
        code="DECISION_TRACE_INVALID",
    )
    if status not in ALLOWED_AGENT_STATUSES:
        raise RuntimeContractError(
            code="DECISION_TRACE_INVALID",
            message="decision_trace.resolution.extensions.navigator.agent_selection.status is invalid",
        )
    accepted = agent_selection.get("accepted")
    if not isinstance(accepted, bool):
        raise RuntimeContractError(
            code="DECISION_TRACE_INVALID",
            message="decision_trace.resolution.extensions.navigator.agent_selection.accepted must be boolean",
        )
    return trace


def extract_governance_latitude_signals(decision_trace: dict[str, Any]) -> dict[str, int]:
    trace = _require_dict(
        decision_trace,
        code="DECISION_TRACE_INVALID",
        message="decision_trace must be an object",
    )
    eligible = 0
    agent_override = 0
    bridge_agent = 0
    fallback = 0

    resolution = trace.get("resolution")
    if not isinstance(resolution, dict):
        return {
            "eligible_decisions": 0,
            "agent_override_events": 0,
            "bridge_agent_selection_events": 0,
            "deterministic_fallback_events": 0,
        }
    extensions = resolution.get("extensions")
    if isinstance(extensions, dict):
        navigator = extensions.get("navigator")
        if isinstance(navigator, dict):
            ranked = navigator.get("deterministic_ranked_candidates")
            selected_node = navigator.get("selected_node")
            selection_source = navigator.get("selection_source")
            if isinstance(ranked, list) and ranked:
                top = ranked[0].get("node_id") if isinstance(ranked[0], dict) else None
                if isinstance(top, str) and isinstance(selected_node, str):
                    eligible += 1
                    if selection_source == "deterministic_fallback":
                        fallback += 1
                    if selection_source == "agent" and selected_node != top:
                        agent_override += 1

        bridge = extensions.get("bridge")
        if isinstance(bridge, dict):
            steps = bridge.get("step_decisions")
            if isinstance(steps, list):
                for step in steps:
                    if not isinstance(step, dict):
                        continue
                    if step.get("selection_source") == "agent":
                        bridge_agent += 1
                    elif step.get("selection_source") == "deterministic_fallback":
                        fallback += 1
                    ranked = step.get("deterministic_ranked_candidates")
                    selected = step.get("selected_node")
                    if isinstance(ranked, list) and ranked:
                        top = ranked[0].get("node_id") if isinstance(ranked[0], dict) else None
                        if isinstance(top, str) and isinstance(selected, str):
                            eligible += 1
                            if step.get("selection_source") == "agent" and selected != top:
                                agent_override += 1

    return {
        "eligible_decisions": eligible,
        "agent_override_events": agent_override,
        "bridge_agent_selection_events": bridge_agent,
        "deterministic_fallback_events": fallback,
    }


def validate_event_intents(event_intents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(event_intents, list):
        raise RuntimeContractError(code="EVENT_INTENTS_INVALID", message="events_to_append must be a list")
    if len(event_intents) > 2:
        raise RuntimeContractError(code="EVENT_INTENTS_TOO_MANY", message="events_to_append cardinality is 0..2")

    normalized: list[dict[str, Any]] = []
    for idx, intent in enumerate(event_intents):
        payload = _require_dict(
            intent,
            code="EVENT_INTENT_INVALID",
            message=f"events_to_append[{idx}] must be an object",
        )
        event_type = _require_str(
            payload.get("event_type"),
            field=f"events_to_append[{idx}].event_type",
            code="EVENT_INTENT_INVALID",
        )
        if event_type not in ALLOWED_EVENT_TYPES:
            raise RuntimeContractError(
                code="EVENT_TYPE_NOT_ALLOWED",
                message=f"events_to_append[{idx}].event_type '{event_type}' is not allowed in runtime turn path",
            )
        if "sequence_no" in payload:
            raise RuntimeContractError(
                code="EVENT_INTENT_SEQUENCE_FORBIDDEN",
                message=f"events_to_append[{idx}] must not include sequence_no",
            )
        _require_str(
            payload.get("node_id"),
            field=f"events_to_append[{idx}].node_id",
            code="EVENT_INTENT_INVALID",
        )
        normalized.append(dict(payload))
    return normalized


def validate_tutor_turn_response_contract(response_payload: dict[str, Any]) -> dict[str, Any]:
    payload = _require_dict(
        response_payload,
        code="TUTOR_RESPONSE_INVALID",
        message="TutorTurnResponse payload must be an object",
    )
    mode = _require_str(payload.get("mode"), field="mode", code="TUTOR_RESPONSE_INVALID")
    if mode not in ALLOWED_MODES:
        raise RuntimeContractError(code="TUTOR_RESPONSE_INVALID_MODE", message=f"Unsupported mode '{mode}'")

    _require_str(payload.get("selected_node"), field="selected_node", code="TUTOR_RESPONSE_INVALID")
    _require_str(
        payload.get("explicit_next_action"),
        field="explicit_next_action",
        code="TUTOR_RESPONSE_INVALID",
    )
    options = payload.get("options")
    if not isinstance(options, list) or not options:
        raise RuntimeContractError(code="TUTOR_RESPONSE_INVALID", message="options must be a non-empty list")
    normalized_options: list[str] = []
    for idx, item in enumerate(options):
        normalized_options.append(
            _require_str(item, field=f"options[{idx}]", code="TUTOR_RESPONSE_INVALID")
        )
    if payload["explicit_next_action"] not in normalized_options:
        raise RuntimeContractError(
            code="EXPLICIT_NEXT_ACTION_NOT_IN_OPTIONS",
            message="explicit_next_action must match one options item",
        )

    learner_message = payload.get("learner_message")
    if not isinstance(learner_message, list) or not learner_message:
        raise RuntimeContractError(
            code="TUTOR_RESPONSE_INVALID",
            message="learner_message must be a non-empty ordered list of chunks",
        )
    for idx, chunk in enumerate(learner_message):
        _require_str(chunk, field=f"learner_message[{idx}]", code="TUTOR_RESPONSE_INVALID")

    return dict(payload)


def validate_agent_request_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    payload = _require_dict(
        envelope,
        code="AGENT_ENVELOPE_INVALID",
        message="AgentRequestEnvelope must be an object",
    )
    _require_str(payload.get("turn_id"), field="turn_id", code="AGENT_ENVELOPE_INVALID")
    _require_str(payload.get("request_id"), field="request_id", code="AGENT_ENVELOPE_INVALID")
    _require_str(payload.get("issued_at"), field="issued_at", code="AGENT_ENVELOPE_INVALID")
    _require_str(payload.get("learner_id"), field="learner_id", code="AGENT_ENVELOPE_INVALID")
    _require_str(payload.get("curriculum_id"), field="curriculum_id", code="AGENT_ENVELOPE_INVALID")
    agent = _require_str(payload.get("agent"), field="agent", code="AGENT_ENVELOPE_INVALID")
    if agent not in ALLOWED_AGENTS:
        raise RuntimeContractError(code="AGENT_ENVELOPE_INVALID", message=f"Unsupported agent '{agent}'")

    as_of = _require_str(payload.get("as_of"), field="as_of", code="AGENT_ENVELOPE_INVALID")
    view_basis = _require_dict(
        payload.get("view_basis"),
        code="AGENT_ENVELOPE_INVALID",
        message="view_basis is required",
    )
    basis_as_of = _require_str(
        view_basis.get("as_of"),
        field="view_basis.as_of",
        code="AGENT_ENVELOPE_INVALID",
    )
    if basis_as_of != as_of:
        raise RuntimeContractError(
            code="AS_OF_MISMATCH",
            message="view_basis.as_of must equal envelope as_of",
        )
    curriculum_version = _require_int(
        payload.get("curriculum_version"),
        field="curriculum_version",
        code="AGENT_ENVELOPE_INVALID",
        minimum=1,
    )
    basis_curriculum_version = _require_int(
        view_basis.get("curriculum_version"),
        field="view_basis.curriculum_version",
        code="AGENT_ENVELOPE_INVALID",
        minimum=1,
    )
    if basis_curriculum_version != curriculum_version:
        raise RuntimeContractError(
            code="CURRICULUM_VERSION_MISMATCH",
            message="view_basis.curriculum_version must equal envelope curriculum_version",
        )
    _require_int(
        view_basis.get("last_event_sequence_no"),
        field="view_basis.last_event_sequence_no",
        code="AGENT_ENVELOPE_INVALID",
        minimum=0,
    )
    _require_str(
        view_basis.get("projection_version"),
        field="view_basis.projection_version",
        code="AGENT_ENVELOPE_INVALID",
    )
    _require_str(
        view_basis.get("scoring_model_version"),
        field="view_basis.scoring_model_version",
        code="AGENT_ENVELOPE_INVALID",
    )
    _require_int(
        payload.get("time_budget_ms"),
        field="time_budget_ms",
        code="AGENT_ENVELOPE_INVALID",
        minimum=1,
    )
    agent_payload = _require_dict(
        payload.get("payload"),
        code="AGENT_ENVELOPE_INVALID",
        message="payload is required",
    )
    _validate_agent_request_payload(agent, agent_payload)
    return dict(payload)


def validate_agent_response_envelope(
    request_envelope: dict[str, Any],
    response_envelope: dict[str, Any],
) -> dict[str, Any]:
    req = validate_agent_request_envelope(request_envelope)
    res = _require_dict(
        response_envelope,
        code="AGENT_RESPONSE_INVALID",
        message="AgentResponseEnvelope must be an object",
    )
    if _require_str(res.get("turn_id"), field="turn_id", code="AGENT_RESPONSE_INVALID") != req["turn_id"]:
        raise RuntimeContractError(
            code="AGENT_RESPONSE_INVALID",
            message="response turn_id must match request turn_id",
        )
    if _require_str(res.get("request_id"), field="request_id", code="AGENT_RESPONSE_INVALID") != req["request_id"]:
        raise RuntimeContractError(
            code="AGENT_RESPONSE_INVALID",
            message="response request_id must match request request_id",
        )
    if _require_str(res.get("agent"), field="agent", code="AGENT_RESPONSE_INVALID") != req["agent"]:
        raise RuntimeContractError(
            code="AGENT_RESPONSE_INVALID",
            message="response agent must match request agent",
        )
    _require_str(res.get("completed_at"), field="completed_at", code="AGENT_RESPONSE_INVALID")
    status = _require_str(res.get("status"), field="status", code="AGENT_RESPONSE_INVALID")
    if status not in ALLOWED_AGENT_STATUSES:
        raise RuntimeContractError(code="AGENT_RESPONSE_INVALID", message=f"Unsupported status '{status}'")
    _require_int(res.get("latency_ms"), field="latency_ms", code="AGENT_RESPONSE_INVALID", minimum=0)
    payload = _require_dict(res.get("payload"), code="AGENT_RESPONSE_INVALID", message="payload is required")
    _validate_agent_response_payload(req["agent"], status, payload)
    diagnostics = res.get("diagnostics")
    if diagnostics is not None:
        diagnostic_payload = _require_dict(
            diagnostics,
            code="AGENT_RESPONSE_INVALID",
            message="diagnostics must be an object",
        )
        if "code" in diagnostic_payload and diagnostic_payload["code"] is not None:
            _require_str(diagnostic_payload["code"], field="diagnostics.code", code="AGENT_RESPONSE_INVALID")
        if "message" in diagnostic_payload and diagnostic_payload["message"] is not None:
            _require_str(diagnostic_payload["message"], field="diagnostics.message", code="AGENT_RESPONSE_INVALID")
        if "details" in diagnostic_payload and diagnostic_payload["details"] is not None:
            _require_dict(
                diagnostic_payload["details"],
                code="AGENT_RESPONSE_INVALID",
                message="diagnostics.details must be an object",
            )
    _require_dict(
        res.get("trace_patch"),
        code="AGENT_RESPONSE_INVALID",
        message="trace_patch is required",
    )
    return dict(res)


def validate_agent_request_batch(
    envelopes: list[dict[str, Any]],
    *,
    turn_as_of: str,
    expected_view_basis: dict[str, Any],
) -> list[dict[str, Any]]:
    if not isinstance(envelopes, list):
        raise RuntimeContractError(code="AGENT_ENVELOPE_INVALID", message="envelopes must be a list")

    normalized: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()
    for env in envelopes:
        parsed = validate_agent_request_envelope(env)
        if parsed["as_of"] != turn_as_of:
            raise RuntimeContractError(
                code="AS_OF_MISMATCH",
                message="all agent request envelopes must match turn as_of",
            )
        if parsed["view_basis"] != expected_view_basis:
            raise RuntimeContractError(
                code="VIEW_BASIS_MISMATCH",
                message="all agent request envelopes must share identical view_basis",
            )
        key = (parsed["turn_id"], parsed["agent"], parsed["request_id"])
        if key in seen_keys:
            raise RuntimeContractError(
                code="REQUEST_ID_NOT_UNIQUE",
                message="request_id must be unique per (turn_id, agent) invocation",
            )
        seen_keys.add(key)
        normalized.append(parsed)
    return normalized


async def commit_tutor_turn(
    pool: asyncpg.Pool,
    *,
    turn_id: str,
    learner_id: str,
    curriculum_id: str,
    current_curriculum_version: int,
    as_of: str,
    response_payload: dict[str, Any],
    events_to_append: list[dict[str, Any]],
    decision_trace: dict[str, Any],
) -> dict[str, Any]:
    normalized_response = validate_tutor_turn_response_contract(response_payload)
    normalized_events = validate_event_intents(events_to_append)
    trace = _require_dict(
        decision_trace,
        code="DECISION_TRACE_INVALID",
        message="decision_trace must be an object",
    )
    view_basis = _require_dict(
        trace.get("view_basis"),
        code="DECISION_TRACE_INVALID",
        message="decision_trace.view_basis is required",
    )
    if _require_str(view_basis.get("as_of"), field="decision_trace.view_basis.as_of", code="DECISION_TRACE_INVALID") != as_of:
        raise RuntimeContractError(
            code="AS_OF_MISMATCH",
            message="decision_trace.view_basis.as_of must equal turn as_of",
        )
    if trace.get("learner_id") != learner_id:
        raise RuntimeContractError(
            code="DECISION_TRACE_INVALID",
            message="decision_trace.learner_id must match turn learner_id",
        )
    if trace.get("curriculum_id") != curriculum_id:
        raise RuntimeContractError(
            code="DECISION_TRACE_INVALID",
            message="decision_trace.curriculum_id must match turn curriculum_id",
        )
    validate_navigator_trace_extension(trace)

    return await commit_turn_atomic(
        pool,
        turn_id=turn_id,
        learner_id=learner_id,
        curriculum_id=curriculum_id,
        current_curriculum_version=current_curriculum_version,
        response_payload=normalized_response,
        event_payloads=normalized_events,
        trace_payload=trace,
    )
