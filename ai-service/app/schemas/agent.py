from datetime import date
from enum import StrEnum
from graphlib import CycleError, TopologicalSorter
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

MAX_TASKS = 5


class AgentType(StrEnum):
    COMPLIANCE = "COMPLIANCE_AGENT"
    ANALYTICS = "ANALYTICS_AGENT"
    LEARNING = "LEARNING_AGENT"
    DATA_QUALITY = "DATA_QUALITY_AGENT"
    SIMULATION = "SIMULATION_AGENT"


class FactType(StrEnum):
    """Kinds of findings in a common form, whichever specialist they come from."""

    OBLIGATION = "OBLIGATION"
    COMPLIANCE_SUMMARY = "COMPLIANCE_SUMMARY"
    METRIC = "METRIC"
    COURSE_RECOMMENDATION = "COURSE_RECOMMENDATION"
    MANDATORY_ITEM = "MANDATORY_ITEM"
    LEARNING_PATH = "LEARNING_PATH"
    CERTIFICATION = "CERTIFICATION"
    PLATFORM_ACCESS = "PLATFORM_ACCESS"
    LEARNING_RECORD = "LEARNING_RECORD"
    SYNCHRONIZATION = "SYNCHRONIZATION"
    DATA_QUALITY_ISSUE = "DATA_QUALITY_ISSUE"
    EMPLOYEE_MOVEMENT = "EMPLOYEE_MOVEMENT"


class ExecutionMode(StrEnum):
    SINGLE = "SINGLE"
    PARALLEL = "PARALLEL"
    # At least one task depends on another. Tasks that do not depend on each other still
    # run concurrently, so this also covers mixed dependency graphs.
    SEQUENTIAL = "SEQUENTIAL"


class DependencySource(StrEnum):
    """Who decided that a task waits for another one."""

    MODEL_GENERATED = "MODEL_GENERATED"
    # Added by code, because the question builds one answer on another.
    POLICY_ADDED = "POLICY_ADDED"


class RoutingCorrection(StrEnum):
    """What code changed in the model's plan. It never contains words of the question."""

    # A specialist whose domain the question does not mention.
    UNMENTIONED_DOMAIN_REMOVED = "UNMENTIONED_DOMAIN_REMOVED"
    # A compliance task that would only repeat the rates of an analytics task.
    REDUNDANT_RATES_REMOVED = "REDUNDANT_RATES_REMOVED"
    DUPLICATE_TASK_REMOVED = "DUPLICATE_TASK_REMOVED"
    DEPENDENCY_ADDED = "DEPENDENCY_ADDED"
    GROUP_SCOPE_CORRECTED = "GROUP_SCOPE_CORRECTED"
    DIRECTORY_SCOPE_CORRECTED = "DIRECTORY_SCOPE_CORRECTED"


class PlanStatus(StrEnum):
    READY = "READY"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    FORBIDDEN = "FORBIDDEN"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    # Reserved for the execution step: a selected specialist cannot run yet.
    UNAVAILABLE = "UNAVAILABLE"


class UserRole(StrEnum):
    EMPLOYEE = "EMPLOYEE"
    MANAGER = "MANAGER"
    TRAINING = "TRAINING"
    FINANCE = "FINANCE"


class DataScope(StrEnum):
    PERSONAL = "PERSONAL"
    DIRECT_REPORTS = "DIRECT_REPORTS"
    COMPANY = "COMPANY"


class ComplianceFocus(StrEnum):
    """What a compliance task is about; it determines which tools run."""

    COMPLIANCE_STATUS = "COMPLIANCE_STATUS"
    OUTSTANDING_OBLIGATIONS = "OUTSTANDING_OBLIGATIONS"
    OVERDUE_TRAINING = "OVERDUE_TRAINING"
    UPCOMING_DEADLINES = "UPCOMING_DEADLINES"
    AT_RISK_EMPLOYEES = "AT_RISK_EMPLOYEES"
    EXPIRING_CERTIFICATIONS = "EXPIRING_CERTIFICATIONS"


