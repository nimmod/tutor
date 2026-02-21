from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class SubmitRequest(BaseModel):
    session_id: UUID
    message: str = ""
    signal: str | None = None


class SessionStateResponse(BaseModel):
    session_id: UUID
    user_id: UUID
    domain_id: UUID
    domain_name: str
    status: str
    active_mode: str
    objective_concept_id: UUID | None
    objective_concept_name: str | None
    objective_mastery: float = 0.0
    prerequisite_masteries: list[float] = Field(default_factory=list)
    retrieval_indicator: str = "No due review"
    writing_target: WritingTarget | None = None
    tutor_action: str | None = None
    version: int


class WritingTarget(BaseModel):
    demand_level: str
    response_type: str
    target_length: str
    structure: str
    required_elements: list[str] = Field(default_factory=list)
    prompt_hint: str = ""
    rationale: str = ""


class BootstrapResponse(BaseModel):
    session_id: UUID
    user_id: UUID
    domain_id: UUID
    tutor_message: str | None = None


class BootstrapRequest(BaseModel):
    subject: str | None = Field(default=None, min_length=1, max_length=120)


class SubjectSummary(BaseModel):
    subject_id: UUID
    name: str
    parent_subject_id: UUID | None = None
    parent_name: str | None = None
    definition: str | None = None
    scope_kind: str | None = None
    source_notes: str | None = None
    context_notes: str | None = None
    is_default: bool = False
    is_user_defined: bool = False
    is_unlocked: bool = True
    is_completed: bool = False


class SubjectsResponse(BaseModel):
    subjects: list[SubjectSummary] = Field(default_factory=list)


class CreateSubjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_subject_id: UUID | None = None
    parent_subject_name: str | None = Field(default=None, min_length=1, max_length=120)
    definition: str | None = Field(default=None, max_length=4000)
    scope_kind: str | None = Field(default=None, max_length=240)
    source_notes: str | None = Field(default=None, max_length=4000)
    context_notes: str | None = Field(default=None, max_length=4000)


class CreateSubjectResponse(BaseModel):
    subject: SubjectSummary


class UpdateSubjectContextRequest(BaseModel):
    definition: str | None = Field(default=None, max_length=4000)
    scope_kind: str | None = Field(default=None, max_length=240)
    source_notes: str | None = Field(default=None, max_length=4000)
    context_notes: str | None = Field(default=None, max_length=4000)


class UpdateSubjectContextResponse(BaseModel):
    subject: SubjectSummary


class DeleteSubjectResponse(BaseModel):
    deleted_subject_ids: list[UUID] = Field(default_factory=list)


class RegisterUserRequest(BaseModel):
    display_name: str = Field(default="Learner", min_length=1, max_length=120)


class RegisterUserResponse(BaseModel):
    user_id: UUID
    display_name: str
    api_key: str


class AuthUserResponse(BaseModel):
    user_id: UUID
    display_name: str


class AuthUserSummary(BaseModel):
    user_id: UUID
    display_name: str
    api_key: str
    created_at: datetime


class AuthUsersResponse(BaseModel):
    users: list[AuthUserSummary] = Field(default_factory=list)


class BuilderStageInfo(BaseModel):
    key: str
    title: str
    description: str


class BuilderSessionSummary(BaseModel):
    session_id: UUID
    user_id: UUID
    subject: str
    current_stage_index: int = 0
    status: str = "ACTIVE"
    created_at: datetime
    updated_at: datetime


class BuilderMessage(BaseModel):
    id: int
    role: str
    stage_key: str
    content: str
    created_at: datetime


class BuilderArtifact(BaseModel):
    artifact_id: UUID
    stage_key: str
    version: int
    summary: str
    content: str
    profile_snapshot: LearnerProfile
    created_at: datetime


class BuilderSessionResponse(BaseModel):
    session_id: UUID
    user_id: UUID
    subject: str
    current_stage_index: int = 0
    status: str = "ACTIVE"
    stages: list[BuilderStageInfo] = Field(default_factory=list)
    profile_snapshot: LearnerProfile
    subject_context: str | None = None
    created_at: datetime
    updated_at: datetime
    messages: list[BuilderMessage] = Field(default_factory=list)
    artifacts: list[BuilderArtifact] = Field(default_factory=list)


class BuilderSessionsResponse(BaseModel):
    sessions: list[BuilderSessionSummary] = Field(default_factory=list)


