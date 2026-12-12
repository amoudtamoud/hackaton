"""Final answer of a request: what the model may see, its single call, and the answer by code.

The model receives a briefing of validated facts, never source records or specialist responses.
Its draft is untrusted until app.services.response_validator has checked it.
"""

import logging
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.agent_permissions import ROLE_SCOPES
from app.core.execution_budget import current_budget
from app.core.language import LANGUAGE_NAMES, Language, detect_language
from app.core.llm_errors import (
    LLMBudgetExceededError,
    LLMError,
    LLMInvalidResponseError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.graph.state import ExecutionContext
from app.prompts.synthesis_prompt import build_synthesis_input, build_synthesis_prompt
from app.schemas.agent import AgentType, DataScope, FactType, PlanStatus, UserRole
from app.schemas.chat import (
    ActionType,
    ChatAnswer,
    FallbackReason,
    GenerationMode,
    KeyFinding,
    SuggestedAction,
    SynthesisDraft,
    ValidationOutcome,
    ValidationReport,
)
from app.schemas.consolidation import ConflictHandling, ConsolidatedFinding, DetectedConflict
from app.schemas.execution import AgentResultStatus, OverallStatus
from app.services.evidence_aggregator import ANSWERED
from app.services.llm_service import LLMService
from app.services.response_templates import (
    PLANNED_REASONS,
    action_title,
    agent_label,
    clarification,
    fact_text,
    follow_ups,
    message,
    readable,
    translate,
    with_subject,
)

logger = logging.getLogger(__name__)

MAX_FACTS = 30
MAX_NOTES = 10
MAX_SUBJECT = 120
MAX_KEY_FINDINGS = 8
MAX_ACTIONS = 5

T = FactType
A = ActionType

# The first type is the one code uses. Nothing here is executed: the types only tell the
# application what to open.
_ACTIONS: dict[FactType, tuple[ActionType, ...]] = {
    T.OBLIGATION: (A.PREPARE_REMINDER, A.VIEW_COURSE, A.VIEW_EMPLOYEE),
    T.MANDATORY_ITEM: (A.VIEW_COURSE, A.PREPARE_REMINDER, A.VIEW_EMPLOYEE),
    T.COMPLIANCE_SUMMARY: (A.VIEW_KPI_DETAILS,),
    T.METRIC: (A.VIEW_KPI_DETAILS,),
    T.COURSE_RECOMMENDATION: (A.VIEW_COURSE,),
    T.LEARNING_PATH: (A.VIEW_LEARNING_PATH, A.VIEW_EMPLOYEE),
    T.CERTIFICATION: (A.VIEW_EMPLOYEE, A.PREPARE_REMINDER),
    T.PLATFORM_ACCESS: (A.VIEW_EMPLOYEE,),
    T.LEARNING_RECORD: (A.VIEW_EMPLOYEE,),
    T.SYNCHRONIZATION: (A.REVIEW_DIRECTORY_EXCEPTION,),
    T.DATA_QUALITY_ISSUE: (A.REVIEW_DIRECTORY_EXCEPTION,),
    T.EMPLOYEE_MOVEMENT: (A.REVIEW_DIRECTORY_EXCEPTION, A.VIEW_EMPLOYEE),
}
_REQUEST_METRICS = ("REQUESTS", "IMPLEMENT", "APPROVED")
# Gaps of learning providers, not of the directory.
_PROVIDER_ISSUES = {"MISSING_TRAINING_HOURS", "DATA_COVERAGE_LIMITATION"}
_ROLE_ACTIONS: dict[UserRole, frozenset[ActionType]] = {
    UserRole.EMPLOYEE: frozenset({A.VIEW_COURSE, A.VIEW_LEARNING_PATH}),
    UserRole.MANAGER: frozenset(A) - {A.REVIEW_DIRECTORY_EXCEPTION},
    UserRole.TRAINING: frozenset(A),
    UserRole.FINANCE: frozenset(),
}
NEEDS_CONFIRMATION = frozenset(
    {A.PREPARE_REMINDER, A.REVIEW_TRAINING_REQUEST, A.REVIEW_DIRECTORY_EXCEPTION}
)

_SEVERITIES = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 4, "INFO": 5}


