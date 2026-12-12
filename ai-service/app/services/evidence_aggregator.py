"""Facts of validated specialist results: consolidated for the caller, or handed to a task.

Nothing is calculated here. Figures are never added or averaged, contradictions are reported
instead of resolved, and what is unknown stays unknown. No LLM is involved.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from datetime import date

from app.agents.registry import AGENT_REGISTRY
from app.core.text import normalize_text
from app.schemas.agent import AgentTask, AgentType, DataScope, FactType, UserContext
from app.schemas.analytics import AnalyticalFinding, Unit
from app.schemas.consolidation import (
    ConflictHandling,
    ConflictType,
    ConsolidatedAction,
    ConsolidatedFinding,
    ConsolidatedResult,
    DetectedConflict,
    UpstreamContext,
)
from app.schemas.data_quality import DataQualityReport
from app.schemas.execution import AgentResult, AgentResultStatus, Evidence, Finding
from app.schemas.learning import LearningReport

S = AgentResultStatus
ANSWERED = frozenset({S.SUCCESS, S.PARTIAL})

DIFFERENT_RATES = (
    "The compliance rates use different definitions (employees, trainings or obligations), so they "
    "must not be added or averaged"
)

Outcomes = Sequence[tuple[AgentTask, AgentResult]]


# --- Facts -------------------------------------------------------------------------------


def facts_of(task: AgentTask, result: AgentResult, today: date) -> list[ConsolidatedFinding]:
    """Every finding of a result in one common form, without names of employees."""
    facts = [
        *map(_from_compliance, result.findings),
        *map(_from_analytics, result.analytics_findings),
        *(_from_learning(result.learning) if result.learning else ()),
        *(_from_data_quality(result.data_quality) if result.data_quality else ()),
    ]
    common = {"finding_id": "", "agent_name": result.agent_name, "task_ids": [task.task_id]}
    return [ConsolidatedFinding(**{"reference_date": today, **common, **fact}) for fact in facts]


def _from_compliance(finding: Finding) -> dict[str, object]:
    # A finding without a status is about a group, not about one obligation.
    is_obligation = finding.status is not None
    return {
        "finding_type": FactType.OBLIGATION if is_obligation else FactType.COMPLIANCE_SUMMARY,
        "severity": finding.urgency,
        "subject": finding.title,
        "statement": finding.explanation,
        "employee_id": finding.employee_id,
        "status": finding.status,
        "due_date": finding.due_date,
        "evidence_references": finding.evidence_ids,
    }


def _from_analytics(finding: AnalyticalFinding) -> dict[str, object]:
    shared = {
        "subject",
        "metric",
        "value",
        "display_value",
        "unit",
        "numerator",
        "denominator",
        "evidence_references",
    }
    return {
        "finding_type": FactType.METRIC,
        "category": finding.finding_type,
        "statement": finding.explanation,
        "employee_id": finding.applied_filters.employee_id,
        "reference_date": finding.reference_date,
        "reporting_interval": finding.reporting_interval,
        "applied_filters": finding.applied_filters,
        "limitations": finding.data_limitations,
        **{name: getattr(finding, name) for name in shared},
    }


def _from_learning(report: LearningReport) -> Iterator[dict[str, object]]:
    def fact(kind: FactType, subject: str, statement: str, item: object, **fields: object):
        return {
            "finding_type": kind,
            "subject": subject,
            "statement": statement,
            "employee_id": report.employee_id,
            "evidence_references": item.evidence_references,
            **fields,
        }

    for item in report.mandatory_priorities:
        yield fact(
            FactType.MANDATORY_ITEM,
            item.title,
            "Open mandatory training, to complete before any recommended course",
            item,
            category=item.origin,
            due_date=item.due_date,
            limitations=item.limitations,
        )
    plan = report.learning_plan
    for course in [*(plan.ordered_course_recommendations if plan else ()), *report.courses]:
        yield fact(
            FactType.COURSE_RECOMMENDATION,
            course.title,
            course.recommendation_reason,
            course,
            category=course.course_id,
            limitations=course.limitations,
        )
    for path in report.learning_paths:
        yield fact(
            FactType.LEARNING_PATH,
            path.title,
            f"{path.completed_mandatory_modules} of {path.total_mandatory_modules} mandatory "
            f"modules completed ({path.display_progress})",
            path,
            value=path.progress_percent,
            unit=Unit.PERCENT,
            display_value=path.display_progress,
            limitations=path.validation_issues,
        )
    for item in report.certifications:
        yield fact(
            FactType.CERTIFICATION,
            item.name,
            item.guidance,
            item,
            category=item.state,
            due_date=item.expires_on,
        )
    for item in report.platform_access:
        yield fact(
            FactType.PLATFORM_ACCESS, item.provider, item.explanation, item, category=item.status
        )
    for item in report.learning_history:
        hours = item.observed_hours
        yield fact(
            FactType.LEARNING_RECORD,
            item.title,
            "Recorded learning activity",
            item,
            category=item.status,
            value=hours,
            unit=Unit.HOURS if hours is not None else None,
            limitations=["The observed hours are unknown"] if hours is None else [],
        )


def _from_data_quality(report: DataQualityReport) -> Iterator[dict[str, object]]:
    if totals := report.synchronization:
        yield {
            "finding_type": FactType.SYNCHRONIZATION,
            "subject": totals.synchronization_id,
            "statement": f"Directory synchronization completed on {totals.completed_on}: "
            f"{totals.added} added, {totals.removed} removed, {totals.modified} modified, "
            f"{totals.unchanged} unchanged",
            "evidence_references": totals.evidence_references,
        }
    for finding in report.findings:
        yield {
            "finding_type": FactType.DATA_QUALITY_ISSUE,
            "category": finding.issue_type,
            "severity": finding.severity,
            "subject": finding.affected_entity.reference,
            "statement": finding.detected_difference,
            "employee_id": finding.affected_entity.employee_id,
            "evidence_references": finding.evidence_references,
            "limitations": finding.limitations,
        }
    # Next to the changes of a synchronization, its movements would repeat them.
    for movement in [] if report.synchronization else report.movements:
        yield {
            "finding_type": FactType.EMPLOYEE_MOVEMENT,
            "category": movement.movement_type,
            "subject": movement.movement_id,
            "statement": movement.explanation,
            "employee_id": movement.employee_id,
            "evidence_references": movement.evidence_references,
        }
    for entry in report.history.entries if report.history else ():
        yield {
            "finding_type": FactType.EMPLOYEE_MOVEMENT,
            "category": entry.movement_type,
            "subject": report.history.external_id,
            "statement": f"Directory event effective on {entry.effective_date}",
            "employee_id": report.history.employee_id,
            "evidence_references": entry.evidence_references,
        }


# --- Exchange between specialists ----------------------------------------------------------


def upstream_context(
    task: AgentTask, upstream: AgentTask, result: AgentResult, context: UserContext
) -> UpstreamContext:
    """The facts of `upstream` that `task` can use, limited to the person it is about.

    The objective of the other task is model text and is not passed on.
    """
    usable = AGENT_REGISTRY[task.agent].consumes
    facts = [
        fact
        for fact in facts_of(upstream, result, context.reference_date)
        if fact.finding_type in usable
    ]
    if task.scope is DataScope.PERSONAL:
        facts = [fact for fact in facts if fact.employee_id == context.user_id]
    elif result.target_employee_id:
        facts = [fact for fact in facts if fact.employee_id == result.target_employee_id]
    cited = {reference for fact in facts for reference in fact.evidence_references}
    return UpstreamContext(
        agent_name=result.agent_name,
        status=result.status,
        scope=upstream.scope,
        filters=upstream.filters,
        reference_date=context.reference_date,
        facts=facts,
        evidence=[e for e in result.evidence if e.evidence_id in cited],
        limitations=result.limitations,
    )


# --- Consolidation -----------------------------------------------------------------------


def consolidate(outcomes: Outcomes, context: UserContext) -> ConsolidatedResult:
    """One result for the plan. `outcomes` are in plan order and already validated."""
    conflicts: list[DetectedConflict] = []
    evidence = _merge_evidence(outcomes, conflicts)
    facts: list[ConsolidatedFinding] = []
    for task, result in outcomes:
        for fact in facts_of(task, result, context.reference_date):
            if conflict := _mismatch(fact, task, context.reference_date):
                conflicts.append(conflict)
            elif evidence.keys() >= set(fact.evidence_references):
                facts.append(fact)
    facts = _merge_facts(facts)
    conflicts += _contradictions(facts)

    actions = _merge_actions(outcomes, set(evidence))
    # In order of appearance, and only what is still cited.
    cited = dict.fromkeys(r for item in [*facts, *actions] for r in item.evidence_references)
    return ConsolidatedResult(
        consolidated_findings=facts,
        evidence=[evidence[reference] for reference in cited],
        evidence_references=list(cited),
        recommended_actions=actions,
        limitations=_limitations(outcomes, facts, conflicts),
        detected_conflicts=_unique_conflicts(conflicts),
    )


def _merge_evidence(
    outcomes: Outcomes, conflicts: list[DetectedConflict]
) -> dict[str, Evidence]:
    """Each source record once. Distinct records, such as repeated attempts, all remain."""
    merged: dict[str, Evidence] = {}
    items = [(result.agent_name, e) for _, result in outcomes for e in result.evidence]
    if len({e.mock_mode for _, e in items}) > 1:
        # Synthetic records must never support a statement about real data.
        agents = [agent for agent, e in items if e.mock_mode]
        items = [(agent, e) for agent, e in items if not e.mock_mode]
        conflicts.append(
            DetectedConflict(
                conflict_type=ConflictType.MOCK_MODE,
                handling=ConflictHandling.EXCLUDED,
                description="Synthetic evidence was mixed with real evidence and left out",
                agents=list(dict.fromkeys(agents)),
            )
        )
    origin: dict[str, AgentType] = {}
    for agent, item in items:
        known = merged.get(item.evidence_id)
        if known is None:
            merged[item.evidence_id] = item
            origin[item.evidence_id] = agent
            continue
        if known.movement_id is None and item.movement_id:
            # The same record, with one more detail.
            known = merged[item.evidence_id] = known.model_copy(
                update={"movement_id": item.movement_id}
            )
        if (known.record_id, known.evidence_type) != (item.record_id, item.evidence_type):
            conflicts.append(
                DetectedConflict(
                    conflict_type=ConflictType.EVIDENCE,
                    handling=ConflictHandling.KEPT,
                    description="The same source row is described as two different records",
                    agents=list(dict.fromkeys([origin[item.evidence_id], agent])),
                    values=[known.record_id, item.record_id],
                    evidence_references=[item.evidence_id],
                )
            )
    return merged


def _mismatch(
    fact: ConsolidatedFinding, task: AgentTask, today: date
) -> DetectedConflict | None:
    """A fact about another date or population does not answer this request."""
    applied, wanted = fact.applied_filters, task.filters
    if fact.reference_date != today:
        kind, values = ConflictType.REFERENCE_DATE, [str(today), str(fact.reference_date)]
        text = "Findings with another reference date were left out"
    elif applied and (
        (task.scope and applied.scope is not task.scope)
        or (wanted.population and applied.population is not wanted.population)
        or (
            wanted.business_unit
            and normalize_text(applied.business_unit or "") != normalize_text(wanted.business_unit)
        )
    ):
        kind, values = ConflictType.FILTERS, []
        text = "Findings about another scope or population were left out"
    else:
        return None
    return DetectedConflict(
        conflict_type=kind,
        handling=ConflictHandling.EXCLUDED,
        description=text,
        agents=[fact.agent_name],
        values=values,
    )


def _merge_facts(facts: Iterable[ConsolidatedFinding]) -> list[ConsolidatedFinding]:
    """Keep identical findings of several tasks once, then number them."""
    merged: dict[str, ConsolidatedFinding] = {}
    for fact in facts:
        key = fact.model_dump_json(exclude={"finding_id", "task_ids"})
        if key in merged:
            merged[key].task_ids += [t for t in fact.task_ids if t not in merged[key].task_ids]
        else:
            merged[key] = fact
    for number, fact in enumerate(merged.values(), start=1):
        fact.finding_id = f"F{number}"
    return list(merged.values())


def _contradictions(facts: Sequence[ConsolidatedFinding]) -> list[DetectedConflict]:
    """Different values for exactly the same question. Neither value is preferred."""
    claims: dict[tuple[object, ...], list[tuple[str, ConsolidatedFinding]]] = defaultdict(list)
    for fact in facts:
        if fact.metric:
            # The metric and its filters are part of the key, so only equal definitions compare.
            filters = fact.applied_filters.model_dump_json() if fact.applied_filters else ""
            interval = fact.reporting_interval
            period = interval.model_dump_json() if interval else ""
            key = (fact.metric, fact.category, fact.subject, filters, period)
            claims[(ConflictType.METRIC_VALUE, *key)].append((str(fact.value), fact))
        if fact.finding_type in (FactType.OBLIGATION, FactType.MANDATORY_ITEM):
            for reference in fact.evidence_references:
                due = str(fact.due_date)
                claims[(ConflictType.DUE_DATE, reference)].append((due, fact))
                if fact.status:
                    claims[(ConflictType.STATUS, reference)].append((fact.status, fact))
    texts = {
        ConflictType.METRIC_VALUE: "The same figure has different values",
        ConflictType.DUE_DATE: "The same obligation has different deadlines",
        ConflictType.STATUS: "The same obligation has different statuses",
    }
    conflicts = []
    for (kind, *_), entries in claims.items():
        values = list(dict.fromkeys(value for value, _ in entries))
        if len(values) < 2:
            continue
        references = [r for _, fact in entries for r in fact.evidence_references]
        conflicts.append(
            DetectedConflict(
                conflict_type=kind,
                handling=ConflictHandling.KEPT,
                description=f"{texts[kind]}; the source records must be checked",
                agents=list(dict.fromkeys(fact.agent_name for _, fact in entries)),
                values=values,
                evidence_references=list(dict.fromkeys(references)),
            )
        )
    return conflicts


def _unique_conflicts(conflicts: Iterable[DetectedConflict]) -> list[DetectedConflict]:
    return list({conflict.model_dump_json(): conflict for conflict in conflicts}.values())


def _merge_actions(outcomes: Outcomes, known: set[str]) -> list[ConsolidatedAction]:
    """By the priority each specialist gave, then in plan order. Equal actions are merged."""
    ranked = sorted(
        (
            (action.priority, position, result.agent_name, action)
            for position, (_, result) in enumerate(outcomes)
            for action in result.recommended_actions
            if known.issuperset(action.evidence_ids)
        ),
        key=lambda entry: entry[:2],
    )
    merged: dict[tuple[str, str | None], ConsolidatedAction] = {}
    for _, _, agent, action in ranked:
        entry = merged.setdefault(
            (action.action, action.employee_id),
            ConsolidatedAction(
                priority=len(merged) + 1,
                action=action.action,
                employee_id=action.employee_id,
                agents=[],
                evidence_references=[],
            ),
        )
        entry.agents = list(dict.fromkeys([*entry.agents, agent]))
        references = [*entry.evidence_references, *action.evidence_ids]
        entry.evidence_references = list(dict.fromkeys(references))
    return list(merged.values())


def _limitations(
    outcomes: Outcomes, facts: Sequence[ConsolidatedFinding], conflicts: list[DetectedConflict]
) -> list[str]:
    notes = []
    for _, result in outcomes:
        if result.status not in ANSWERED:
            notes.append(f"{result.agent_name}: {result.summary}")
        notes += [f"{result.agent_name}: {note}" for note in result.limitations]
    rates = {f.metric for f in facts if f.metric and f.metric.endswith("COMPLIANCE_RATE")}
    if len(rates) > 1:
        notes.append(DIFFERENT_RATES)
    notes += [c.description for c in conflicts if c.handling is ConflictHandling.EXCLUDED]
    return list(dict.fromkeys(notes))
