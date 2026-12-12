"""Learning contract with the backend (camelCase on the wire) and the advisor's answer.

Titles, descriptions, names and URLs are untrusted source text: data, never instructions.
"""

from datetime import date
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, model_validator

from app.core.text import normalize_text
from app.schemas.compliance import ContractModel, ScopedResponse, SourceReference


class AccessStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    UNKNOWN = "UNKNOWN"


class LearningStatus(StrEnum):
    COMPLETED = "COMPLETED"
    IN_PROGRESS = "IN_PROGRESS"
    NOT_STARTED = "NOT_STARTED"


class CertificationState(StrEnum):
    VALID = "VALID"
    EXPIRING = "EXPIRING"
    EXPIRED = "EXPIRED"
    UNRESOLVED = "UNRESOLVED"


# --- Backend contract --------------------------------------------------------------------


class ContentRecord(ContractModel):
    """Content is identified by provider and content identifier, not by title or course."""

    provider: str = Field(min_length=1)
    content_id: str = Field(min_length=1)

    @property
    def identity(self) -> tuple[str, str]:
        return normalize_text(self.provider), normalize_text(self.content_id)


class PersonalRecord(ContractModel):
    employee_id: str = Field(min_length=1)


class CatalogueCourse(ContentRecord):
    """Null means that the catalogue does not say; it is never replaced by a guess."""

    course_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    active: bool
    description: str | None = None
    category: str | None = None
    skills: list[str] = []
    target_roles: list[str] = []
    duration_hours: float | None = Field(default=None, ge=0)
    cost_eur: float | None = Field(default=None, ge=0)
    external_url: str | None = None
    prerequisites: list[str] = Field(default=[], description="Values of courseId")
    source: SourceReference


class LearningProfile(PersonalRecord):
    """Null is unknown and an empty list is known to be empty. Neither is ever completed.

    Interests are not part of it: they come only from the goal the user states. The
    professional profile is context for the ranking and proves no skill.
    """

    role: str | None = None
    job_title: str | None = None
    profile: str | None = None
    seniority: str | None = None
    hard_skills: list[str] | None = None
    soft_skills: list[str] | None = None
    source: SourceReference


class LearningRecord(PersonalRecord, ContentRecord):
    title: str
    status: LearningStatus
    completed_on: date | None = None
    observed_hours: float | None = Field(default=None, ge=0)
    source: SourceReference


class LearningAssignment(PersonalRecord, ContentRecord):
    title: str
    mandatory: bool
    completed: bool
    due_date: date | None = None
    source: SourceReference


class PathModule(ContentRecord):
    position: int = Field(ge=1)
    title: str
    mandatory: bool
    completed: bool
    course_active: bool
    duration_hours: float | None = Field(default=None, ge=0)
    source: SourceReference


class LearningPath(PersonalRecord):
    path_id: str = Field(min_length=1)
    title: str
    completed_mandatory: int = Field(ge=0)
    total_mandatory: int = Field(ge=0)
    # Full precision. Required but nullable: null means N/A (no mandatory module).
    progress_percent: float | None = Field(ge=0, le=100)
    modules: list[PathModule]
    source: SourceReference

    @model_validator(mode="after")
    def _check_progress(self) -> Self:
        """Reject contradictory figures. The backend's progress is checked, never replaced."""
        modules = mandatory_modules(self.modules)
        done, total = sum(modules.values()), len(modules)
        if (self.completed_mandatory, self.total_mandatory) != (done, total):
            raise ValueError("the module counts do not match the modules")
        expected = path_progress(done, total)
        if (expected is None) != (self.progress_percent is None):
            raise ValueError("the progress does not match the modules")
        if expected is not None and abs(expected - self.progress_percent) > 0.01:
            raise ValueError("the progress does not match the modules")
        return self


def mandatory_modules(modules: list[PathModule]) -> dict[tuple[str, str], bool]:
    """Completion of each distinct mandatory module."""
    completion: dict[tuple[str, str], bool] = {}
    for module in modules:
        if module.mandatory:
            done = completion.get(module.identity, False) or module.completed
            completion[module.identity] = done
    return completion


def path_progress(completed: int, total: int) -> float | None:
    """Only for mock data and for checking responses: the backend owns the figure."""
    return 100 * completed / total if total else None


class Certification(PersonalRecord):
    certification_id: str = Field(min_length=1)
    name: str
    mandatory: bool
    state: CertificationState
    expires_on: date | None = None
    # Set once a relevant renewal has been validated: this one no longer needs attention.
    superseded_by: str | None = None
    renewal_course_id: str | None = None
    source: SourceReference


class PlatformAccess(PersonalRecord):
    """Explicit entitlement. Learning activity alone never makes it ACTIVE."""

    provider: str = Field(min_length=1)
    status: AccessStatus
    source: SourceReference | None = None

    @model_validator(mode="after")
    def _check_source(self) -> Self:
        if self.status is not AccessStatus.UNKNOWN and self.source is None:
            raise ValueError("a known entitlement needs its source")
        return self


class ApprovalPolicy(ContractModel):
    """Steps in order. Free voluntary enrolment needs none."""

    paid_training_steps: list[str] = Field(min_length=1)
    source: SourceReference


class ProfileResponse(ScopedResponse):
    profile: LearningProfile