@dataclass(frozen=True)
class Note:
    note_id: str
    source: str  # In English.
    text: str  # For the user.
    is_translated: bool  # False when `text` is still in English.
    # Empty when the note is about the whole answer.
    fact_ids: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Briefing:
    """Everything the final answer may rely on."""

    question: str
    language: Language
    role: UserRole
    scope: DataScope
    execution: ExecutionContext
    facts: list[ConsolidatedFinding] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    conflicts: list[DetectedConflict] = field(default_factory=list)
    # Why no model is needed, or None.
    reason: FallbackReason | None = None

    @property
    def agents(self) -> list[AgentType]:
        return self.execution.plan.selected_agents


# --- Briefing --------------------------------------------------------------------------------


def prepare(execution: ExecutionContext, question: str) -> Briefing:
    """Select what the answer may use. Also decides whether a model is worth calling."""
    role = execution.user_context.role
    scopes = [task.scope for task in execution.plan.tasks]
    personal = bool(scopes) and all(scope is DataScope.PERSONAL for scope in scopes)
    language = detect_language(question)
    facts = _facts(execution, personal=personal or role is UserRole.EMPLOYEE)
    found = execution.consolidated
    conflicts = [c for c in found.detected_conflicts if c.handling is ConflictHandling.KEPT]
    return Briefing(
        question=question,
        language=language,
        role=role,
        scope=DataScope.PERSONAL if personal else ROLE_SCOPES[role],
        execution=execution,
        facts=facts,
        notes=_notes(execution, facts, language),
        conflicts=conflicts,
        reason=_no_model_reason(execution, facts, conflicts),
    )


def _facts(execution: ExecutionContext, *, personal: bool) -> list[ConsolidatedFinding]:
    """Facts of this request, inside the authorized scope, each one once."""
    known = {e.evidence_id: e for e in execution.evidence}
    # The aggregator already separates them; mixed evidence must never reach an answer.
    mixed = len({e.mock_mode for e in known.values()}) > 1
    user = execution.user_context.user_id
    facts = []
    for fact in execution.consolidated.consolidated_findings:
        sources = [known.get(reference) for reference in fact.evidence_references]
        if not sources or None in sources or (mixed and any(s.mock_mode for s in sources)):
            continue
        if personal and fact.employee_id not in (None, user):
            continue
        update: dict[str, object] = {}
        if personal:
            # The reader's own identifier adds nothing to the answer.
            update["employee_id"] = None
        if fact.subject:
            update["subject"] = " ".join(fact.subject.split())[:MAX_SUBJECT]
        facts.append(fact.model_copy(update=update))

    obligations = {
        (tuple(f.evidence_references), f.due_date) for f in facts if f.finding_type is T.OBLIGATION
    }
    facts = [
        fact
        for fact in facts
        if fact.finding_type is not T.MANDATORY_ITEM
        or (tuple(fact.evidence_references), fact.due_date) not in obligations
    ]
    totals = _totals(facts)
    if len(facts) > MAX_FACTS:
        kept = {f.finding_id for f in _representative(facts)[:MAX_FACTS]}
        facts = [fact for fact in facts if fact.finding_id in kept]
    return [*facts, *totals]


def _totals(facts: Sequence[ConsolidatedFinding]) -> list[ConsolidatedFinding]:
    """Counts of the listed findings, so that the model never has to count."""
    issues = [f for f in facts if f.finding_type is T.DATA_QUALITY_ISSUE]
    late = [f for f in facts if f.finding_type is T.OBLIGATION and f.status == "NON_COMPLIANT"]
    urgent = [f for f in issues if f.severity != "INFO"]
    levels = Counter(f.severity for f in urgent)
    parts = ", ".join(
        f"{levels[level]} {level.lower()} severity" for level in _SEVERITIES if levels[level]
    )
    groups = [
        (urgent, f"{{}} data issue(s) need attention: {parts}"),
        (
            [f for f in issues if f.severity == "INFO"],
            "{} recorded directory change(s), for information only",
        ),
        (late, "{} open obligation(s) are overdue or expired" + _people(late)),
    ]
    totals = []
    for members, text in groups:
        if len(members) < 2:
            continue
        references = dict.fromkeys(r for f in members for r in f.evidence_references)
        totals.append(
            ConsolidatedFinding(
                finding_id=f"S{len(totals) + 1}",
                finding_type=members[0].finding_type,
                agent_name=members[0].agent_name,
                task_ids=members[0].task_ids,
                # Its members differ, so the group has no severity of its own.
                severity=None,
                statement=text.format(len(members)),
                value=len(members),
                reference_date=members[0].reference_date,
                evidence_references=list(references),
            )
        )
    return totals


