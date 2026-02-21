from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

DEFAULT_MASTERY_THRESHOLD = 0.70
DEFAULT_DECAY_THRESHOLD = 0.45

ETA_BY_EVENT_TYPE = {
    "attempt": 0.35,
    "bridge": 0.30,
    "reflection": 0.12,
}
BASE_CONFIDENCE_WEIGHT = {
    "attempt": 1.0,
    "bridge": 0.8,
    "reflection": 0.5,
}
LAMBDA_HINT = 0.025
K_CONFIDENCE_RECENT = 8
K_COVERAGE = 4.0
SIGMA_MAX = 0.30
TAU_CONF_DAYS = 30.0
HL_MIN_DAYS = 2.0
HL_MAX_DAYS = 45.0
HL_GAMMA = 2.0


class _NodeStats:
    __slots__ = ("scored_contribs", "hint_eff", "attempts", "engagement_count", "last_seen_at")

    def __init__(self) -> None:
        self.scored_contribs: list[tuple[int, float, float, datetime | None]] = []
        self.hint_eff: float = 0.0
        self.attempts: int = 0
        self.engagement_count: int = 0
        self.last_seen_at: datetime | None = None


class _EffectiveEvent:
    __slots__ = ("sequence_no", "event_id", "event_type", "node_id", "timestamp", "payload", "score_override")

    def __init__(
        self,
        *,
        sequence_no: int,
        event_id: str,
        event_type: str,
        node_id: str | None,
        timestamp: datetime | None,
        payload: dict[str, Any],
        score_override: float | None,
    ) -> None:
        self.sequence_no = sequence_no
        self.event_id = event_id
        self.event_type = event_type
        self.node_id = node_id
        self.timestamp = timestamp
        self.payload = payload
        self.score_override = score_override


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def _clamp01(value: float) -> float:
    if value < 0:
        return 0.0
    if value > 1:
        return 1.0
    return float(value)


def _round6(value: float) -> float:
    return round(float(value), 6)