class DeleteBuilderSessionResponse(BaseModel):
    deleted_session_id: UUID


class CreateBuilderSessionRequest(BaseModel):
    subject: str | None = Field(default=None, min_length=1, max_length=120)


class BuilderMessageRequest(BaseModel):
    message: str = Field(default="", min_length=1, max_length=8000)


BuilderDecision = Literal["APPROVE", "REVISE"]


class BuilderDecisionRequest(BaseModel):
    decision: BuilderDecision
    notes: str | None = Field(default=None, max_length=4000)


AgeBand = Literal["child", "teen", "adult"]
AbilityLevel = Literal["foundational", "intermediate", "advanced"]
WritingFluency = Literal["emerging", "developing", "proficient", "advanced"]


class LearnerProfile(BaseModel):
    age_band: AgeBand = "adult"
    ability_level: AbilityLevel = "intermediate"
    writing_fluency: WritingFluency = "developing"
    cognitive_style: str = Field(default="mixed", min_length=1, max_length=4000)


class LearnerProfileResponse(BaseModel):
    session_id: UUID
    domain_id: UUID
    profile: LearnerProfile


class UpdateLearnerProfileRequest(BaseModel):
    age_band: AgeBand | None = None
    ability_level: AbilityLevel | None = None
    writing_fluency: WritingFluency | None = None
    cognitive_style: str | None = Field(default=None, min_length=1, max_length=4000)


class DialogueTurn(BaseModel):
    role: str
    content: str


class TurnBrief(BaseModel):
    domain_name: str | None = None
    age_band: str
    ability_level: str = "intermediate"
    writing_fluency: str = "developing"
    cognitive_style: str = "mixed"
    current_objective: UUID | None
    current_objective_name: str | None = None
    active_mode: str
    subject_context: str | None = None
    mastery_snapshot: dict[str, float]
    recent_outcomes: list[str] = Field(default_factory=list)
    recent_format_scores: list[float] = Field(default_factory=list)
    recent_confidence_scores: list[float] = Field(default_factory=list)
    low_stamina_recent: bool = False
    recent_errors: list[str]
    scaffolding_level: int
    fatigue_level: float
    demand_level: str = "L2"
    response_contract: dict[str, Any] | None = None
    tutor_plan: dict[str, Any] | None = None
    recent_dialogue: list[DialogueTurn]


class EvaluationResult(BaseModel):
    concepts_exercised: list[UUID]
    outcome: str
    error_type: str | None
    suggested_next_action: str
    correctness_score: float = Field(default=0.5, ge=0.0, le=1.0)
    format_adherence_score: float = Field(default=0.5, ge=0.0, le=1.0)
    completeness_score: float = Field(default=0.5, ge=0.0, le=1.0)
    structure_score: float = Field(default=0.5, ge=0.0, le=1.0)
    reasoning_clarity_score: float = Field(default=0.5, ge=0.0, le=1.0)
    evidence_use_score: float = Field(default=0.5, ge=0.0, le=1.0)
    confidence_score: float = Field(default=0.5, ge=0.0, le=1.0)
    low_stamina_guardrail: bool = False
    downshift_recommended: bool = False
    scored_at: datetime


class RecoverRequest(BaseModel):
    older_than_seconds: int = Field(default=120, ge=0)


class RecoverResponse(BaseModel):
    recovered: int
    threshold_seconds: int


class AdminHealthResponse(BaseModel):
    status: str
    database_ok: bool
    llm_ok: bool
    llm_provider: str
    llm_detail: str


class ModeTurnMetrics(BaseModel):
    mode: str
    turns: int
    success_count: int
    partial_count: int
    fail_count: int
    success_rate: float = 0.0
    avg_learner_chars: float = 0.0
    avg_tutor_chars: float = 0.0
    avg_retry_count: float = 0.0
    telemetry_turns: int = 0
    response_turns: int = 0
    error_turns: int = 0
    avg_turn_latency_ms: float = 0.0
    p95_turn_latency_ms: float = 0.0
    navigator_fallback_rate: float = 0.0
    legality_reject_count: int = 0
    safety_rewrite_turns: int = 0
    replay_validation_failures: int = 0


