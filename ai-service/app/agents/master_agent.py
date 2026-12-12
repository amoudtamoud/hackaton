import logging
from typing import Literal
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, ValidationError

from app.agents.registry import AGENT_REGISTRY
from app.core.agent_permissions import (
    ROLE_AGENTS,
    ROLE_SCOPES,
    is_plan_authorized,
)
from app.core.domain_guard import asks_for_obligations, unmentioned_domain
from app.core.llm_errors import LLMInvalidResponseError
from app.core.question_words import BUILDS_ON
from app.core.record_reference import find_records
from app.core.target_guard import (
    has_capitalized_name,
    has_unreported_name,
    is_group_phrase,
    is_ordinary_phrase,
    is_quoted,
    mentions_one_person,
    mentions_own_data,
    stated_scope,
    states_group,
)
from app.core.text import normalize_text
from app.prompts.master_prompt import build_master_prompt
from app.schemas.agent import (
    MAX_TASKS,
    AgentTask,
    AgentType,
    AnalyticsFocus,
    ClarificationReason,
    ComplianceFocus,
    DataQualityFocus,
    DataScope,
    DependencySource,
    ExecutionPlan,
    LearningConstraints,
    LearningFocus,
    PlanStatus,
    RecordReference,
    RoutingCorrection,
    TaskFilters,
    UserContext,
    agents_of,
    execution_mode_for,
)
from app.services.llm_service import LLMService

logger = logging.getLogger(__name__)

WHICH_EMPLOYEE = "Which employee do you mean? Please give one full name or identifier."
WHOSE_DATA = (
    "Whose data do you mean: one person (please give the full name or identifier), "
    "or your whole authorized group?"
)
WHICH_UNIT = "Which business unit do you mean? Please give its exact name."
WHICH_RECORD = "Which movement or directory record do you mean? Please give one identifier."
R = ClarificationReason
S = DependencySource
C = RoutingCorrection
_QUESTIONS = {
    R.SCOPE_UNCERTAIN: WHOSE_DATA,
    R.TARGET_MISSING: WHICH_EMPLOYEE,
    R.TARGET_NOT_IN_QUESTION: WHICH_EMPLOYEE,
    R.PERSON_WITHOUT_TARGET: WHICH_EMPLOYEE,
    R.SEVERAL_PEOPLE: WHICH_EMPLOYEE,
    R.SEVERAL_RECORDS: WHICH_RECORD,
    R.UNREPORTED_NAME: WHOSE_DATA,
    R.GROUP_NOT_STATED: WHOSE_DATA,
    R.BUSINESS_UNIT_NOT_IN_QUESTION: WHICH_UNIT,
}


class LearningDraft(BaseModel):
    """Wishes stated in the question; leave out everything it does not state."""

    learning_goal: str | None = Field(
        default=None, description="Subject to learn, in the words of the question"
    )
    keywords: list[str] = Field(
        default=[], description="The goal in English, its synonyms and abbreviations only"
    )
    max_duration_hours: float | None = None
    max_cost_eur: float | None = None
    limits_per_course: bool = Field(
        default=False, description="True only for limits on each course, not on their total"
    )
    free_only: bool = False
    preferred_provider: str | None = None
    exclude_completed: bool = True
    max_results: int | None = None


class TaskDraft(BaseModel):
    task_id: str = Field(description="Short unique identifier, such as t1")
    agent: str = Field(description="Exact name of an available specialist")
    objective: str = Field(description="What the specialist must find out, in one sentence")
    depends_on: list[str] = Field(default=[], description="task_id values this task needs first")
    focus: list[ComplianceFocus] = Field(
        default=[],
        description="COMPLIANCE_AGENT only: the fewest topics that answer the question. "
        "OUTSTANDING_OBLIGATIONS: mandatory assignments still to complete, including what to do "
        "next. "
        "COMPLIANCE_STATUS: overall status and rate.",
    )
    analytics_focus: list[AnalyticsFocus] = Field(
        default=[],
        description="ANALYTICS_AGENT only: the fewest topics that answer the question. "
        "IMPLEMENTATION_RATE: approved requests turned into activity, or without any. "
        "KPI_OVERVIEW: only for a general overview.",
    )
    learning_focus: list[LearningFocus] = Field(
        default=[],
        description="LEARNING_AGENT only: the fewest topics that answer the question. "
        "RECOMMENDATIONS: what to learn, or a plan. COURSE_SEARCH: look up courses, their cost "
        "or approval. LEARNING_PATH: progress, mandatory modules and what to complete "
        "next in the path.",
    )
    learning: LearningDraft = Field(
        default=LearningDraft(), description="LEARNING_AGENT only"
    )
    data_quality_focus: list[DataQualityFocus] = Field(
        default=[],
        description="DATA_QUALITY_AGENT only: the fewest topics that answer the question. "
        "OVERVIEW: changes together with exceptions, or data quality in general. "
        "RECORD_HISTORY: earlier events of one directory record.",
    )
    record_reference: str | None = Field(
        default=None,
        description="DATA_QUALITY_AGENT only: the identifier of one movement or directory "
        "record, copied exactly. It is not an employee, so the scope is COMPANY",
    )