def _people(facts: Sequence[ConsolidatedFinding]) -> str:
    """For how many employees, only when every fact names its employee."""
    people = {fact.employee_id for fact in facts}
    return "" if None in people else f", for {len(people)} employee(s)"


def _notes(
    execution: ExecutionContext, facts: Sequence[ConsolidatedFinding], language: Language
) -> list[Note]:
    """Limitations in the language of the user, where a translation is known."""
    notes: list[Note] = []
    S = AgentResultStatus

    def add(source: str, text: str | None, subject: str = "", fact_ids: frozenset = frozenset()):
        notes.append(
            Note(
                note_id=f"L{len(notes) + 1}",
                source=f"{subject}: {source}" if subject else source,
                text=with_subject(subject, text or readable(source, language), language),
                is_translated=text is not None,
                fact_ids=fact_ids,
            )
        )

    general: list[str] = []
    for result in execution.agent_results:
        agent = agent_label(result.agent_name, language)
        if result.status in ANSWERED:
            general += result.limitations
        elif result.status is S.NO_DATA:
            add("No matching record was found", message("NOT_FOUND", language, agent=agent))
        elif result.status is S.CLARIFICATION_REQUIRED:
            text = with_subject(agent, clarification(None, language), language)
            add("A part of the question needs one employee, who is not identified", text)
        else:
            unavailable = message("UNAVAILABLE", language, agent=agent)
            add("A part of the information is unavailable", unavailable)
    general += [n for n in execution.consolidated.limitations if "_AGENT: " not in n]
    for source in dict.fromkeys(general):
        add(source, translate(source, language))

    specific: dict[str, list[ConsolidatedFinding]] = {}
    for fact in facts:
        for source in fact.limitations:
            if source not in general:
                specific.setdefault(source, []).append(fact)
    for source, related in specific.items():
        subjects = {fact.subject for fact in related}
        # The limitation of one subject must not read as if it were about all of them.
        subject = (subjects.pop() or "") if len(subjects) == 1 else ""
        ids = frozenset(fact.finding_id for fact in related)
        add(source, translate(source, language), subject, ids)
    return notes


def _no_model_reason(
    execution: ExecutionContext,
    facts: Sequence[ConsolidatedFinding],
    conflicts: Sequence[DetectedConflict],
) -> FallbackReason | None:
    status = execution.overall_status
    fixed = {
        OverallStatus.FORBIDDEN: FallbackReason.FORBIDDEN,
        OverallStatus.OUT_OF_SCOPE: FallbackReason.OUT_OF_SCOPE,
        OverallStatus.CLARIFICATION_REQUIRED: FallbackReason.CLARIFICATION_REQUIRED,
        OverallStatus.FAILED: FallbackReason.EXECUTION_FAILED,
        OverallStatus.UNAVAILABLE: FallbackReason.EXECUTION_FAILED,
    }
    if status in fixed:
        return fixed[status]
    if not facts:
        return FallbackReason.NO_DATA
    # One fact answers a simple question by itself.
    if len(facts) == 1 and len(execution.plan.tasks) == 1 and not conflicts:
        return FallbackReason.SIMPLE_ANSWER
    return None


# --- Model -----------------------------------------------------------------------------------


def is_alternative_course(fact: ConsolidatedFinding) -> bool:
    """A recommended course without any record that makes it the mandatory one."""
    return fact.finding_type is T.COURSE_RECOMMENDATION and not any(
        text in fact.statement for text in ("assigned as mandatory", "incomplete mandatory")
    )