class AnalyticsFocus(StrEnum):
    """What an analytics task is about; it determines which tools run."""

    KPI_OVERVIEW = "KPI_OVERVIEW"
    TRAINING_REQUESTS = "TRAINING_REQUESTS"
    IMPLEMENTATION_RATE = "IMPLEMENTATION_RATE"
    TRAINING_STATUS = "TRAINING_STATUS"
    TRAINING_HOURS = "TRAINING_HOURS"
    TRAINING_PARTICIPATION = "TRAINING_PARTICIPATION"
    COMPLIANCE_METRICS = "COMPLIANCE_METRICS"
    COMPLIANCE_BY_BUSINESS_UNIT = "COMPLIANCE_BY_BUSINESS_UNIT"
    DATA_COVERAGE = "DATA_COVERAGE"


class LearningFocus(StrEnum):
    """What a learning task is about; it determines which tools run."""

    RECOMMENDATIONS = "RECOMMENDATIONS"
    COURSE_SEARCH = "COURSE_SEARCH"
    LEARNING_HISTORY = "LEARNING_HISTORY"
    LEARNING_PATH = "LEARNING_PATH"
    CERTIFICATIONS = "CERTIFICATIONS"
    PLATFORM_ACCESS = "PLATFORM_ACCESS"



class DataQualityFocus(StrEnum):
    """What a data quality task is about; it determines which tools run."""

    OVERVIEW = "OVERVIEW"
    DIRECTORY_CHANGES = "DIRECTORY_CHANGES"
    MOVEMENTS = "MOVEMENTS"
    RECORD_HISTORY = "RECORD_HISTORY"
    IMPORT_DIAGNOSTICS = "IMPORT_DIAGNOSTICS"
    UNRESOLVED_IDENTITIES = "UNRESOLVED_IDENTITIES"
    MISSING_HOURS = "MISSING_HOURS"
    MANAGER_REFERENCES = "MANAGER_REFERENCES"


_FOCUS_TYPES = {
    AgentType.COMPLIANCE: ComplianceFocus,
    AgentType.ANALYTICS: AnalyticsFocus,
    AgentType.LEARNING: LearningFocus,
    AgentType.DATA_QUALITY: DataQualityFocus,
}


class Population(StrEnum):
    INTERNAL = "INTERNAL"
    EXTERNAL = "EXTERNAL"


class TaskFilters(BaseModel):
    """Filters found in the question. They can narrow the authorized data, never widen it."""

    business_unit: str | None = Field(default=None, min_length=1, max_length=200)
    population: Population | None = None
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def _check_interval(self) -> Self:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("the interval starts after it ends")
        return self


class LearningConstraints(BaseModel):
    """Wishes found in the question. Limits are never relaxed."""

    learning_goal: str | None = Field(default=None, min_length=1, max_length=200)
    keywords: list[str] = Field(default=[], max_length=10)
    max_duration_hours: float | None = Field(default=None, gt=0)
    max_cost_eur: float | None = Field(default=None, ge=0)
    limits_per_course: bool = Field(
        default=False, description="Limits apply to each course instead of to their total"
    )
    free_only: bool = False
    preferred_provider: str | None = Field(default=None, min_length=1, max_length=100)
    exclude_completed: bool = True
    max_results: int = Field(default=5, ge=1, le=10)



class RecordReference(BaseModel):
    """One record named in the question. It only narrows data the role may already see."""

    movement_id: str | None = Field(default=None, min_length=1, max_length=50)
    external_id: str | None = Field(default=None, min_length=1, max_length=50)

    @model_validator(mode="after")
    def _check_single(self) -> Self:
        if bool(self.movement_id) == bool(self.external_id):
            raise ValueError("give either a movement or a directory record")
        return self


