"""Contract of the chat endpoint, and the draft the model writes for it."""

from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.agent import AgentType, ExecutionMode
from app.schemas.execution import Evidence, OverallStatus, TokenUsage, ToolUsage


class ActionType(StrEnum):
    """What the application can open for a suggestion. Nothing is ever executed here."""

    VIEW_EMPLOYEE = "VIEW_EMPLOYEE"
    VIEW_COURSE = "VIEW_COURSE"
    VIEW_LEARNING_PATH = "VIEW_LEARNING_PATH"
    REVIEW_TRAINING_REQUEST = "REVIEW_TRAINING_REQUEST"
    PREPARE_REMINDER = "PREPARE_REMINDER"
    REVIEW_DIRECTORY_EXCEPTION = "REVIEW_DIRECTORY_EXCEPTION"
    VIEW_KPI_DETAILS = "VIEW_KPI_DETAILS"
    NONE = "NONE"


class GenerationMode(StrEnum):
    LIVE_LLM = "LIVE_LLM"
    DETERMINISTIC_FALLBACK = "DETERMINISTIC_FALLBACK"


class FallbackReason(StrEnum):
    """Why the answer was written by code."""

    # The model was not needed.
    SIMPLE_ANSWER = "SIMPLE_ANSWER"
    NO_DATA = "NO_DATA"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    FORBIDDEN = "FORBIDDEN"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    # The model could not be used, or its answer was refused.
    MODEL_TIMEOUT = "MODEL_TIMEOUT"
    MODEL_RATE_LIMITED = "MODEL_RATE_LIMITED"
    MODEL_QUOTA_EXHAUSTED = "MODEL_QUOTA_EXHAUSTED"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    INVALID_MODEL_RESPONSE = "INVALID_MODEL_RESPONSE"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    UNSUPPORTED_CLAIMS = "UNSUPPORTED_CLAIMS"


class ValidationOutcome(StrEnum):
    PASSED = "PASSED"
    CORRECTED = "CORRECTED"  # Some parts were replaced by their evidence, or left out.
    REJECTED = "REJECTED"  # The model's answer was not used.
    NOT_APPLICABLE = "NOT_APPLICABLE"  # There was no model answer to check.


class IssueCode(StrEnum):
    """What was wrong with a part of the model's answer. It never contains its words."""

    EMPTY = "EMPTY"
    NO_EVIDENCE = "NO_EVIDENCE"
    UNKNOWN_FACT = "UNKNOWN_FACT"
    UNSUPPORTED_NUMBER = "UNSUPPORTED_NUMBER"
    UNSUPPORTED_PERCENTAGE = "UNSUPPORTED_PERCENTAGE"
    UNSUPPORTED_DATE = "UNSUPPORTED_DATE"
    WRONG_SUBJECT = "WRONG_SUBJECT"
    UNKNOWN_IDENTIFIER = "UNKNOWN_IDENTIFIER"
    UNKNOWN_NAME = "UNKNOWN_NAME"
    CLAIMED_EXECUTION = "CLAIMED_EXECUTION"
    UNPROVEN_EQUIVALENCE = "UNPROVEN_EQUIVALENCE"
    UNPROVEN_TREND = "UNPROVEN_TREND"
    UNPROVEN_CAUSE = "UNPROVEN_CAUSE"
    CONTRADICTS_EVIDENCE = "CONTRADICTS_EVIDENCE"
    HIDDEN_CONFLICT = "HIDDEN_CONFLICT"
    WRONG_LANGUAGE = "WRONG_LANGUAGE"
    UNSUPPORTED_ACTION = "UNSUPPORTED_ACTION"
    # A figure of the evidence, about something else: employees for obligations, for example.
    WRONG_QUANTITY = "WRONG_QUANTITY"
    # A compliance rate given as a completion rate, or the reverse.
    WRONG_METRIC = "WRONG_METRIC"
    # An organization-wide figure outside the authorized scope of the answer.
    WRONG_SCOPE = "WRONG_SCOPE"
    # An optional course called mandatory, or the assigned one called optional.
    WRONG_COURSE_TYPE = "WRONG_COURSE_TYPE"


# --- Draft written by the model ------------------------------------------------------------


class DraftStatement(BaseModel):
    text: str
    fact_ids: list[str] = Field(description="Facts that support the text, such as F1")