def model_input(briefing: Briefing) -> dict[str, object]:
    """The compact content of the only message with business data."""

    def describe(fact: ConsolidatedFinding) -> dict[str, object]:
        entry = {
            "id": fact.finding_id,
            "type": fact.category
            if fact.finding_type in (T.METRIC, T.DATA_QUALITY_ISSUE) and fact.category
            else fact.finding_type,
            "subject": fact.subject,
            "text": readable(fact.statement),
            "employee": fact.employee_id,
            "severity": None if fact.severity == "INFO" else fact.severity,
            "due": str(fact.due_date) if fact.due_date else None,
        }
        if fact.finding_type is T.COURSE_RECOMMENDATION:
            entry["course_id"] = fact.category
            is_extra = is_alternative_course(fact)
            entry["course_kind"] = "ADDITIONAL" if is_extra else "ASSIGNED_MANDATORY"
        return {name: value for name, value in entry.items() if value is not None}

    execution = briefing.execution
    filters = dict(execution.user_context.business_filters)
    for task in execution.plan.tasks:
        filters |= task.filters.model_dump(mode="json", exclude_none=True)
    interval = next((f.reporting_interval for f in briefing.facts if f.reporting_interval), None)
    content = {
        "question": briefing.question,
        "scope": briefing.scope,
        "reference_date": str(execution.reference_date),
        "period": f"{interval.start_date} to {interval.end_date}" if interval else None,
        "filters": filters,
        "facts": [describe(fact) for fact in briefing.facts],
        "suggested_actions": [
            {"text": readable(action.action.split(" (now ")[0]), "facts": [fact.finding_id]}
            for action, fact in _actions_with_facts(briefing)
        ],
        "limitations": {
            note.note_id: readable(note.source) for note in briefing.notes[:MAX_NOTES]
        },
        "conflicts": {
            f"C{number}": {
                "text": conflict.description,
                "values": conflict.values,
                "facts": [f.finding_id for f in conflicting_facts(briefing, conflict)],
            }
            for number, conflict in enumerate(briefing.conflicts, 1)
        },
    }
    return {name: value for name, value in content.items() if value}


def conflicting_facts(
    briefing: Briefing, conflict: DetectedConflict
) -> list[ConsolidatedFinding]:
    cited = set(conflict.evidence_references)
    return [
        fact
        for fact in briefing.facts
        if cited.intersection(fact.evidence_references)
        and {str(fact.value), str(fact.due_date), str(fact.status)}.intersection(conflict.values)
    ]


class SynthesisService:
    """Makes at most one LLM call, without retry. It never runs a specialist or a tool."""

    def __init__(self, llm_service: LLMService, max_output_tokens: int | None = None) -> None:
        self._llm_service = llm_service
        self._max_output_tokens = max_output_tokens

    async def draft(
        self, briefing: Briefing
    ) -> tuple[SynthesisDraft | None, FallbackReason | None]:
        """The unchecked draft, or the reason why code must write the answer."""
        if briefing.reason:
            return None, briefing.reason
        if not current_budget().can_call_llm:
            return None, FallbackReason.BUDGET_EXHAUSTED
        prompt = build_synthesis_prompt(
            briefing.role,
            LANGUAGE_NAMES[briefing.language],
            translate=briefing.language is not Language.ENGLISH
            and any(not note.is_translated for note in briefing.notes),
        )
        content = build_synthesis_input(model_input(briefing))
        try:
            response = await self._llm_service.generate_structured(
                [SystemMessage(prompt), HumanMessage(content)],
                SynthesisDraft,
                retry=False,
                max_output_tokens=self._max_output_tokens,
            )
        except LLMError as exc:
            reason = _reason_of(exc)
            logger.warning(
                "Answer not written by the model",
                extra={
                    "request_id": briefing.execution.request_id,
                    "error_code": exc.code,
                    "fallback_reason": reason,
                },
            )
            return None, reason
        return response.data, None


def _reason_of(error: LLMError) -> FallbackReason:
    reasons = {
        LLMTimeoutError: FallbackReason.MODEL_TIMEOUT,
        LLMRateLimitError: FallbackReason.MODEL_RATE_LIMITED,
        LLMQuotaExhaustedError: FallbackReason.MODEL_QUOTA_EXHAUSTED,
        LLMInvalidResponseError: FallbackReason.INVALID_MODEL_RESPONSE,
        LLMBudgetExceededError: FallbackReason.BUDGET_EXHAUSTED,
    }
    return reasons.get(type(error), FallbackReason.MODEL_UNAVAILABLE)


# --- Suggestions -----------------------------------------------------------------------------