class NameDraft(BaseModel):
    text: str = Field(description="Copied exactly from the question")
    kind: Literal["PERSON", "BUSINESS_UNIT", "COURSE", "PROVIDER", "OTHER"]


class PlanDraft(BaseModel):
    """Plan for answering the user's question."""

    intent: str = Field(description="What the user wants, in at most ten words")
    status: Literal["READY", "CLARIFICATION_REQUIRED", "FORBIDDEN", "OUT_OF_SCOPE"]
    names: list[NameDraft] = Field(
        default=[], description="Every proper name or identifier in the question, "
        "including names of people in lowercase"
    )
    requested_scope: Literal[
        "PERSONAL", "NAMED_EMPLOYEE", "DIRECT_REPORTS", "COMPANY", "UNCERTAIN"
    ] = Field(
        description="Whose data is requested. COMPANY: the organization, its business units, "
        "a comparison between them, or its directory and imports. DIRECT_REPORTS: the user's "
        "team. NAMED_EMPLOYEE: one other person identified by name or identifier. PERSONAL: "
        "the user's own data, or the course catalogue. UNCERTAIN: one person who is not "
        "identified; never for groups."
    )
    target_employee: str | None = Field(
        default=None,
        description="Required for NAMED_EMPLOYEE: only that person's name or identifier, copied "
        "exactly from the question without translation. Never a group, team or business unit",
    )
    business_unit: str | None = Field(
        default=None,
        description="Only to restrict the data to one business unit: its name, copied exactly",
    )
    population: Literal["INTERNAL", "EXTERNAL"] | None = Field(
        default=None, description="Only if the question asks for one of them"
    )
    start_date: str | None = Field(
        default=None, description="Only if the question gives a period: YYYY-MM-DD"
    )
    end_date: str | None = Field(
        default=None, description="Only if the question gives a period: YYYY-MM-DD"
    )
    tasks: list[TaskDraft] = []
    clarification_question: str | None = Field(
        default=None, description="Only for CLARIFICATION_REQUIRED"
    )


def rejected_plan(status: PlanStatus, intent: str) -> ExecutionPlan:
    return ExecutionPlan(request_id=str(uuid4()), intent=intent, status=status)


class MasterAgent:
    """Turns a question into a validated plan. It never executes tools or specialists."""

    def __init__(self, llm_service: LLMService) -> None:
        self._llm_service = llm_service

    async def plan(self, question: str, user_context: UserContext) -> ExecutionPlan:
        """Make at most one LLM call. Must run inside an execution_budget() scope."""
        role = user_context.role
        # Only permitted specialists are disclosed to the model.
        specialists = [a for name, a in AGENT_REGISTRY.items() if name in ROLE_AGENTS[role]]
        if not specialists:
            return rejected_plan(PlanStatus.FORBIDDEN, "No assistant access for this role")

        prompt = build_master_prompt(user_context, ROLE_SCOPES[role], specialists)
        response = await self._llm_service.generate_structured(
            [SystemMessage(prompt), HumanMessage(question)], PlanDraft, retry=False
        )
        draft, corrections, records = _normalize(question, response.data)
        source = S.POLICY_ADDED if C.DEPENDENCY_ADDED in corrections else S.MODEL_GENERATED
        plan = _build_plan(draft, records[0] if records else None, source)
        if plan.status is PlanStatus.READY:
            plan = plan.model_copy(update={"routing_corrections": corrections})

        # The model's own verdict is not trusted for authorization.
        if plan.status is PlanStatus.READY and not is_plan_authorized(role, plan):
            plan = rejected_plan(PlanStatus.FORBIDDEN, plan.intent)
        # A question about one person must never become a question about a team.
        if plan.status is PlanStatus.READY and (
            doubt := _find_doubt(question, draft, plan, records)
        ):
            plan = _clarification(draft.intent, doubt)

        reason = plan.clarification_reason
        logger.info(
            "Plan created",
            extra={
                "request_id": plan.request_id,
                "status": plan.status,
                "execution_mode": plan.execution_mode,
                "agents": plan.selected_agents,
                "routing_corrections": corrections,
                "dependencies": [
                    (t.task_id, t.depends_on, t.dependency_source)
                    for t in plan.tasks
                    if t.depends_on
                ],
                # What the model proposed, to explain a refusal or a clarification.
                "clarification_stage": reason and _stage_of(reason),
                "clarification_reason": reason,
                "requested_scope": response.data.requested_scope,
                "proposed_agents": [
                    t.agent for t in response.data.tasks if t.agent in AGENT_REGISTRY
                ],
            },
        )
        return plan