class UserContext(BaseModel):
    """Trusted identity and filters, set by the application and never by the question."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: str = Field(min_length=1)
    role: UserRole
    reference_date: date
    business_filters: dict[str, str] = {}
    # Real mode only: the user's session token, forwarded to the backend for every call.
    backend_token: SecretStr | None = Field(default=None, exclude=True, repr=False)


class AgentInfo(BaseModel):
    name: AgentType
    description: str
    executable: bool = Field(description="False while the specialist can only be planned")
    provides: list[FactType] = Field(default=[], description="Facts other specialists can use")
    consumes: list[FactType] = Field(
        default=[], description="Facts it uses from the tasks it depends on"
    )


class AgentTask(BaseModel):
    task_id: str = Field(min_length=1)
    agent: AgentType
    objective: str = Field(min_length=1)
    depends_on: list[str] = []
    dependency_source: DependencySource | None = Field(
        default=None, description="Null when the task depends on no other task"
    )
    scope: DataScope | None = Field(
        default=None, description="Data requested. Null means everything the role may see"
    )
    focus: list[
        ComplianceFocus | AnalyticsFocus | LearningFocus | DataQualityFocus
    ] = Field(
        default=[], description="Topics of the task, specific to each agent"
    )
    filters: TaskFilters = TaskFilters()
    learning: LearningConstraints | None = Field(
        default=None, description="Only for LEARNING_AGENT tasks"
    )
    record: RecordReference | None = Field(
        default=None, description="Only for DATA_QUALITY_AGENT tasks"
    )
    target_employee: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="Name or identifier as written in the question. It is only a search text: "
        "the specialist must resolve it within the authorized scope",
    )

    @model_validator(mode="after")
    def _check_focus(self) -> Self:
        expected = _FOCUS_TYPES.get(self.agent)
        if any(expected is None or not isinstance(topic, expected) for topic in self.focus):
            raise ValueError("the focus does not match the agent")
        if self.learning and self.agent is not AgentType.LEARNING:
            raise ValueError("learning constraints need a learning task")
        if self.record and self.agent is not AgentType.DATA_QUALITY:
            raise ValueError("a record reference needs a data quality task")
        return self


class ClarificationReason(StrEnum):
    """Which check asked for clarification. It never contains words of the question."""

    MODEL_REQUESTED = "MODEL_REQUESTED"
    # Found by code while checking the model's plan.
    SCOPE_UNCERTAIN = "SCOPE_UNCERTAIN"
    TARGET_MISSING = "TARGET_MISSING"
    TARGET_NOT_IN_QUESTION = "TARGET_NOT_IN_QUESTION"
    PERSON_WITHOUT_TARGET = "PERSON_WITHOUT_TARGET"
    SEVERAL_PEOPLE = "SEVERAL_PEOPLE"
    SEVERAL_RECORDS = "SEVERAL_RECORDS"
    UNREPORTED_NAME = "UNREPORTED_NAME"
    GROUP_NOT_STATED = "GROUP_NOT_STATED"
    BUSINESS_UNIT_NOT_IN_QUESTION = "BUSINESS_UNIT_NOT_IN_QUESTION"


class ExecutionPlan(BaseModel):
    request_id: str
    intent: str
    status: PlanStatus
    execution_mode: ExecutionMode | None = None
    selected_agents: list[AgentType] = []
    tasks: list[AgentTask] = Field(default=[], max_length=MAX_TASKS)
    requires_clarification: bool = False
    clarification_question: str | None = None
    clarification_reason: ClarificationReason | None = None
    routing_corrections: list[RoutingCorrection] = Field(
        default=[], description="Changes code made to the model's plan, in order"
    )

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        needs_answer = self.status is PlanStatus.CLARIFICATION_REQUIRED
        has_question = bool(self.clarification_question and self.clarification_question.strip())
        fields = (self.requires_clarification, has_question)
        if fields != (needs_answer, needs_answer) or (
            self.clarification_reason and not needs_answer
        ):
            raise ValueError("clarification fields do not match the status")

        if self.status is not PlanStatus.READY:
            if self.tasks or self.selected_agents or self.execution_mode:
                raise ValueError("only a READY plan can contain tasks")
            return self

        if not self.tasks:
            raise ValueError("a READY plan needs at least one task")
        _check_dependencies(self.tasks)
        if self.execution_mode is not execution_mode_for(self.tasks):
            raise ValueError("execution mode does not match the task dependencies")
        if self.selected_agents != agents_of(self.tasks):
            raise ValueError("selected agents do not match the tasks")
        return self


def _check_dependencies(tasks: list[AgentTask]) -> None:
    graph = {task.task_id: task.depends_on for task in tasks}
    if len(graph) != len(tasks):
        raise ValueError("task identifiers must be unique")
    if any(dependency not in graph for task in tasks for dependency in task.depends_on):
        raise ValueError("a task depends on an unknown task")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError:
        raise ValueError("task dependencies contain a cycle") from None


def execution_mode_for(tasks: list[AgentTask]) -> ExecutionMode:
    if len(tasks) == 1:
        return ExecutionMode.SINGLE
    if any(task.depends_on for task in tasks):
        return ExecutionMode.SEQUENTIAL
    return ExecutionMode.PARALLEL


def agents_of(tasks: list[AgentTask]) -> list[AgentType]:
    """Distinct agents, in task order."""
    return list(dict.fromkeys(task.agent for task in tasks))