def allowed_actions(fact: ConsolidatedFinding, role: UserRole) -> list[ActionType]:
    """Types that fit the fact and the role, the preferred one first."""
    actions = _ACTIONS[fact.finding_type]
    if fact.category in _PROVIDER_ISSUES:
        actions = (A.VIEW_KPI_DETAILS,)
    elif fact.metric and any(word in fact.metric for word in _REQUEST_METRICS):
        actions = (*actions, A.REVIEW_TRAINING_REQUEST)
    if "certification" in fact.statement.lower():
        actions = tuple(a for a in actions if a is not A.VIEW_COURSE)
    if fact.employee_id is None:
        # Both need exactly one person.
        actions = tuple(a for a in actions if a not in (A.PREPARE_REMINDER, A.VIEW_EMPLOYEE))
    return [*(a for a in actions if a in _ROLE_ACTIONS[role]), A.NONE]


def target_of(action: ActionType, facts: Sequence[ConsolidatedFinding]) -> str | None:
    """What to open, only when it is unambiguous."""
    if action in (A.VIEW_EMPLOYEE, A.PREPARE_REMINDER):
        found = {f.employee_id for f in facts}
    elif action is A.VIEW_COURSE:
        # A course identifier is more precise than the title of an obligation.
        courses = {f.category for f in facts if f.finding_type is T.COURSE_RECOMMENDATION}
        found = courses or {f.subject for f in facts}
    elif action is A.VIEW_KPI_DETAILS:
        found = {f.metric.value for f in facts if f.metric}
    elif action is A.NONE:
        return None
    else:
        found = {f.subject for f in facts}
    found.discard(None)
    return found.pop() if len(found) == 1 else None


def suggest(
    fact: ConsolidatedFinding, briefing: Briefing, priority: int, explanation: str = ""
) -> SuggestedAction:
    action = allowed_actions(fact, briefing.role)[0]
    return SuggestedAction(
        title=action_title(fact, action, briefing.language),
        explanation=explanation or fact_text(fact, briefing.language),
        priority=priority,
        supporting_evidence=fact.evidence_references,
        action_type=action,
        target=target_of(action, [fact]),
        requires_confirmation=action in NEEDS_CONFIRMATION,
    )


def _actions_with_facts(briefing: Briefing):
    """Actions of the specialists, each with the listed fact it is most specifically about."""
    for action in briefing.execution.consolidated.recommended_actions:
        cited = set(action.evidence_references)

        def overlap(fact: ConsolidatedFinding, cited: set[str] = cited) -> float:
            known = set(fact.evidence_references)
            return len(cited & known) / len(cited | known)

        best = max(briefing.facts, key=overlap, default=None)
        if best and overlap(best):
            yield action, best


# --- Answer by code --------------------------------------------------------------------------


def _representative(facts: Sequence[ConsolidatedFinding]) -> list[ConsolidatedFinding]:
    """Most important first, but one fact of each kind before the second of any kind.

    Many records of one kind, such as directory exceptions, must not crowd out the only fact
    of another kind, such as the synchronization totals or missing hours.
    """
    seen: Counter[tuple[object, object]] = Counter()
    ranked = []
    for fact in sorted(facts, key=_rank):
        kind = (fact.finding_type, fact.category)
        ranked.append((min(seen[kind], 1), _rank(fact), len(ranked), fact))
        seen[kind] += 1
    return [fact for *_, fact in sorted(ranked, key=lambda entry: entry[:3])]


def _rank(fact: ConsolidatedFinding) -> float:
    if fact.finding_id.startswith("S"):
        return -1
    if fact.severity:
        return _SEVERITIES.get(fact.severity, 3)
    if fact.metric and fact.category == "KPI_VALUE":
        return 0.5 if fact.unit == "PERCENT" and not fact.subject else 2
    return 1 if fact.category in ("COMPLIANCE_RISK", "LOW_IMPLEMENTATION") else 3


def by_importance(facts: Sequence[ConsolidatedFinding]) -> list[ConsolidatedFinding]:
    """Most urgent first, alternating between specialists so that each one is heard."""
    position: Counter[AgentType] = Counter()
    ranked = []
    for fact in sorted(facts, key=_rank):
        ranked.append((position[fact.agent_name], fact))
        position[fact.agent_name] += 1
    return [fact for _, fact in sorted(ranked, key=lambda entry: entry[0])]


def key_finding(fact: ConsolidatedFinding, language: Language) -> KeyFinding:
    return KeyFinding(
        statement=fact_text(fact, language),
        severity=fact.severity,
        finding_ids=[fact.finding_id],
        evidence_references=fact.evidence_references,
    )