def _build_task(
    task: TaskDraft,
    scope: DataScope,
    target: str | None,
    filters: TaskFilters,
    record: RecordReference | None,
    source: DependencySource,
) -> AgentTask:
    fields = task.model_dump(include={"task_id", "agent", "objective", "depends_on"})
    topics = {
        AgentType.COMPLIANCE: task.focus,
        AgentType.ANALYTICS: task.analytics_focus,
        AgentType.LEARNING: task.learning_focus,
        AgentType.DATA_QUALITY: task.data_quality_focus,
    }
    learning = _build_constraints(task.learning) if task.agent == AgentType.LEARNING else None
    return AgentTask(
        **fields,
        dependency_source=source if task.depends_on else None,
        scope=scope,
        focus=list(dict.fromkeys(topics.get(task.agent, []))),
        filters=filters,
        learning=learning,
        record=record if task.agent == AgentType.DATA_QUALITY else None,
        target_employee=target,
    )


def _build_constraints(draft: LearningDraft) -> LearningConstraints:
    """Models write "" or 0 for what the question does not state."""
    results = draft.max_results if draft.max_results and draft.max_results > 0 else 5
    return LearningConstraints(
        learning_goal=(draft.learning_goal or "").strip() or None,
        keywords=[k.strip() for k in draft.keywords if k.strip()][:10],
        max_duration_hours=draft.max_duration_hours or None,
        max_cost_eur=draft.max_cost_eur,
        limits_per_course=draft.limits_per_course,
        free_only=draft.free_only,
        preferred_provider=(draft.preferred_provider or "").strip() or None,
        exclude_completed=draft.exclude_completed,
        max_results=min(results, 10),
    )


def _clarification(intent: str, reason: ClarificationReason) -> ExecutionPlan:
    return ExecutionPlan(
        request_id=str(uuid4()),
        intent=intent,
        status=PlanStatus.CLARIFICATION_REQUIRED,
        requires_clarification=True,
        clarification_question=_QUESTIONS[reason],
        clarification_reason=reason,
    )


def _stage_of(reason: ClarificationReason) -> str:
    return "PLANNING_MODEL" if reason is R.MODEL_REQUESTED else "TARGET_VALIDATION"


def _correct_domain(question: str, draft: PlanDraft) -> PlanDraft:
    """Keep one specialist when the question mentions only its domain."""
    extra = unmentioned_domain(question, [task.agent for task in draft.tasks])
    if extra is None or any(task.depends_on for task in draft.tasks):
        return draft
    logger.info("Unrelated specialist removed from the plan", extra={"agent": extra})
    return draft.model_copy(update={"tasks": [t for t in draft.tasks if t.agent != extra]})


def _normalize(
    question: str, draft: PlanDraft
) -> tuple[PlanDraft, list[RoutingCorrection], list[RecordReference]]:
    """Correct the model's routing before anything runs, and say what was changed.

    Specialists are only removed or linked here, never added, so the role check that follows
    applies to fewer tasks at most.
    """
    corrections: list[RoutingCorrection] = []
    steps = [
        (_correct_domain, C.UNMENTIONED_DOMAIN_REMOVED),
        (_correct_rates, C.REDUNDANT_RATES_REMOVED),
        (_remove_duplicates, C.DUPLICATE_TASK_REMOVED),
        (_link_tasks, C.DEPENDENCY_ADDED),
        (_correct_group, C.GROUP_SCOPE_CORRECTED),
    ]
    for step, code in steps:
        corrected = step(question, draft)
        if corrected.model_dump() != draft.model_dump():
            corrections.append(code)
        draft = corrected
    records = _find_references(question, draft)
    corrected = _correct_directory_scope(question, draft, records)
    if corrected.requested_scope != draft.requested_scope:
        corrections.append(C.DIRECTORY_SCOPE_CORRECTED)
    return corrected, corrections, records


