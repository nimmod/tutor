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


class TurnMetricsResponse(BaseModel):
    since_hours: int
    turns: int
    fatigue_turns: int
    avg_learner_chars: float = 0.0
    avg_tutor_chars: float = 0.0
    by_mode: list[ModeTurnMetrics] = Field(default_factory=list)