def suggestions(briefing: Briefing) -> list[SuggestedAction]:
    """The specialists' own recommendations, in their order of priority."""
    chosen: dict[str, SuggestedAction] = {}
    for action, fact in _actions_with_facts(briefing):
        text = readable(action.action) if briefing.language is Language.ENGLISH else ""
        item = suggest(fact, briefing, len(chosen) + 1, text and text.rstrip(".") + ".")
        chosen.setdefault(item.title, item)
    opened = {item.target for item in chosen.values()}
    for fact in briefing.facts:
        if fact.finding_type is T.COURSE_RECOMMENDATION and fact.category not in opened:
            item = suggest(fact, briefing, len(chosen) + 1)
            chosen.setdefault(item.title, item)
    return list(chosen.values())[:MAX_ACTIONS]


def relevant_notes(briefing: Briefing, used: set[str]) -> list[Note]:
    """Notes about the whole answer, and those of the facts it uses."""
    return [note for note in briefing.notes if not note.fact_ids or note.fact_ids & used]


def limitation_texts(briefing: Briefing, texts: Sequence[str]) -> list[str]:
    """Contradictions are always reported, next to the given limitations."""
    texts = list(texts)
    for conflict in briefing.conflicts:
        values = [readable(value, briefing.language) for value in conflict.values]
        texts.append(message("CONFLICT", briefing.language, values=" / ".join(values)))
    return list(dict.fromkeys(texts))


def compose(
    briefing: Briefing, reason: FallbackReason, report: ValidationReport | None = None
) -> ChatAnswer:
    """The answer without a model: validated facts in fixed sentences."""
    language = briefing.language
    R = FallbackReason
    findings, actions, limitations = [], [], []
    if reason is R.CLARIFICATION_REQUIRED:
        answer = _clarification_text(briefing)
    elif reason in (R.FORBIDDEN, R.OUT_OF_SCOPE):
        answer = message(reason, language)
    elif reason in (R.NO_DATA, R.EXECUTION_FAILED):
        answer = message(reason, language)
        limitations = limitation_texts(briefing, [note.text for note in briefing.notes])
    else:
        facts = by_importance(briefing.facts)
        findings = [key_finding(fact, language) for fact in facts[:MAX_KEY_FINDINGS]]
        actions = suggestions(briefing)
        supported = {r for action in actions for r in action.supporting_evidence}
        used = {i for finding in findings for i in finding.finding_ids} | {
            fact.finding_id
            for fact in briefing.facts
            if fact.finding_type is T.COURSE_RECOMMENDATION
            and supported.issuperset(fact.evidence_references)
        }
        notes = relevant_notes(briefing, used)
        limitations = limitation_texts(briefing, [note.text for note in notes])
        sentences = [finding.statement for finding in findings[:4]]
        if len(facts) > 1:
            sentences.insert(0, message("SUMMARY", language))
            if actions:
                title = actions[0].title
                sentences.append(message("PRIORITY", language, title=title))
        answer = " ".join(sentences)
    if reason not in PLANNED_REASONS:
        limitations.append(message("FALLBACK", language))
    cited = [r for f in findings for r in f.evidence_references]
    cited += [r for a in actions for r in a.supporting_evidence]
    return ChatAnswer(
        answer=answer,
        key_findings=findings,
        recommended_actions=actions,
        evidence_references=list(dict.fromkeys(cited)),
        data_limitations=limitations,
        suggested_questions=follow_ups(
            briefing.agents, briefing.role, briefing.question, language
        ),
        language=language,
        generation_mode=GenerationMode.DETERMINISTIC_FALLBACK,
        fallback_reason=reason,
        validation=report or ValidationReport(outcome=ValidationOutcome.NOT_APPLICABLE),
    )


def _clarification_text(briefing: Briefing) -> str:
    plan = briefing.execution.plan
    if plan.status is PlanStatus.CLARIFICATION_REQUIRED:
        if plan.clarification_reason == "MODEL_REQUESTED":
            # Written by the planner in the user's language.
            return plan.clarification_question
        return clarification(plan.clarification_reason, briefing.language)
    text = clarification(None, briefing.language)
    candidates = [
        candidate.employee_id
        for result in briefing.execution.agent_results
        for candidate in result.candidates
    ]
    return f"{text} ({', '.join(dict.fromkeys(candidates))})" if candidates else text
