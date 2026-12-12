from collections import Counter
from collections.abc import Sequence
from datetime import date
from functools import partial

from app.agents.backend_specialist import BackendSpecialist
from app.core.formatting import format_percent
from app.schemas.agent import (
    AgentTask,
    AgentType,
    ComplianceFocus,
    DataScope,
    TaskFilters,
    UserContext,
)
from app.schemas.compliance import (
    ComplianceItem,
    ComplianceStatus,
    ComplianceSummary,
    EmployeeMatch,
    ObligationKind,
)
from app.schemas.consolidation import UpstreamContext
from app.schemas.execution import (
    AgentResult,
    AgentResultStatus,
    Finding,
    RecommendedAction,
    Urgency,
)
from app.tools import compliance_tools as tools
from app.tools.compliance_tools import ComplianceTool, evidence_from, source_id

_TOOLS: dict[ComplianceFocus, ComplianceTool] = {
    ComplianceFocus.COMPLIANCE_STATUS: tools.get_team_compliance,
    ComplianceFocus.OUTSTANDING_OBLIGATIONS: tools.get_outstanding_obligations,
    ComplianceFocus.OVERDUE_TRAINING: tools.get_overdue_obligations,
    ComplianceFocus.UPCOMING_DEADLINES: tools.get_upcoming_deadlines,
    ComplianceFocus.AT_RISK_EMPLOYEES: tools.get_at_risk_employees,
    ComplianceFocus.EXPIRING_CERTIFICATIONS: tools.get_expiring_certifications,
}

_URGENCY = {
    ComplianceStatus.NON_COMPLIANT: Urgency.CRITICAL,
    ComplianceStatus.AT_RISK: Urgency.HIGH,
    ComplianceStatus.UNRESOLVED: Urgency.MEDIUM,
    ComplianceStatus.COMPLIANT: Urgency.LOW,
    ComplianceStatus.NOT_APPLICABLE: Urgency.INFO,
}
_URGENCY_ORDER = list(Urgency)

_TRAINING_ACTIONS = {
    ComplianceStatus.NON_COMPLIANT: "Complete the overdue training immediately",
    ComplianceStatus.AT_RISK: "Complete the training by its deadline",
    ComplianceStatus.UNRESOLVED: "Correct the missing information to determine the status",
    ComplianceStatus.COMPLIANT: "Plan the training ahead of its deadline",
}
_CERTIFICATION_ACTIONS = {
    ComplianceStatus.NON_COMPLIANT: "Renew the expired certification immediately",
    ComplianceStatus.AT_RISK: "Renew the certification by its expiry date",
    ComplianceStatus.UNRESOLVED: "Correct the missing information to determine the status",
}


class ComplianceAgent(BackendSpecialist):
    """Retrieves compliance evidence and orders it by urgency, without any LLM call.

    Statuses, rates and remaining days come from the backend and are never recalculated.
    """

    name = AgentType.COMPLIANCE
    label = "compliance"

    async def _retrieve(
        self,
        task: AgentTask,
        context: UserContext,
        scope: DataScope,
        employee: EmployeeMatch | None,
        upstream: Sequence[UpstreamContext],
    ) -> AgentResult:
        employee_id = employee.employee_id if employee else None
        selected = _select_tools(task.focus, scope, named=employee is not None)
        run = await self._run_tools(
            {
                tool.__name__: partial(tool, self._client, context, scope, employee_id)
                for tool in selected
            }
        )
        successes = list(run.results.values())
        limitations = list(run.limitations)
        if task.filters != TaskFilters():
            limitations.append(
                "Business unit, population and date filters are not applied to compliance records"
            )

        if not successes:
            return self._result(
                task,
                run.failure_status(),
                "No compliance data could be retrieved",
                limitations=limitations,
                tools_executed=run.usages,
                target_employee_id=employee_id,
            )

        # Two tools can return the same record.
        evidence = {e.evidence_id: e for result in successes for e in result.evidence}
        items = {i.obligation_id: i for result in successes for i in result.items}
        summaries = [r.summary for r in successes if r.summary and r.summary.active_headcount]
        ordered = sorted(items.values(), key=_by_urgency)
        findings = [_summary_finding(s) for s in summaries] + [_item_finding(i) for i in ordered]
        limitations.extend(_missing_information(ordered, summaries))

        if not run.is_complete:
            status = AgentResultStatus.PARTIAL
        else:
            status = AgentResultStatus.SUCCESS if findings else AgentResultStatus.NO_DATA

        cited = {evidence_id for finding in findings for evidence_id in finding.evidence_ids}
        used_evidence = [e for e in evidence.values() if e.evidence_id in cited]
        if employee:
            # Shows which record the name in the question was resolved to.
            identity = evidence_from(employee.source, is_mock=self._client.is_mock)
            used_evidence.append(identity)
        return self._result(
            task,
            status,
            _describe(ordered, summaries, scope, employee_id, context.reference_date),
            findings=findings,
            evidence=used_evidence,
            recommended_actions=_recommend(ordered),
            limitations=limitations,
            tools_executed=run.usages,
            target_employee_id=employee_id,
        )