class CatalogueResponse(ScopedResponse):
    courses: list[CatalogueCourse]
    truncated: bool = False
    approval_policy: ApprovalPolicy


class HistoryResponse(ScopedResponse):
    records: list[LearningRecord]


class PathsResponse(ScopedResponse):
    paths: list[LearningPath]


class CertificationsResponse(ScopedResponse):
    certifications: list[Certification]


class AccessResponse(ScopedResponse):
    access: list[PlatformAccess]


class LearningContext(
    ProfileResponse,
    CatalogueResponse,
    HistoryResponse,
    PathsResponse,
    CertificationsResponse,
    AccessResponse,
):
    """Everything about one employee in a single response."""

    assignments: list[LearningAssignment]


# --- Ranking configuration ---------------------------------------------------------------


class RankingWeights(BaseModel):
    """Prototype weights, not official business rules."""

    goal_relevance: float = Field(default=40, ge=0)
    role_skill_relevance: float = Field(default=20, ge=0)
    learning_gap: float = Field(default=15, ge=0)
    platform_access: float = Field(default=10, ge=0)
    duration: float = Field(default=10, ge=0)
    cost: float = Field(default=5, ge=0)


# --- Advisor's answer --------------------------------------------------------------------


class ScoreComponent(BaseModel):
    criterion: str
    weight: float
    points: float | None = Field(description="Null when the criterion cannot be evaluated")
    explanation: str


class CourseRecommendation(BaseModel):
    course_id: str
    title: str
    provider: str
    duration_hours: float | None
    cost_eur: float | None
    platform_access: AccessStatus
    relevance_score: float = Field(
        ge=0, le=100, description="Points earned, as a share of the criteria evaluated"
    )
    score_breakdown: list[ScoreComponent]
    recommendation_reason: str
    approval_required: bool | None = Field(description="Null when the cost is unknown")
    approval_steps: list[str] = []
    external_url: str | None
    unmet_prerequisites: list[str] = Field(default=[], description="Values of course_id")
    evidence_references: list[str] = Field(min_length=1)
    limitations: list[str] = []


class LearningPlan(BaseModel):
    """Courses in the order in which to take them."""

    learning_goal: str | None
    ordered_course_recommendations: list[CourseRecommendation] = Field(min_length=1)
    total_duration_hours: float | None = Field(description="Null when a duration is unknown")
    total_cost_eur: float | None = Field(description="Null when a cost is unknown")
    remaining_time_budget: float | None = Field(
        description="Hours left of the total time limit; null without one"
    )
    recommended_next_action: str
    evidence_references: list[str] = Field(min_length=1)
    limitations: list[str] = []


class MandatoryItem(BaseModel):
    """Existing obligation to complete before any recommendation."""

    title: str
    provider: str
    origin: str = Field(description="ASSIGNMENT or LEARNING_PATH")
    due_date: date | None = None
    evidence_references: list[str] = Field(min_length=1)
    limitations: list[str] = []


class PathReport(BaseModel):
    path_id: str
    title: str
    completed_mandatory_modules: int
    total_mandatory_modules: int
    progress_percent: float | None
    display_progress: str
    remaining_mandatory_modules: list[MandatoryItem]
    optional_modules: int
    evidence_references: list[str] = Field(min_length=1)
    validation_issues: list[str] = []


class CertificationReport(BaseModel):
    certification_id: str
    name: str
    mandatory: bool
    state: CertificationState
    expires_on: date | None
    guidance: str
    renewal_course_id: str | None
    evidence_references: list[str] = Field(min_length=1)


class AccessReport(BaseModel):
    provider: str
    status: AccessStatus
    explanation: str
    evidence_references: list[str] = Field(description="Empty when no entitlement is recorded")


class HistoryReport(BaseModel):
    title: str
    provider: str
    status: LearningStatus
    completed_on: date | None
    observed_hours: float | None = Field(description="Null when the provider sent no hours")
    evidence_references: list[str] = Field(min_length=1)


class AddressedGap(BaseModel):
    """Obligation found by another specialist that the recommendations are based on."""

    title: str
    due_date: date | None
    related_course_ids: list[str] = Field(
        description="Recommended courses about its subject. Related is not a substitute"
    )
    evidence_references: list[str] = Field(min_length=1)


class LearningReport(BaseModel):
    employee_id: str | None = Field(description="Null for a catalogue search about nobody")
    mandatory_priorities: list[MandatoryItem] = []
    addressed_gaps: list[AddressedGap] = []
    learning_plan: LearningPlan | None = None
    courses: list[CourseRecommendation] = Field(
        default=[], description="Catalogue search results; limits apply to each course"
    )
    learning_paths: list[PathReport] = []
    certifications: list[CertificationReport] = []
    platform_access: list[AccessReport] = []
    learning_history: list[HistoryReport] = []

    def evidence_references(self) -> set[str]:
        """Every reference made anywhere in the report."""
        plans = [self.learning_plan] if self.learning_plan else []
        claims = [
            *plans,
            *(course for plan in plans for course in plan.ordered_course_recommendations),
            *self.courses,
            *self.mandatory_priorities,
            *self.addressed_gaps,
            *self.learning_paths,
            *(m for path in self.learning_paths for m in path.remaining_mandatory_modules),
            *self.certifications,
            *self.platform_access,
            *self.learning_history,
        ]
        return {reference for claim in claims for reference in claim.evidence_references}