class TurnMetricsResponse(BaseModel):
    since_hours: int
    turns: int
    fatigue_turns: int
    avg_learner_chars: float = 0.0
    avg_tutor_chars: float = 0.0
    telemetry_turns: int = 0
    response_turns: int = 0
    error_turns: int = 0
    avg_turn_latency_ms: float = 0.0
    p95_turn_latency_ms: float = 0.0
    navigator_fallback_rate: float = 0.0
    legality_reject_count: int = 0
    legality_reject_rate: float = 0.0
    safety_rewrite_turns: int = 0
    safety_rewrite_rate: float = 0.0
    replay_validation_failures: int = 0
    replay_validation_failure_rate: float = 0.0
    agent_latency_ms_avg: dict[str, float] = Field(default_factory=dict)
    agent_latency_ms_p95: dict[str, float] = Field(default_factory=dict)
    by_mode: list[ModeTurnMetrics] = Field(default_factory=list)


class SLOThresholdBreach(BaseModel):
    metric: str
    observed: float
    target: float
    comparator: str


class SLOErrorBudgetBurnWindow(BaseModel):
    window_hours: int
    threshold_consumption_pct: float
    availability_consumed_pct: float
    success_consumed_pct: float
    availability_burn_rate: float
    success_burn_rate: float
    availability_alert: bool
    success_alert: bool


class SLOErrorBudgetSnapshot(BaseModel):
    monthly_accepted_turns: int
    availability_budget_errors: float
    success_budget_errors: float
    availability_failures_30d: int
    success_failures_30d: int
    availability_consumed_pct: float
    success_consumed_pct: float
    availability_remaining_pct: float
    success_remaining_pct: float
    burn_windows: list[SLOErrorBudgetBurnWindow] = Field(default_factory=list)


class RuntimeSLODashboardResponse(BaseModel):
    since_hours: int
    generated_at: datetime
    accepted_turns: int
    response_turns: int
    error_turns: int
    turn_success_rate: float = 0.0
    turn_availability: float = 0.0
    turn_latency_p50_ms: float = 0.0
    turn_latency_p95_ms: float = 0.0
    turn_latency_p99_ms: float = 0.0
    replay_validation_pass_rate: float = 100.0
    navigator_fallback_rate: float = 0.0
    legality_reject_rate: float = 0.0
    safety_rewrite_rate: float = 0.0
    agent_latency_ms_p95: dict[str, float] = Field(default_factory=dict)
    agent_latency_ms_p99: dict[str, float] = Field(default_factory=dict)
    threshold_breaches: list[SLOThresholdBreach] = Field(default_factory=list)
    error_budget: SLOErrorBudgetSnapshot


class RuntimeOpsAlert(BaseModel):
    key: str
    severity: str
    message: str
    metric: str
    observed: float | None = None
    target: float | None = None
    created_at: datetime


class RuntimeOpsStateResponse(BaseModel):
    degradation_level: int = Field(ge=0, le=3)
    degraded: bool
    manual_override: bool
    inflight_turns: int = Field(ge=0)
    max_inflight: int = Field(ge=1)
    last_reason: str | None = None
    last_actor: str | None = None
    last_changed_at: datetime
    active_alerts: list[RuntimeOpsAlert] = Field(default_factory=list)
    auto_degrade: bool


class RuntimeOpsSetLevelRequest(BaseModel):
    level: int = Field(ge=0, le=3)
    reason: str
    manual_override: bool = True


class RuntimeOpsEvaluateAlertsRequest(BaseModel):
    since_hours: int = Field(default=24 * 28, ge=1, le=24 * 180)
    auto_apply: bool = True


class RuntimeOpsEvaluateAlertsResponse(BaseModel):
    alerts_fired: int
    page_alerts: int
    ticket_alerts: int
    recommended_level: int = Field(ge=0, le=3)
    previous_level: int = Field(ge=0, le=3)
    current_level: int = Field(ge=0, le=3)
    applied_change: bool
    manual_override: bool
    active_alerts: list[RuntimeOpsAlert] = Field(default_factory=list)
    state: RuntimeOpsStateResponse


class ShadowTurnComparison(BaseModel):
    turn_id: str
    mode: Literal["learn", "practice", "check", "reflect", "bridge"]
    legacy: dict[str, Any] = Field(default_factory=dict)
    new: dict[str, Any] = Field(default_factory=dict)
    manual_hard_classes: list[Literal["safety", "legality", "immutability", "replay_integrity"]] = Field(
        default_factory=list
    )
    manual_soft_divergence: bool | None = None