class DraftRecommendation(BaseModel):
    title: str = Field(description="Short imperative title in sentence case")
    explanation: str = Field(description="Why, in one sentence based on the facts")
    action_type: Literal[
        "VIEW_EMPLOYEE",
        "VIEW_COURSE",
        "VIEW_LEARNING_PATH",
        "REVIEW_TRAINING_REQUEST",
        "PREPARE_REMINDER",
        "REVIEW_DIRECTORY_EXCEPTION",
        "VIEW_KPI_DETAILS",
        "NONE",
    ]
    fact_ids: list[str] = Field(description="Facts that justify it")


class DraftTranslation(BaseModel):
    limitation_id: str
    text: str


class SynthesisDraft(BaseModel):
    """Final answer, written only from the given facts."""

    answer: list[DraftStatement] = Field(
        description="The direct answer: one to four short paragraphs in reading order"
    )
    executive_summary: list[DraftStatement] = Field(
        default=[],
        description="At most one paragraph of two sentences. Empty for a simple question",
    )
    key_findings: list[DraftStatement] = Field(
        default=[], description="At most six distinct findings, one sentence each"
    )
    recommendations: list[DraftRecommendation] = Field(
        default=[], description="Most urgent first; as many as requested, at most five"
    )
    limitations: list[DraftTranslation] = Field(
        default=[], description="Translations of the given limitations. Empty in English"
    )


# --- Response ------------------------------------------------------------------------------


class KeyFinding(BaseModel):
    statement: str
    severity: str | None = None
    finding_ids: list[str]
    evidence_references: list[str] = Field(min_length=1)


class SuggestedAction(BaseModel):
    """A suggestion only. Any change needs a person, and the backend's own authorization."""

    title: str
    explanation: str
    priority: int = Field(ge=1, description="1 is the most urgent")
    supporting_evidence: list[str] = Field(min_length=1)
    action_type: ActionType
    target: str | None = Field(
        default=None, description="Identifier or title to open, when there is exactly one"
    )
    requires_confirmation: bool = Field(
        description="True when the suggestion leads to a business change"
    )


class ValidationReport(BaseModel):
    outcome: ValidationOutcome
    checked_parts: int = 0
    replaced_parts: int = Field(default=0, description="Replaced by the text of their evidence")
    removed_parts: int = 0
    issues: list[IssueCode] = []


class ChatAnswer(BaseModel):
    """The validated content of the response."""

    answer: str
    executive_summary: str | None = None
    key_findings: list[KeyFinding] = []
    recommended_actions: list[SuggestedAction] = []
    evidence_references: list[str] = []
    data_limitations: list[str] = []
    suggested_questions: list[str] = []
    language: str = Field(description="Language of the answer: en, fr or pt")
    generation_mode: GenerationMode
    fallback_reason: FallbackReason | None = None
    validation: ValidationReport


class ChatTokenUsage(BaseModel):
    planning: TokenUsage
    synthesis: TokenUsage
    total: TokenUsage


class ChatLatency(BaseModel):
    planning_ms: float
    orchestration_ms: float
    synthesis_ms: float = Field(description="Writing and validating the answer")
    total_ms: float


class ChatMetadata(BaseModel):
    language: str
    generation_mode: GenerationMode
    fallback_reason: FallbackReason | None = Field(description="Null for LIVE_LLM")
    evidence_mode: Literal["MOCK", "REAL"]
    llm_calls: int
    tool_calls: int
    latency: ChatLatency
    validation: ValidationReport


class AgentRun(BaseModel):
    """What one specialist did: from the execution trace, never estimated."""

    task_id: str
    agent: AgentType
    status: str
    depends_on: list[str] = []
    duration_ms: float
    tools: list[ToolUsage] = []
    evidence_count: int


class ChatResponse(BaseModel):
    """Check `overall_status` first; `metadata` tells who wrote the answer."""

    request_id: str
    answer: str
    executive_summary: str | None = Field(description="Null for a simple answer")
    key_findings: list[KeyFinding]
    recommended_actions: list[SuggestedAction]
    evidence_references: list[str]
    data_limitations: list[str]
    suggested_questions: list[str]
    agents_executed: list[AgentType]
    execution_mode: ExecutionMode | None = Field(description="Null when nothing was planned")
    overall_status: OverallStatus
    reference_date: date
    mock_mode: bool = Field(description="True when the business data is synthetic")
    token_usage: ChatTokenUsage
    execution_duration_ms: float
    metadata: ChatMetadata
    evidence: list[Evidence] = Field(
        default=[], description="The records behind evidence_references, each once"
    )
    agent_runs: list[AgentRun] = Field(default=[], description="In plan order")
    routing_corrections: list[str] = Field(
        default=[], description="Changes code made to the model's plan"
    )