def _parse_ts(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _days_between(later: datetime, earlier: datetime | None) -> float:
    if earlier is None:
        return 0.0
    delta = (later - earlier).total_seconds() / 86400.0
    return max(0.0, delta)


def _parse_semver_triplet(version: Any) -> tuple[int, int, int] | None:
    if not isinstance(version, str):
        return None
    core = version.strip().split("+", 1)[0].split("-", 1)[0]
    parts = core.split(".")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return None


def _node_kind_map(spec: dict[str, Any]) -> dict[str, str]:
    kinds: dict[str, str] = {}
    for node in spec.get("nodes", []):
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        kind = node.get("kind")
        if isinstance(node_id, str) and isinstance(kind, str):
            kinds[node_id] = kind
    return kinds


def _build_requires(spec: dict[str, Any]) -> dict[str, list[tuple[str, float]]]:
    by_target: dict[str, list[tuple[str, float]]] = {}
    for edge in spec.get("edges", []):
        if not isinstance(edge, dict) or edge.get("relation") != "requires":
            continue
        src = edge.get("source")
        tgt = edge.get("target")
        if not isinstance(src, str) or not isinstance(tgt, str):
            continue
        threshold = DEFAULT_MASTERY_THRESHOLD
        metadata = edge.get("metadata")
        if isinstance(metadata, dict):
            raw = metadata.get("mastery_threshold")
            if _is_finite_number(raw):
                threshold = _clamp01(float(raw))
        by_target.setdefault(tgt, []).append((src, threshold))
    return by_target


def _build_comprises(spec: dict[str, Any]) -> dict[str, list[str]]:
    by_source: dict[str, list[str]] = {}
    for edge in spec.get("edges", []):
        if not isinstance(edge, dict) or edge.get("relation") != "comprises":
            continue
        src = edge.get("source")
        tgt = edge.get("target")
        if isinstance(src, str) and isinstance(tgt, str):
            by_source.setdefault(src, []).append(tgt)
    return by_source


def _default_score_for_event(event: _EffectiveEvent) -> float | None:
    event_type = event.event_type
    evidence = event.payload.get("evidence") if isinstance(event.payload.get("evidence"), dict) else {}

    if event.score_override is not None:
        return _clamp01(event.score_override)

    explicit_score = evidence.get("score")
    if _is_finite_number(explicit_score):
        return _clamp01(float(explicit_score))

    if event_type == "attempt":
        hints_used = evidence.get("hints_used")
        if _is_finite_number(hints_used):
            hints = max(0.0, min(4.0, float(hints_used)))
            return _clamp01(1.0 - 0.15 * hints)
        return 0.55

    if event_type == "bridge":
        return 0.75

    if event_type == "reflection":
        raw = evidence.get("raw") if isinstance(evidence.get("raw"), dict) else {}
        self_score = raw.get("self_score")
        if _is_finite_number(self_score):
            return _clamp01(float(self_score))
        return 0.60

    return None


def _spec_by_version(current_spec: dict[str, Any], lineage_chain: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    by_version: dict[int, dict[str, Any]] = {}
    current_version = current_spec.get("curriculum_version")
    if isinstance(current_version, int):
        by_version[current_version] = current_spec
    for spec in lineage_chain:
        if not isinstance(spec, dict):
            continue
        ver = spec.get("curriculum_version")
        if isinstance(ver, int):
            by_version.setdefault(ver, spec)
    return by_version


def _resolve_event_spec(
    *, current_spec: dict[str, Any], lineage_chain: list[dict[str, Any]], event_version: int | None
) -> dict[str, Any]:
    if not isinstance(event_version, int):
        return current_spec
    by_version = _spec_by_version(current_spec, lineage_chain)
    return by_version.get(event_version, current_spec)


def _resolve_stage_a_targets(event_spec: dict[str, Any], event: _EffectiveEvent) -> dict[str, float]:
    node_id = event.node_id
    if not isinstance(node_id, str):
        return {}

    node_kind = _node_kind_map(event_spec).get(node_id)
    if node_kind is None:
        return {}

    targets: dict[str, float] = {}

    if node_kind in {"knowledge", "skill"}:
        targets[node_id] = 1.0
        return targets

    if node_kind == "milestone":
        return targets

    if node_kind == "exercise":
        has_external = False
        for edge in event_spec.get("edges", []):
            if not isinstance(edge, dict):
                continue
            relation = edge.get("relation")
            src = edge.get("source")
            tgt = edge.get("target")

            if relation == "assessed_by" and isinstance(src, str) and tgt == node_id:
                targets[src] = max(targets.get(src, 0.0), 1.0)
                has_external = True

            if relation == "practices" and src == node_id and isinstance(tgt, str):
                targets[tgt] = max(targets.get(tgt, 0.0), 0.6)
                has_external = True

        self_weight = 0.4 if has_external else 1.0
        targets[node_id] = max(targets.get(node_id, 0.0), self_weight)

    return targets


def _apply_lineage_hop(
    current_weights: dict[str, float],
    *,
    hop_spec: dict[str, Any],
) -> dict[str, float]:
    lineage = hop_spec.get("lineage")
    nodes = hop_spec.get("nodes")
    if not isinstance(lineage, dict) or not isinstance(nodes, list):
        return current_weights

    current_ids = {
        node.get("id") for node in nodes if isinstance(node, dict) and isinstance(node.get("id"), str)
    }

    mapping_lookup: dict[str, tuple[str, list[str]]] = {}
    for mapping in lineage.get("mappings", []):
        if not isinstance(mapping, dict):
            continue
        mtype = mapping.get("type")
        raw_from = mapping.get("from")
        raw_to = mapping.get("to")

        from_ids: list[str] = []
        if isinstance(raw_from, str):
            from_ids = [raw_from]
        elif isinstance(raw_from, list):
            from_ids = [item for item in raw_from if isinstance(item, str)]

        to_ids: list[str] = []
        if isinstance(raw_to, str):
            to_ids = [raw_to]
        elif isinstance(raw_to, list):
            to_ids = [item for item in raw_to if isinstance(item, str)]

        for from_id in from_ids:
            mapping_lookup[from_id] = (str(mtype), to_ids)

    next_weights: dict[str, float] = {}
    for node_id, weight in current_weights.items():
        if weight <= 0:
            continue
        mapping = mapping_lookup.get(node_id)
        if mapping is None:
            # implicit unchanged carry-forward
            if node_id in current_ids:
                next_weights[node_id] = min(1.0, next_weights.get(node_id, 0.0) + weight)
            continue

        mtype, to_ids = mapping
        if mtype == "retired":
            continue

        if mtype == "split":
            if not to_ids:
                continue
            share = weight / float(len(to_ids))
            for tgt in to_ids:
                next_weights[tgt] = min(1.0, next_weights.get(tgt, 0.0) + share)
            continue

        if not to_ids:
            continue

        # unchanged / rename / merge all transfer full weight to targets
        for tgt in to_ids:
            next_weights[tgt] = min(1.0, next_weights.get(tgt, 0.0) + weight)

    return next_weights


def _map_targets_to_current(
    stage_a_targets: dict[str, float],
    *,
    current_spec: dict[str, Any],
    lineage_chain: list[dict[str, Any]],
    event_version: int | None,
) -> dict[str, float]:
    if not isinstance(event_version, int):
        return stage_a_targets

    current_version = current_spec.get("curriculum_version")
    if not isinstance(current_version, int) or event_version >= current_version:
        return stage_a_targets

    specs_for_hops = []
    for spec in lineage_chain:
        if not isinstance(spec, dict):
            continue
        ver = spec.get("curriculum_version")
        if isinstance(ver, int) and event_version < ver <= current_version:
            specs_for_hops.append(spec)

    if current_spec not in specs_for_hops:
        specs_for_hops.append(current_spec)

    specs_for_hops.sort(key=lambda s: int(s.get("curriculum_version", 0)))

    weights = dict(stage_a_targets)
    for hop_spec in specs_for_hops:
        hop_version = hop_spec.get("curriculum_version")
        if not isinstance(hop_version, int) or hop_version <= event_version:
            continue
        weights = _apply_lineage_hop(weights, hop_spec=hop_spec)
    return {node_id: min(1.0, weight) for node_id, weight in weights.items() if weight > 0}


def _resolve_targets(
    *,
    current_spec: dict[str, Any],
    lineage_chain: list[dict[str, Any]],
    event: _EffectiveEvent,
) -> dict[str, float]:
    event_version = event.payload.get("curriculum_version_at_event")
    event_spec = _resolve_event_spec(
        current_spec=current_spec, lineage_chain=lineage_chain, event_version=event_version
    )
    stage_a = _resolve_stage_a_targets(event_spec, event)
    mapped = _map_targets_to_current(
        stage_a,
        current_spec=current_spec,
        lineage_chain=lineage_chain,
        event_version=event_version if isinstance(event_version, int) else None,
    )
    return mapped


def _effective_events(events: list[dict[str, Any]]) -> list[_EffectiveEvent]:
    sorted_events = sorted(
        [event for event in events if isinstance(event, dict)],
        key=lambda event: int(event.get("sequence_no", 0)),
    )

    non_corrections: dict[str, _EffectiveEvent] = {}
    for event in sorted_events:
        event_id = event.get("event_id")
        event_type = event.get("event_type")
        if not isinstance(event_id, str) or not isinstance(event_type, str):
            continue
        sequence_no = event.get("sequence_no")
        if not isinstance(sequence_no, int):
            continue
        if event_type == "correction":
            continue
        non_corrections[event_id] = _EffectiveEvent(
            sequence_no=sequence_no,
            event_id=event_id,
            event_type=event_type,
            node_id=event.get("node_id") if isinstance(event.get("node_id"), str) else None,
            timestamp=_parse_ts(event.get("timestamp")),
            payload=dict(event),
            score_override=None,
        )

    active: dict[str, bool] = {event_id: True for event_id in non_corrections}
    for event in sorted_events:
        if event.get("event_type") != "correction":
            continue
        evidence = event.get("evidence")
        if not isinstance(evidence, dict):
            continue
        target_event_id = evidence.get("target_event_id")
        correction_type = evidence.get("correction_type")
        if not isinstance(target_event_id, str) or target_event_id not in non_corrections:
            continue
        if not isinstance(correction_type, str):
            continue

        target = non_corrections[target_event_id]
        raw = evidence.get("raw") if isinstance(evidence.get("raw"), dict) else {}

        if correction_type == "duplicate":
            active[target_event_id] = False
            continue

        if correction_type == "evidence_override":
            override = raw.get("override") if isinstance(raw.get("override"), dict) else None
            if isinstance(override, dict):
                event_evidence = (
                    target.payload.get("evidence")
                    if isinstance(target.payload.get("evidence"), dict)
                    else {}
                )
                merged = dict(event_evidence)
                merged.update(override)
                target.payload["evidence"] = merged
            active[target_event_id] = True
            continue

        if correction_type == "scoring_error":
            corrected_score = raw.get("corrected_score")
            if _is_finite_number(corrected_score):
                target.score_override = _clamp01(float(corrected_score))
            active[target_event_id] = True
            continue

        # administrative and unknown correction types are scoring no-ops.

    effective = [
        event
        for event_id, event in non_corrections.items()
        if active.get(event_id, True)
    ]
    effective.sort(key=lambda e: e.sequence_no)
    return effective


def _compute_confidence(
    stats: _NodeStats,
    *,
    as_of: datetime,
) -> float:
    scored = stats.scored_contribs[-K_CONFIDENCE_RECENT:]
    if not scored:
        return 0.0

    q_sum = sum(q for _, _, q, _ in scored)
    n_eff = q_sum
    hint_rate_raw = stats.hint_eff / max(1.0, n_eff)
    hint_rate = _clamp01(hint_rate_raw)

    coverage = 1.0 - math.exp(-n_eff / K_COVERAGE)

    if len(scored) < 2 or n_eff < 1.5:
        consistency = 0.50
    else:
        mu = sum(q * x for _, x, q, _ in scored) / q_sum
        sigma_w = math.sqrt(sum(q * ((x - mu) ** 2) for _, x, q, _ in scored) / q_sum)
        consistency = 1.0 - min(1.0, sigma_w / SIGMA_MAX)

    last_scored_at = max((ts for _, _, _, ts in scored if ts is not None), default=None)
    if last_scored_at is None:
        recency = 0.0
    else:
        recency = math.exp(-_days_between(as_of, last_scored_at) / TAU_CONF_DAYS)

    confidence = (
        0.50 * coverage
        + 0.35 * consistency
        + 0.15 * recency
        - 0.10 * hint_rate
    )
    return _clamp01(confidence)


def _compute_forgetting_risk(
    *,
    mastery: float,
    confidence: float,
    scored_count: int,
    last_seen_at: datetime | None,
    as_of: datetime,
) -> float:
    if scored_count <= 0:
        return 0.0

    strength = _clamp01(0.70 * mastery + 0.30 * confidence)
    half_life_days = HL_MIN_DAYS + (HL_MAX_DAYS - HL_MIN_DAYS) * (strength**HL_GAMMA)
    retention = 2.0 ** (-_days_between(as_of, last_seen_at) / half_life_days)
    return _clamp01(1.0 - retention)


def _compute_disposition(
    *,
    node_id: str,
    mastery: float,
    forgetting_risk: float,
    engagement_count: int,
    requires_by_target: dict[str, list[tuple[str, float]]],
    mastery_by_node: dict[str, float],
) -> str:
    for parent_node, required_threshold in requires_by_target.get(node_id, []):
        if mastery_by_node.get(parent_node, 0.0) < required_threshold:
            return "blocked"

    if mastery >= DEFAULT_MASTERY_THRESHOLD and forgetting_risk > DEFAULT_DECAY_THRESHOLD:
        return "decaying"
    if mastery >= DEFAULT_MASTERY_THRESHOLD:
        return "achieved"
    if engagement_count > 0:
        return "in_progress"
    return "available"


def _derive_milestone_mastery(
    *,
    node_kind_by_id: dict[str, str],
    mastery_by_node: dict[str, float],
    comprises_by_source: dict[str, list[str]],
) -> None:
    for milestone_id, members in comprises_by_source.items():
        if node_kind_by_id.get(milestone_id) != "milestone":
            continue
        member_masteries = [mastery_by_node.get(member, 0.0) for member in members]
        mastery_by_node[milestone_id] = min(member_masteries) if member_masteries else 0.0


def project(
    spec: dict[str, Any],
    lineage_chain: list[dict[str, Any]],
    events: list[dict[str, Any]],
    as_of: str,
    *,
    projection_version: str = "1.0.0",
    scoring_model_version: str = "1.0.1",
) -> dict[str, Any]:
    as_of_dt = _parse_ts(as_of)
    if as_of_dt is None:
        raise ValueError("as_of must be a valid timestamp")

    node_kind_by_id = _node_kind_map(spec)
    mastery_by_node = {node_id: 0.0 for node_id in node_kind_by_id}
    confidence_by_node = {node_id: 0.0 for node_id in node_kind_by_id}
    forgetting_by_node = {node_id: 0.0 for node_id in node_kind_by_id}
    stats_by_node = {node_id: _NodeStats() for node_id in node_kind_by_id}

    effective_events = _effective_events(events)

    for event in effective_events:
        score = _default_score_for_event(event)
        targets = _resolve_targets(
            current_spec=spec,
            lineage_chain=lineage_chain,
            event=event,
        )

        for target_id, weight in targets.items():
            if target_id not in node_kind_by_id:
                continue
            if weight <= 0:
                continue

            stats = stats_by_node[target_id]
            stats.engagement_count += 1

            if event.timestamp is not None and (stats.last_seen_at is None or event.timestamp > stats.last_seen_at):
                stats.last_seen_at = event.timestamp

            if event.event_type in {"attempt", "bridge", "reflection"} and score is not None:
                eta = ETA_BY_EVENT_TYPE[event.event_type]
                prev = mastery_by_node[target_id]
                delta = eta * weight * (score - prev)
                mastery_by_node[target_id] = _clamp01(prev + delta)
                q = BASE_CONFIDENCE_WEIGHT[event.event_type] * weight
                stats.scored_contribs.append((event.sequence_no, score, q, event.timestamp))
                if event.event_type == "attempt":
                    stats.attempts += 1

            elif event.event_type == "hint":
                prev = mastery_by_node[target_id]
                penalty = LAMBDA_HINT * (0.30 + 0.70 * prev) * weight
                mastery_by_node[target_id] = _clamp01(prev - penalty)
                stats.hint_eff += 0.5 * weight

    _derive_milestone_mastery(
        node_kind_by_id=node_kind_by_id,
        mastery_by_node=mastery_by_node,
        comprises_by_source=_build_comprises(spec),
    )

    requires_by_target = _build_requires(spec)

    for node_id, stats in stats_by_node.items():
        confidence_by_node[node_id] = _compute_confidence(stats, as_of=as_of_dt)
        forgetting_by_node[node_id] = _compute_forgetting_risk(
            mastery=mastery_by_node[node_id],
            confidence=confidence_by_node[node_id],
            scored_count=len(stats.scored_contribs),
            last_seen_at=stats.last_seen_at,
            as_of=as_of_dt,
        )

    nodes_payload: dict[str, dict[str, Any]] = {}
    for node_id in node_kind_by_id:
        stats = stats_by_node[node_id]
        mastery = _clamp01(mastery_by_node[node_id])
        confidence = _clamp01(confidence_by_node[node_id])
        forgetting_risk = _clamp01(forgetting_by_node[node_id])

        disposition = _compute_disposition(
            node_id=node_id,
            mastery=mastery,
            forgetting_risk=forgetting_risk,
            engagement_count=stats.engagement_count,
            requires_by_target=requires_by_target,
            mastery_by_node=mastery_by_node,
        )

        nodes_payload[node_id] = {
            "mastery": _round6(mastery),
            "confidence": _round6(confidence),
            "attempts": int(stats.attempts),
            "interest": 0.5,
            "forgetting_risk": _round6(forgetting_risk),
            "last_seen_at": _iso(stats.last_seen_at),
            "disposition": disposition,
        }

    last_event_sequence_no = 0
    learner_id: str | None = None
    for event in sorted(
        [event for event in events if isinstance(event, dict)],
        key=lambda item: int(item.get("sequence_no", 0)),
    ):
        raw_seq = event.get("sequence_no")
        if isinstance(raw_seq, int):
            last_event_sequence_no = max(last_event_sequence_no, raw_seq)
        if learner_id is None:
            candidate = event.get("learner_id")
            if isinstance(candidate, str) and candidate:
                learner_id = candidate

    return {
        "learner_id": learner_id,
        "curriculum_id": spec.get("curriculum_id"),
        "curriculum_version": spec.get("curriculum_version"),
        "projected_at": _iso(datetime.now(UTC)),
        "last_event_sequence_no": last_event_sequence_no,
        "as_of": _iso(as_of_dt),
        "projection_version": projection_version,
        "projection_components": {"scoring_model_version": scoring_model_version},
        "nodes": nodes_payload,
    }