class ShadowComparisonRequest(BaseModel):
    compared_turns: list[ShadowTurnComparison]
    mode_mix_weights: dict[str, float] | None = None
    observed_window_days: int | None = Field(default=None, ge=1)
    stability_window_days_required: int = Field(default=14, ge=1)
    min_sample_size_required: int = Field(default=50000, ge=1)
    batch_key: str | None = None
    notes: str | None = None


class ShadowComparisonPerMode(BaseModel):
    compared_turns: int = 0
    soft_divergences: int = 0
    soft_divergence_rate_pct: float = 0.0
    weight: float = 0.0
    weighted_contribution_pct: float = 0.0


class ShadowComparisonResponse(BaseModel):
    artifact_id: str
    created_at: datetime
    batch_key: str | None = None
    compared_turns: int
    hard_divergence_count: int
    soft_divergence_count: int
    hard_divergence_class_counts: dict[str, int] = Field(default_factory=dict)
    weighted_soft_divergence_rate_pct: float = 0.0
    per_mode: dict[str, ShadowComparisonPerMode] = Field(default_factory=dict)
    observed_window_days: int | None = None
    stability_window_days_required: int
    min_sample_size_required: int
    stability_window_pass: bool
    sample_size_pass: bool
    hard_tier_pass: bool
    soft_tier_pass: bool
    switch_eligible: bool
    blocking_reasons: list[str] = Field(default_factory=list)


class ShadowComparisonRunSummary(BaseModel):
    artifact_id: str
    created_at: datetime
    batch_key: str | None = None
    compared_turns: int
    hard_divergence_count: int
    weighted_soft_divergence_rate_pct: float
    switch_eligible: bool


class ShadowComparisonRunsResponse(BaseModel):
    runs: list[ShadowComparisonRunSummary] = Field(default_factory=list)


class GovernancePatchExpirySummary(BaseModel):
    tracked_patches: int = 0
    expiring_within_7d: int = 0
    expired: int = 0
    soonest_expiry: datetime | None = None


class GovernanceDailyLatitude(BaseModel):
    day: str
    eligible_decisions: int = 0
    fallback_events: int = 0
    fallback_rate: float = 0.0
    agent_override_rate: float = 0.0
    bridge_agent_selection_rate: float = 0.0


class GovernanceLatitudeMetricsResponse(BaseModel):
    since_days: int
    generated_at: datetime
    eligible_decisions: int = 0
    bridge_eligible_decisions: int = 0
    agent_override_events: int = 0
    bridge_agent_selection_events: int = 0
    deterministic_fallback_events: int = 0
    agent_override_rate: float = 0.0
    bridge_agent_selection_rate: float = 0.0
    fallback_selection_rate: float = 0.0
    fallback_dominance_streak: int = 0
    agent_override_rate_low_7d_alert: bool = False
    bridge_agent_selection_rate_low_7d_alert: bool = False
    fallback_dominance_streak_alert: bool = False
    min_daily_decisions: int = 50
    daily: list[GovernanceDailyLatitude] = Field(default_factory=list)
    patch_expiry: GovernancePatchExpirySummary


class CanonicalValidationIssueModel(BaseModel):
    code: str
    message: str
    path: str


class CurriculumSpecImportRequest(BaseModel):
    document: str = Field(min_length=1)
    document_format: Literal["json", "yaml"] = "yaml"
    persist: bool = True


class CurriculumSpecImportResponse(BaseModel):
    curriculum_id: str
    curriculum_version: int
    spec_version: str
    source_format: Literal["json", "yaml"]
    persisted: bool = True
    already_present: bool = False
    warnings: list[CanonicalValidationIssueModel] = Field(default_factory=list)


class CurriculumSpecExportResponse(BaseModel):
    curriculum_id: str
    curriculum_version: int
    spec_version: str
    source_format: Literal["json", "yaml"]
    document_format: Literal["json", "yaml"]
    document: str
    imported_at: datetime


class PipelineEventItem(BaseModel):
    sequence_no: int
    event_id: str
    created_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class PipelineTraceItem(BaseModel):
    trace_id: str
    created_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class PipelineTurnResponseItem(BaseModel):
    turn_id: str
    created_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class PipelineSnapshotResponse(BaseModel):
    learner_id: str
    curriculum_id: str
    timeline_exists: bool
    current_curriculum_version: int | None = None
    events: list[PipelineEventItem] = Field(default_factory=list)
    traces: list[PipelineTraceItem] = Field(default_factory=list)
    latest_response: PipelineTurnResponseItem | None = None
