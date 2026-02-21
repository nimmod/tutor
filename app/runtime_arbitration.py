from __future__ import annotations

from typing import Any

from app.canonical_projection import DEFAULT_MASTERY_THRESHOLD
from app.canonical_runtime import RuntimeContractError

LEGAL_NODE_KINDS = {"knowledge", "skill", "exercise"}
FALLBACK_EPSILON = 1e-9
NAVIGATOR_FALLBACK_POLICY = {
    "rule_id": "navigator_fallback_rank_v0",
    "admission_tag": "replay_integrity",
}


def _clamp01(value: float) -> float:
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def _node_kind_map(spec: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in spec.get("nodes", []):
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        kind = node.get("kind")
        if isinstance(node_id, str) and isinstance(kind, str):
            out[node_id] = kind
    return out


def _requires_by_target(spec: dict[str, Any]) -> dict[str, list[tuple[str, float]]]:
    out: dict[str, list[tuple[str, float]]] = {}
    for edge in spec.get("edges", []):
        if not isinstance(edge, dict) or edge.get("relation") != "requires":
            continue
        source = edge.get("source")
        target = edge.get("target")
        if not isinstance(source, str) or not isinstance(target, str):
            continue
        threshold = DEFAULT_MASTERY_THRESHOLD
        metadata = edge.get("metadata")
        if isinstance(metadata, dict):
            raw = metadata.get("mastery_threshold")
            if isinstance(raw, (int, float)):
                threshold = _clamp01(float(raw))
        out.setdefault(target, []).append((source, threshold))
    return out


def _mastery_by_node(learner_view: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    nodes = learner_view.get("nodes")
    if not isinstance(nodes, dict):
        return out
    for node_id, state in nodes.items():
        if not isinstance(node_id, str) or not isinstance(state, dict):
            continue
        mastery = state.get("mastery", 0.0)
        if isinstance(mastery, (int, float)):
            out[node_id] = _clamp01(float(mastery))
    return out


def _node_metric(learner_view: dict[str, Any], node_id: str, key: str, default: float) -> float:
    nodes = learner_view.get("nodes")
    if not isinstance(nodes, dict):
        return default
    state = nodes.get(node_id)
    if not isinstance(state, dict):
        return default
    raw = state.get(key, default)
    if not isinstance(raw, (int, float)):
        return default
    return _clamp01(float(raw))


def generate_legal_candidates(
    spec: dict[str, Any],
    learner_view: dict[str, Any],
    *,
    requested_node: str | None = None,
    allowed_kinds: set[str] | None = None,
) -> list[str]:
    kinds = _node_kind_map(spec)
    requires = _requires_by_target(spec)
    masteries = _mastery_by_node(learner_view)
    allowed = allowed_kinds or LEGAL_NODE_KINDS

    legal: list[str] = []
    for node_id, kind in sorted(kinds.items()):
        if kind not in allowed:
            continue
        parents = requires.get(node_id, [])
        blocked = False
        for parent_id, threshold in parents:
            if masteries.get(parent_id, 0.0) + FALLBACK_EPSILON < threshold:
                blocked = True
                break
        if not blocked:
            legal.append(node_id)

    if requested_node and requested_node in legal:
        legal = [requested_node] + [node for node in legal if node != requested_node]
    return legal


def rank_legal_candidates(legal_candidates: list[str], learner_view: dict[str, Any]) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []
    for node_id in legal_candidates:
        mastery = _node_metric(learner_view, node_id, "mastery", 0.0)
        confidence = _node_metric(learner_view, node_id, "confidence", 0.5)
        forgetting = _node_metric(learner_view, node_id, "forgetting_risk", 0.0)
        interest = _node_metric(learner_view, node_id, "interest", 0.5)
        terms = {
            "mastery_gap": _clamp01(DEFAULT_MASTERY_THRESHOLD - mastery),
            "low_confidence": _clamp01(1.0 - confidence),
            "forgetting_bonus": forgetting,
            "interest_bonus": interest,
        }
        # Lower score is preferred for deterministic fallback.
        score = (
            0.55 * terms["mastery_gap"]
            + 0.30 * terms["low_confidence"]
            - 0.10 * terms["forgetting_bonus"]
            - 0.05 * terms["interest_bonus"]
        )
        ranked.append(
            {
                "node_id": node_id,
                "score": round(score, 6),
                "terms": {k: round(v, 6) for k, v in terms.items()},
            }
        )

    ranked.sort(key=lambda item: (item["score"], item["node_id"]))
    return ranked


def arbitrate_navigator_selection(
    *,
    spec: dict[str, Any],
    learner_view: dict[str, Any],
    navigator_response: dict[str, Any] | None,
    requested_node: str | None = None,
) -> dict[str, Any]:
    legal_candidates = generate_legal_candidates(
        spec,
        learner_view,
        requested_node=requested_node,
    )
    if not legal_candidates:
        raise RuntimeContractError(
            code="NO_LEGAL_MOVE",
            message="No legal candidates available for current learner state",
        )

    ranked = rank_legal_candidates(legal_candidates, learner_view)
    fallback_node = ranked[0]["node_id"]

    status = "timeout"
    proposed_node: str | None = None
    proposed_rationale: str | None = None
    rejection_reason: str | None = None
    accepted = False

    if isinstance(navigator_response, dict):
        raw_status = navigator_response.get("status")
        if isinstance(raw_status, str) and raw_status.strip():
            status = raw_status.strip()
        payload = navigator_response.get("payload")
        if isinstance(payload, dict):
            candidates = payload.get("candidates")
            if isinstance(candidates, list) and candidates:
                first = candidates[0]
                if isinstance(first, dict):
                    raw_node = first.get("node_id")
                    if isinstance(raw_node, str) and raw_node.strip():
                        proposed_node = raw_node.strip()
                    raw_rationale = first.get("rationale")
                    if isinstance(raw_rationale, str) and raw_rationale.strip():
                        proposed_rationale = raw_rationale.strip()

    if status == "ok" and proposed_node and proposed_node in legal_candidates:
        selected_node = proposed_node
        selection_source = "agent"
        accepted = True
    else:
        selected_node = fallback_node
        selection_source = "deterministic_fallback"
        if status == "ok" and proposed_node is None:
            rejection_reason = "missing_candidate"
        elif status == "ok" and proposed_node not in legal_candidates:
            rejection_reason = "candidate_not_legal"
        elif status in {"abstain", "timeout", "invalid_output"}:
            rejection_reason = status
        else:
            rejection_reason = "agent_unavailable"

    return {
        "selected_node": selected_node,
        "selection_source": selection_source,
        "legal_candidates": legal_candidates,
        "deterministic_ranked_candidates": ranked,
        "fallback_selected_node": fallback_node,
        "fallback_policy": dict(NAVIGATOR_FALLBACK_POLICY),
        "agent_selection": {
            "status": status,
            "proposed_node": proposed_node,
            "accepted": accepted,
            "rejection_reason": rejection_reason,
            "rationale": proposed_rationale,
        },
    }