def _remove_duplicates(question: str, draft: PlanDraft) -> PlanDraft:
    """Keep one of several tasks that would run the same specialist on the same topics.

    An invalid plan, such as one with repeated identifiers, is left to be refused.
    """
    ids = {task.task_id for task in draft.tasks}
    if len(ids) != len(draft.tasks) or len(ids) > MAX_TASKS:
        return draft
    needed = {dependency for task in draft.tasks for dependency in task.depends_on}
    seen: set[str] = set()
    tasks = []
    for task in draft.tasks:
        key = task.model_dump_json(exclude={"task_id", "objective"})
        if key in seen and task.task_id not in needed:
            continue
        seen.add(key)
        tasks.append(task)
    if len(tasks) == len(draft.tasks):
        return draft
    return draft.model_copy(update={"tasks": tasks})


# Analytics topics that already give the compliance rates.
_RATE_TOPICS = {
    AnalyticsFocus.KPI_OVERVIEW,
    AnalyticsFocus.COMPLIANCE_METRICS,
    AnalyticsFocus.COMPLIANCE_BY_BUSINESS_UNIT,
}


def _correct_rates(question: str, draft: PlanDraft) -> PlanDraft:
    """Leave out a compliance task that would only repeat the rates analytics gives.

    Only when the question asks for no obligation, and no task depends on another.
    """
    agents = {task.agent for task in draft.tasks}
    analytics = [t for t in draft.tasks if t.agent == AgentType.ANALYTICS]
    if (
        AgentType.COMPLIANCE not in agents
        or not analytics
        or any(task.depends_on for task in draft.tasks)
        or not any(not t.analytics_focus or _RATE_TOPICS & {*t.analytics_focus} for t in analytics)
        or asks_for_obligations(question)
    ):
        return draft
    logger.info("Unrelated specialist removed from the plan", extra={"agent": AgentType.COMPLIANCE})
    tasks = [t for t in draft.tasks if t.agent != AgentType.COMPLIANCE]
    return draft.model_copy(update={"tasks": tasks})


def _link_tasks(question: str, draft: PlanDraft) -> PlanDraft:
    """Let a task wait for the facts it can use when the question builds on them.

    Without the dependency, it would run at the same time and ignore the other results.
    """
    known = all(task.agent in AGENT_REGISTRY for task in draft.tasks)
    if not known or any(task.depends_on for task in draft.tasks):
        return draft
    if not BUILDS_ON.search(normalize_text(question)):
        return draft
    tasks = []
    for task in draft.tasks:
        usable = set(AGENT_REGISTRY[task.agent].consumes)
        sources = [
            other.task_id
            for other in draft.tasks
            if not usable.isdisjoint(AGENT_REGISTRY[other.agent].provides)
        ]
        tasks.append(task.model_copy(update={"depends_on": sources}))
    return draft.model_copy(update={"tasks": tasks})


def _correct_group(question: str, draft: PlanDraft) -> PlanDraft:
    """Use the group the question states when the model took it for a person, or was unsure.

    Authorization and the checks for overlooked names still apply to the corrected draft.
    """
    target = (draft.target_employee or "").strip()
    if any(name.kind == "PERSON" for name in draft.names):
        return draft
    if target:
        mistaken = draft.requested_scope == "NAMED_EMPLOYEE" and is_group_phrase(target)
    else:
        mistaken = draft.requested_scope == "UNCERTAIN"
    scope = stated_scope(question) if mistaken else None
    if scope is None:
        return draft
    return draft.model_copy(update={"requested_scope": scope.value, "target_employee": None})


def _find_references(question: str, draft: PlanDraft) -> list[RecordReference]:
    """Movements or directory records in the question, for a data quality task."""
    tasks = [task for task in draft.tasks if task.agent == AgentType.DATA_QUALITY]
    return find_records(question, [t.record_reference or "" for t in tasks]) if tasks else []


def _correct_directory_scope(
    question: str, draft: PlanDraft, records: list[RecordReference]
) -> PlanDraft:
    """Directory diagnostics are organization-wide unless the question is about one person.

    A movement is not a person, and "the employee" of a movement is identified by it. The role,
    and every check for overlooked names, still apply to the corrected draft.
    """
    if {task.agent for task in draft.tasks} != {AgentType.DATA_QUALITY}:
        return draft
    references = {
        normalize_text(value)
        for record in records
        for value in (record.movement_id, record.external_id)
        if value
    }
    names = [name for name in draft.names if normalize_text(name.text) not in references]
    target = (draft.target_employee or "").strip()
    if normalize_text(target) in references or (target and is_ordinary_phrase(target)):
        target = ""
    scope = draft.requested_scope
    if not target and not any(name.kind == "PERSON" for name in names):
        mistaken = scope == "PERSONAL" and not mentions_own_data(question)
        unclear = scope in ("UNCERTAIN", "NAMED_EMPLOYEE")
        if records or mistaken or (unclear and not mentions_one_person(question)):
            scope = "COMPANY"
    return draft.model_copy(
        update={"names": names, "target_employee": target or None, "requested_scope": scope}
    )