def _select_tools(
    focus: Sequence[ComplianceFocus], scope: DataScope, *, named: bool
) -> list[ComplianceTool]:
    individual = named or scope is DataScope.PERSONAL
    status_tool = tools.get_employee_compliance if named else tools.get_personal_compliance
    if not focus:
        # The planner gave no topic: return an overview.
        focus = [ComplianceFocus.COMPLIANCE_STATUS]
        if not individual:
            focus += [ComplianceFocus.OVERDUE_TRAINING, ComplianceFocus.AT_RISK_EMPLOYEES]
    selected: list[ComplianceTool] = []
    for topic in focus:
        if individual and topic in (
            ComplianceFocus.COMPLIANCE_STATUS,
            ComplianceFocus.AT_RISK_EMPLOYEES,
        ):
            # For one person, show the status whatever it is, with the obligations behind it.
            selected += [status_tool, tools.get_outstanding_obligations]
        else:
            selected.append(_TOOLS[topic])
    return list(dict.fromkeys(selected))


def _by_urgency(item: ComplianceItem) -> tuple[int, date, str, str]:
    return (
        _URGENCY_ORDER.index(_URGENCY[item.status]),
        item.due_date or date.max,
        item.employee_id,
        item.obligation_id,
    )


def _item_finding(item: ComplianceItem) -> Finding:
    return Finding(
        urgency=_URGENCY[item.status],
        explanation=_explain(item),
        title=item.title,
        employee_id=item.employee_id,
        employee_name=item.employee_name,
        status=item.status,
        due_date=item.due_date,
        days_remaining=item.days_remaining,
        evidence_ids=[source_id(item.source)],
    )


def _explain(item: ComplianceItem) -> str:
    certification = item.kind is ObligationKind.CERTIFICATION
    subject = "Certification" if certification else "Mandatory training"
    days = item.days_remaining
    if days is None:
        text = f"{subject} without a usable deadline"
    elif days == 0:
        text = f"{subject} {'expires' if certification else 'due'} today"
    elif days > 0:
        text = f"{subject} {'expires' if certification else 'due'} in {days} day(s)"
    else:
        text = f"{subject} {'expired' if certification else 'overdue by'} {-days} day(s)"
        text += " ago" if certification else ""
    if item.renewal_pending:
        text += "; a renewal is pending, so the current obligation still applies"
    return text


def _summary_finding(summary: ComplianceSummary) -> Finding:
    rate = format_percent(summary.compliance_rate)
    return Finding(
        urgency=Urgency.INFO,
        explanation=(
            f"Compliance rate {rate} for an active headcount of {summary.active_headcount}: "
            f"{summary.compliant} compliant, {summary.at_risk} at risk, "
            f"{summary.non_compliant} non-compliant, {summary.unresolved} unresolved, "
            f"{summary.not_applicable} not applicable. At-risk employees count as compliant; "
            "unresolved and not applicable employees are excluded from the rate."
        ),
        evidence_ids=[source_id(summary.source)],
    )


def _recommend(items: Sequence[ComplianceItem]) -> list[RecommendedAction]:
    actions = []
    for item in items:
        training = item.kind is ObligationKind.TRAINING
        action = (_TRAINING_ACTIONS if training else _CERTIFICATION_ACTIONS).get(item.status)
        if action:
            actions.append(
                RecommendedAction(
                    priority=len(actions) + 1,
                    action=action,
                    employee_id=item.employee_id,
                    evidence_ids=[source_id(item.source)],
                )
            )
    return actions


def _missing_information(
    items: Sequence[ComplianceItem], summaries: Sequence[ComplianceSummary]
) -> list[str]:
    notes = [
        f"Missing source information ({', '.join(item.missing_information)}) "
        f"for {source_id(item.source)}"
        for item in items
        if item.missing_information
    ]
    notes += [
        f"{summary.unresolved} employee(s) could not be evaluated"
        for summary in summaries
        if summary.unresolved
    ]
    return notes


def _describe(
    items: Sequence[ComplianceItem],
    summaries: Sequence[ComplianceSummary],
    scope: DataScope,
    employee_id: str | None,
    reference_date: date,
) -> str:
    coverage = f"employee {employee_id}" if employee_id else f"scope {scope}"
    where = f"({coverage}, reference date {reference_date.isoformat()})"
    if items:
        counts = Counter(_URGENCY[item.status] for item in items)
        detail = ", ".join(f"{counts[level]} {level}" for level in Urgency if counts[level])
        employees = len({item.employee_id for item in items})
        return f"{len(items)} obligation(s) for {employees} employee(s): {detail} {where}"
    if summaries:
        return f"Compliance status retrieved {where}"
    return f"No matching obligations {where}"
