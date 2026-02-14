from __future__ import annotations

from datetime import datetime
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
    version: int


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


class DialogueTurn(BaseModel):
    role: str
    content: str


class TurnBrief(BaseModel):
    age_band: str
    current_objective: UUID | None
    active_mode: str
    subject_context: str | None = None
    mastery_snapshot: dict[str, float]
    recent_errors: list[str]
    scaffolding_level: int
    fatigue_level: float
    recent_dialogue: list[DialogueTurn]


class EvaluationResult(BaseModel):
    concepts_exercised: list[UUID]
    outcome: str
    error_type: str | None
    suggested_next_action: str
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