def _find_doubt(
    question: str, draft: PlanDraft, plan: ExecutionPlan, records: list[RecordReference]
) -> ClarificationReason | None:
    """Check the model's reading of the question against its actual words."""
    if len(records) > 1:
        return R.SEVERAL_RECORDS
    target = (draft.target_employee or "").strip()
    people = {normalize_text(n.text) for n in draft.names if n.kind == "PERSON"}
    if target:
        if any(person not in normalize_text(target) for person in people):
            return R.SEVERAL_PEOPLE
        if not is_quoted(question, target):
            return R.TARGET_NOT_IN_QUESTION
    elif people:
        return R.PERSON_WITHOUT_TARGET
    if draft.business_unit and not is_quoted(question, draft.business_unit):
        return R.BUSINESS_UNIT_NOT_IN_QUESTION
    if draft.requested_scope == "PERSONAL":
        return None

    # A name the model calls OTHER, or does not report at all, could be a person.
    explained = [n.text for n in draft.names if n.kind != "OTHER"] + [draft.business_unit or ""]
    for task in draft.tasks:
        wishes = task.learning
        explained += [wishes.learning_goal or "", *wishes.keywords]
        explained.append(wishes.preferred_provider or "")
    for record in records:
        explained.append(record.movement_id or record.external_id or "")
    if target:
        # Only one person's data can be returned, so ordinary unknown words are harmless.
        names_left = has_capitalized_name(question, [*explained, target])
        return R.UNREPORTED_NAME if names_left else None
    if plan.selected_agents == [AgentType.LEARNING]:
        # It never answers about a group: it asks for the employee or searches the catalogue.
        return None
    if has_unreported_name(question, explained, subject_stated=bool(records)):
        return R.UNREPORTED_NAME
    # Compliance results list individual records, so the group must be explicit.
    if AgentType.COMPLIANCE in plan.selected_agents and not states_group(question):
        return R.GROUP_NOT_STATED
    return None


def _build_plan(
    draft: PlanDraft,
    record: RecordReference | None = None,
    source: DependencySource = S.MODEL_GENERATED,
) -> ExecutionPlan:
    """Derive what code can derive, and let ExecutionPlan validate the rest."""
    status = PlanStatus(draft.status)
    try:
        if status is PlanStatus.READY:
            target = (draft.target_employee or "").strip() or None
            named = draft.requested_scope == "NAMED_EMPLOYEE"
            if named and target is None:
                # Without a target the specialist would cover the whole team.
                return _clarification(draft.intent, R.TARGET_MISSING)
            if draft.requested_scope == "UNCERTAIN":
                return _clarification(draft.intent, R.SCOPE_UNCERTAIN)
            # Reading another person's data needs at least the direct-report scope.
            scope = DataScope.DIRECT_REPORTS if named else DataScope(draft.requested_scope)
            filters = TaskFilters(
                business_unit=(draft.business_unit or "").strip() or None,
                population=draft.population,
                start_date=draft.start_date or None,
                end_date=draft.end_date or None,
            )
            tasks = [
                _build_task(task, scope, target, filters, record, source)
                for task in draft.tasks
            ]
            return ExecutionPlan(
                request_id=str(uuid4()),
                intent=draft.intent,
                status=status,
                execution_mode=execution_mode_for(tasks),
                selected_agents=agents_of(tasks),
                tasks=tasks,
            )
        needs_answer = status is PlanStatus.CLARIFICATION_REQUIRED
        return ExecutionPlan(
            request_id=str(uuid4()),
            intent=draft.intent,
            status=status,
            requires_clarification=needs_answer,
            clarification_question=draft.clarification_question if needs_answer else None,
            clarification_reason=R.MODEL_REQUESTED if needs_answer else None,
        )
    except ValidationError as exc:
        # Locations and messages only: the rejected values are model output.
        problems = [f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in exc.errors()]
        logger.warning("Invalid plan from the LLM", extra={"problems": problems})
        raise LLMInvalidResponseError("The LLM produced an invalid plan") from None
