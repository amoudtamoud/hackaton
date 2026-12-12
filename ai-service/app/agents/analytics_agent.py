from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from functools import partial
from typing import Any

from app.agents.backend_specialist import BackendSpecialist
from app.core.formatting import format_hours, format_percent
from app.schemas.agent import (
    AgentTask,
    AgentType,
    AnalyticsFocus,
    DataScope,
    Population,
    UserContext,
)
from app.schemas.analytics import (
    AnalyticalFinding,
    AnalyticsFindingType,
    AnalyticsQuery,
    AppliedFilters,
    BusinessUnitCompliance,
    BusinessUnitRow,
    Comparison,
    ContributingRecord,
    Contribution,
    DataCoverage,
    KpiEvidence,
    KpiOverview,
    MetricName,
    MetricsResponse,
    MetricValue,
    ProviderCoverage,
    ReportingInterval,
    Unit,
    unit_of,
)
from app.schemas.compliance import EmployeeMatch, SourceReference
from app.schemas.consolidation import UpstreamContext
from app.schemas.execution import AgentResult, AgentResultStatus, Evidence, RecommendedAction
from app.tools import analytics_tools as tools
from app.tools.analytics_tools import AnalyticsTool
from app.tools.compliance_tools import evidence_from

M = MetricName
F = AnalyticsFindingType
# Evidence by metric and business unit filter.
_Records = dict[tuple[MetricName, str | None], KpiEvidence]

_TOOLS: dict[AnalyticsFocus, list[AnalyticsTool]] = {
    AnalyticsFocus.KPI_OVERVIEW: [tools.get_kpi_overview],
    AnalyticsFocus.TRAINING_REQUESTS: [tools.get_training_requests_summary],
    AnalyticsFocus.IMPLEMENTATION_RATE: [tools.get_implementation_rate],
    AnalyticsFocus.TRAINING_STATUS: [
        tools.get_training_status_distribution,
        tools.get_data_coverage,
    ],
    AnalyticsFocus.TRAINING_HOURS: [tools.get_training_hours, tools.get_data_coverage],
    AnalyticsFocus.TRAINING_PARTICIPATION: [
        tools.get_training_participation,
        tools.get_data_coverage,
    ],
    AnalyticsFocus.COMPLIANCE_METRICS: [tools.get_compliance_metrics],
    AnalyticsFocus.COMPLIANCE_BY_BUSINESS_UNIT: [tools.get_compliance_by_business_unit],
    AnalyticsFocus.DATA_COVERAGE: [tools.get_data_coverage],
}

# The overview already contains the figures of every other tool except this one.
_NOT_IN_OVERVIEW = {tools.get_compliance_by_business_unit}

_LABELS = {
    M.TRAINING_REQUESTS: "Training requests created in the interval, in any state",
    M.APPROVED_REQUESTS: "Approved requests created in the interval",
    M.PENDING_REQUESTS: "Pending requests created in the interval",
    M.REJECTED_REQUESTS: "Rejected requests created in the interval",
    M.IMPLEMENTED_TRAININGS: "Approved requests with qualifying linked activity",
    M.IMPLEMENTATION_RATE: "Implemented share of approved requests",
    M.APPROVED_WITHOUT_QUALIFYING_ACTIVITY: "Approved requests without qualifying activity",
    M.APPROVED_WITHOUT_LINKED_ACTIVITY: "Approved requests without any linked activity record",
    M.STATUS_COMPLETED: "Participations completed",
    M.STATUS_NOT_COMPLETED: "Participations ended without completion",
    M.STATUS_IN_PROGRESS: "Participations in progress",
    M.STATUS_NOT_STARTED: "Participations not started",
    M.TOTAL_TRAINING_HOURS: "Observed training hours",
    M.AVERAGE_TRAINING_HOURS: "Observed training hours per active employee",
    M.ACTIVE_EMPLOYEES: "Active employees, with or without activity",
    M.EMPLOYEES_WITHOUT_ACTIVITY: "Active employees without eligible activity",
    M.RECORDS_MISSING_HOURS: "Activity records without observed hours",
    M.DISTINCT_COURSES: "Distinct courses with recorded participation",
    M.INDIVIDUAL_PARTICIPATIONS: "Individual participations (distinct employee and course)",
    M.REPEATED_ATTEMPTS: "Repeated attempts, not counted as participations",
    M.EMPLOYEE_COMPLIANCE_RATE: "EMPLOYEE compliance rate (compliant and at-risk employees)",
    M.TRAINING_COMPLIANCE_RATE: "TRAINING compliance rate (mandatory training obligations)",
    M.OBLIGATION_COMPLIANCE_RATE: "OBLIGATION compliance rate (training and certifications)",
    M.UNRESOLVED_EMPLOYEES: "Employees whose compliance could not be evaluated",
}
# Measured on the reference date, so the reporting interval does not apply.
_POINT_IN_TIME = {
    M.EMPLOYEE_COMPLIANCE_RATE,
    M.TRAINING_COMPLIANCE_RATE,
    M.OBLIGATION_COMPLIANCE_RATE,
    M.UNRESOLVED_EMPLOYEES,
}
# Depend on the activity that providers delivered.
_ACTIVITY_BASED = {
    M.STATUS_COMPLETED,
    M.STATUS_NOT_COMPLETED,
    M.STATUS_IN_PROGRESS,
    M.STATUS_NOT_STARTED,
    M.TOTAL_TRAINING_HOURS,
    M.AVERAGE_TRAINING_HOURS,
    M.EMPLOYEES_WITHOUT_ACTIVITY,
    M.DISTINCT_COURSES,
    M.INDIVIDUAL_PARTICIPATIONS,
}

NO_CAUSE = "The figures measure the gap; they do not establish its cause"
BY_RATE = "Ranked by rate: another business unit can have more non-compliant employees"
SMALL_GROUP = 5


class AnalyticsAgent(BackendSpecialist):
    """Retrieves KPIs and states measurable gaps, without any LLM call.

    Figures come from the backend. Every finding is a verified fact with its evidence: this
    agent never produces hypotheses or explains why a figure is high or low.
    """

    name = AgentType.ANALYTICS
    label = "analytics"

    async def _retrieve(
        self,
        task: AgentTask,
        context: UserContext,
        scope: DataScope,
        employee: EmployeeMatch | None,
        upstream: Sequence[UpstreamContext],
    ) -> AgentResult:
        employee_id = employee.employee_id if employee else None
        query, notes = _build_query(task, context, scope, employee_id)
        if query is None:
            return self._result(
                task,
                AgentResultStatus.FORBIDDEN,
                "The requested filters are outside the authorized data",
                limitations=notes,
                target_employee_id=employee_id,
            )

        focus = task.focus or [AnalyticsFocus.KPI_OVERVIEW]
        selected = list(dict.fromkeys(tool for topic in focus for tool in _TOOLS[topic]))
        if tools.get_kpi_overview in selected:
            selected = [tools.get_kpi_overview] + [t for t in selected if t in _NOT_IN_OVERVIEW]
        run = await self._run_tools(self._calls(selected, context, query))
        if not run.results:
            return self._result(
                task,
                run.failure_status(),
                "No analytics data could be retrieved",
                limitations=notes + run.limitations,
                tools_executed=run.usages,
                target_employee_id=employee_id,
            )

        responses = list(run.results.values())
        records: _Records = {}
        overview = next((r for r in responses if isinstance(r, KpiOverview)), None)
        if overview:
            records = {(e.metric, query.business_unit): e for e in overview.evidence or []}

        # Second step: what is still missing, first the records behind each measured gap.
        calls: dict[str, Callable[[], Awaitable[KpiEvidence | DataCoverage]]] = {}
        for rate, q in _rates_with_gap(responses, query):
            if (rate.metric, q.business_unit) not in records:
                suffix = "" if q == query else ", lowest business unit"
                calls[f"get_kpi_evidence({rate.metric}{suffix})"] = (
                    partial(tools.get_kpi_evidence, self._client, context, q, rate)
                )
        if overview and overview.coverage:
            responses.append(overview.coverage)
        elif overview:
            calls |= self._calls([tools.get_data_coverage], context, query)
        details = await self._run_tools(calls)
        for response in details.results.values():
            if isinstance(response, KpiEvidence):
                records[(response.metric, response.query.business_unit)] = response
            else:
                responses.append(response)

        report = _Report(self._client.is_mock, query)
        for response in responses:
            if isinstance(response, DataCoverage):
                report.add_coverage(response)
        for response in responses:
            if isinstance(response, MetricsResponse):
                report.add_metrics(response, records)
            elif isinstance(response, BusinessUnitCompliance):
                report.add_business_units(response, records)

        evidence = dict(report.evidence)
        if employee:
            # Shows which record the name in the question was resolved to.
            identity = evidence_from(employee.source, is_mock=self._client.is_mock)
            evidence[identity.evidence_id] = identity
        if not (run.is_complete and details.is_complete):
            status = AgentResultStatus.PARTIAL
        else:
            status = AgentResultStatus.SUCCESS if report.findings else AgentResultStatus.NO_DATA
        return self._result(
            task,
            status,
            _describe(report.findings, query),
            analytics_findings=report.findings,
            evidence=list(evidence.values()),
            recommended_actions=_prioritize(report.findings),
            limitations=notes
            + run.limitations
            + details.limitations
            + report.coverage_notes,
            tools_executed=run.usages + details.usages,
            target_employee_id=employee_id,
        )

    def _calls(
        self, selected: Sequence[AnalyticsTool], context: UserContext, query: AnalyticsQuery
    ) -> dict[str, Callable[[], Awaitable[Any]]]:
        return {t.__name__: partial(t, self._client, context, query) for t in selected}


def _build_query(
    task: AgentTask, context: UserContext, scope: DataScope, employee_id: str | None
) -> tuple[AnalyticsQuery | None, list[str]]:
    """Combine trusted and requested filters. Returns no query if they contradict."""
    trusted = dict(context.business_filters)
    requested = task.filters
    unit = trusted.pop("business_unit", None)
    population = trusted.pop("population", None)
    if trusted:
        return None, ["An active business filter is not supported for analytics"]
    # A trusted filter can only be confirmed by the question, never replaced.
    if unit and requested.business_unit and unit.casefold() != requested.business_unit.casefold():
        return None, ["The requested business unit is outside the active filter"]
    if population and requested.population and population != requested.population:
        return None, ["The requested population is outside the active filter"]

    notes = []
    today = context.reference_date
    start = requested.start_date or date((requested.end_date or today).year, 1, 1)
    end = requested.end_date or today
    if end > today:
        end = today
        notes.append("The interval was limited to the reference date")
    if start > end:
        return None, ["The requested interval is after the reference date"]
    query = AnalyticsQuery(
        scope=scope,
        reference_date=today,
        start_date=start,
        end_date=end,
        business_unit=unit or requested.business_unit,
        population=Population(population) if population else requested.population,
        employee_id=employee_id,
    )
    return query, notes


def _rates_with_gap(
    responses: Sequence[MetricsResponse | BusinessUnitCompliance | DataCoverage],
    query: AnalyticsQuery,
) -> list[tuple[MetricValue, AnalyticsQuery]]:
    """Rates below 100% whose records are worth retrieving, with the query they answer."""
    rates = {}
    for response in responses:
        found = []
        if isinstance(response, BusinessUnitCompliance):
            if row := _lowest(response):
                narrowed = query.model_copy(update={"business_unit": row.business_unit})
                found = [(row.compliance, narrowed)]
        elif isinstance(response, MetricsResponse):
            names = (M.IMPLEMENTATION_RATE, M.EMPLOYEE_COMPLIANCE_RATE)
            found = [(rate, query) for name in names if (rate := response.get(name))]
        for rate, q in found:
            if _missing(rate):
                rates[(rate.metric, q.business_unit)] = (rate, q)
    return list(rates.values())


def _lowest(response: BusinessUnitCompliance) -> BusinessUnitRow | None:
    """Lowest rate; ties go to the most non-compliant employees, then to the name."""
    rated = [row for row in response.business_units if row.compliance.value is not None]
    if len(rated) < 2:
        return None
    return min(
        rated, key=lambda r: (r.compliance.value, -_missing(r.compliance), r.business_unit)
    )


def _missing(rate: MetricValue) -> int:
    """Records in the denominator that the numerator does not count."""
    return round((rate.denominator or 0) - (rate.numerator or 0))


class _Report:
    """Builds findings and collects the evidence they cite."""

    def __init__(self, is_mock: bool, query: AnalyticsQuery) -> None:
        self._is_mock = is_mock
        self._query = query
        self.findings: list[AnalyticalFinding] = []
        self.evidence: dict[str, Evidence] = {}
        self.coverage_notes: list[str] = []

    def add_metrics(
        self, response: MetricsResponse, records: _Records
    ) -> None:
        for metric in response.metrics:
            self._add(
                F.KPI_VALUE,
                metric,
                f"{_LABELS[metric.metric]}: {_display(metric)}{_fraction(metric)}",
                limitations=self.coverage_notes if metric.metric in _ACTIVITY_BASED else [],
            )

        implementation = response.get(M.IMPLEMENTATION_RATE)
        if implementation and (gap := _missing(implementation)):
            unlinked = round(response.get(M.APPROVED_WITHOUT_LINKED_ACTIVITY).value or 0)
            approved = round(implementation.denominator)
            self._add(
                F.LOW_IMPLEMENTATION,
                implementation,
                f"{gap} of {approved} approved requests have no qualifying activity: {unlinked} "
                f"have no linked record, and {gap - unlinked} have a linked record without "
                "progress, completion or hours",
                records=records.get((M.IMPLEMENTATION_RATE, self._query.business_unit)),
                limitations=[
                    NO_CAUSE,
                    "Activity that was not linked to its request cannot be counted",
                ],
                actions=[
                    f"Follow up on the {gap} approved requests without qualifying activity: "
                    "confirm whether each one started and link its activity "
                    f"(now {approved - gap} of {approved} implemented; "
                    f"target {approved} of {approved})"
                ],
            )

        compliance = response.get(M.EMPLOYEE_COMPLIANCE_RATE)
        if compliance and (gap := _missing(compliance)):
            self._add_compliance_risk(
                compliance,
                gap,
                records.get((M.EMPLOYEE_COMPLIANCE_RATE, self._query.business_unit)),
                "The selected population",
            )

        inactive = response.get(M.EMPLOYEES_WITHOUT_ACTIVITY)
        if inactive and inactive.value:
            count, total = round(inactive.value), round(response.get(M.ACTIVE_EMPLOYEES).value)
            self._add(
                F.PERFORMANCE_GAP,
                inactive,
                f"{count} of {total} active employees have no eligible activity. They are "
                "included in the average.",
                limitations=[NO_CAUSE, *self.coverage_notes],
                actions=[f"Review the training plans of the {count} employees without activity"],
            )
        missing_hours = response.get(M.RECORDS_MISSING_HOURS)
        if missing_hours and missing_hours.value:
            count = round(missing_hours.value)
            self._add(
                F.MISSING_DATA,
                missing_hours,
                f"{count} activity record(s) have no observed hours. They are not counted as "
                "zero, so the totals may be understated.",
                actions=[f"Obtain the hours of the {count} record(s) from their providers"],
            )
        unresolved = response.get(M.UNRESOLVED_EMPLOYEES)
        if unresolved and unresolved.value:
            self._add_unresolved(unresolved, round(unresolved.value))

    def add_business_units(
        self, response: BusinessUnitCompliance, records: _Records
    ) -> None:
        if not response.business_units:
            return
        total = response.total
        self._add(
            F.KPI_VALUE,
            total,
            f"{_LABELS[total.metric]}: {_display(total)}{_fraction(total)}",
        )
        # Lowest rate first; business units without any evaluated employee come last.
        rows = sorted(
            response.business_units,
            key=lambda r: (
                r.compliance.value is None,
                r.compliance.value or 0,
                -_missing(r.compliance),
                r.business_unit,
            ),
        )
        for row in rows:
            rate = row.compliance
            explanation = (
                f"{_display(rate)}{_fraction(rate)} for a headcount of {row.active_headcount}"
            )
            if row.unresolved:
                explanation += f"; {row.unresolved} employee(s) could not be evaluated"
            self._add(
                F.BUSINESS_UNIT_DIFFERENCE,
                rate,
                explanation,
                subject=row.business_unit,
                comparison=_compare(rate, total),
                limitations=_small_group(rate),
            )
        lowest = _lowest(response)
        if lowest and (gap := _missing(lowest.compliance)):
            self._add_compliance_risk(
                lowest.compliance,
                gap,
                records.get((M.EMPLOYEE_COMPLIANCE_RATE, lowest.business_unit)),
                "The business unit with the lowest employee compliance rate",
                subject=lowest.business_unit,
                comparison=_compare(lowest.compliance, total),
            )

    def add_coverage(self, response: DataCoverage) -> None:
        for provider in response.providers:
            if note := self._partial_coverage(provider):
                self.coverage_notes.append(
                    f"Partial activity data from {provider.provider}: {note}"
                )
                self._add_coverage_finding(
                    F.COVERAGE_LIMITATION, provider, f"Partial data: {note}"
                )
            if provider.records_without_date:
                self._add_coverage_finding(
                    F.MISSING_DATA,
                    provider,
                    f"{provider.records_without_date} activity record(s) have no usable date "
                    "and are excluded",
                )
            if provider.records_missing_hours:
                self._add_coverage_finding(
                    F.MISSING_DATA,
                    provider,
                    f"{provider.records_missing_hours} activity record(s) have no observed hours",
                )

    def _partial_coverage(self, provider: ProviderCoverage) -> str | None:
        start, end = self._query.start_date, self._query.end_date
        first, last = provider.covered_from, provider.covered_to
        if first is None or last is None or first > end or last < start:
            return "no data for the interval"
        if first > start or last < end:
            return f"only {max(first, start)} to {min(last, end)}"
        return None

    def _add_coverage_finding(
        self, finding_type: AnalyticsFindingType, provider: ProviderCoverage, explanation: str
    ) -> None:
        self._add(
            finding_type, None, explanation, subject=provider.provider, source=provider.source
        )

    def _add_compliance_risk(
        self,
        rate: MetricValue,
        gap: int,
        records: KpiEvidence | None,
        group: str,
        subject: str | None = None,
        comparison: Comparison | None = None,
    ) -> None:
        evaluated = round(rate.denominator)
        self._add(
            F.COMPLIANCE_RISK,
            rate,
            f"{group} has {gap} non-compliant employee(s) among {evaluated} evaluated: "
            f"{_display(rate)}",
            subject=subject,
            comparison=comparison,
            records=records,
            limitations=[NO_CAUSE, *_small_group(rate), *([BY_RATE] if subject else [])],
            actions=[
                f"Resolve the overdue or expired obligations of the {gap} non-compliant "
                f"employee(s) (now {evaluated - gap} of {evaluated}; "
                f"target {evaluated} of {evaluated})"
            ],
        )

    def _add_unresolved(self, metric: MetricValue, count: int) -> None:
        self._add(
            F.MISSING_DATA,
            metric,
            f"{count} employee(s) could not be evaluated. They are in the headcount but not in "
            "the employee compliance rate.",
            actions=[f"Complete the missing information of the {count} employee(s)"],
        )

    def _add(
        self,
        finding_type: AnalyticsFindingType,
        metric: MetricValue | None,
        explanation: str,
        *,
        subject: str | None = None,
        source: SourceReference | None = None,
        comparison: Comparison | None = None,
        records: KpiEvidence | None = None,
        limitations: Sequence[str] = (),
        actions: Sequence[str] = (),
    ) -> None:
        query = self._query
        references = [self._cite(metric.source if metric else source)]
        contributing = []
        for record in records.records if records else []:
            # The records that explain a gap are those missing from the numerator.
            if record.contribution is Contribution.NOT_COUNTED:
                references.append(self._cite(record.source))
                contributing.append(
                    ContributingRecord(
                        evidence_id=references[-1],
                        contribution=record.contribution,
                        employee_id=record.employee_id,
                    )
                )
        if records and records.not_counted > len(contributing):
            limitations = [
                *limitations,
                f"Only {len(contributing)} of {records.not_counted} records are listed",
            ]
        interval = ReportingInterval(start_date=query.start_date, end_date=query.end_date)
        is_unit = metric is not None and subject is not None
        self.findings.append(
            AnalyticalFinding(
                finding_type=finding_type,
                metric=metric.metric if metric else None,
                subject=subject,
                explanation=explanation,
                value=metric.value if metric else None,
                display_value=_display(metric) if metric else None,
                unit=unit_of(metric.metric) if metric else None,
                numerator=metric.numerator if metric else None,
                denominator=metric.denominator if metric else None,
                reference_date=query.reference_date,
                reporting_interval=(
                    None if metric and metric.metric in _POINT_IN_TIME else interval
                ),
                applied_filters=AppliedFilters(
                    scope=query.scope,
                    business_unit=subject if is_unit else query.business_unit,
                    population=query.population,
                    employee_id=query.employee_id,
                ),
                comparison=comparison,
                contributing_records=contributing,
                evidence_references=references,
                data_limitations=list(limitations),
                recommended_actions=list(actions),
            )
        )

    def _cite(self, source: SourceReference) -> str:
        evidence = evidence_from(source, is_mock=self._is_mock)
        self.evidence[evidence.evidence_id] = evidence
        return evidence.evidence_id


def _display(metric: MetricValue) -> str:
    unit = unit_of(metric.metric)
    if unit is Unit.PERCENT:
        return format_percent(metric.value)
    if unit is Unit.HOURS:
        return format_hours(metric.value)
    return "N/A" if metric.value is None else str(round(metric.value))


def _fraction(metric: MetricValue) -> str:
    if unit_of(metric.metric) is not Unit.PERCENT or metric.numerator is None:
        return ""
    return f" ({round(metric.numerator)} of {round(metric.denominator)})"


def _compare(rate: MetricValue, total: MetricValue) -> Comparison | None:
    if rate.value is None or total.value is None:
        return None
    difference = rate.value - total.value
    sign = "+" if difference > 0 else ""
    return Comparison(
        compared_to="All business units in the selected data",
        value=total.value,
        difference=difference,
        display_difference=f"{sign}{format_percent(difference).rstrip('%')} percentage points",
    )


def _small_group(rate: MetricValue) -> list[str]:
    evaluated = round(rate.denominator or 0)
    if evaluated == 0 or evaluated >= SMALL_GROUP:
        return []
    return [f"Only {evaluated} employee(s) evaluated: one person changes the rate considerably"]


def _prioritize(findings: Sequence[AnalyticalFinding]) -> list[RecommendedAction]:
    """Compliance first, then performance, then data quality."""
    order = [F.COMPLIANCE_RISK, F.LOW_IMPLEMENTATION, F.PERFORMANCE_GAP, F.MISSING_DATA]
    pairs = [
        (finding, action)
        for kind in order
        for finding in findings
        if finding.finding_type is kind
        for action in finding.recommended_actions
    ]
    return [
        RecommendedAction(priority=i, action=action, evidence_ids=finding.evidence_references)
        for i, (finding, action) in enumerate(pairs, start=1)
    ]


def _describe(findings: Sequence[AnalyticalFinding], query: AnalyticsQuery) -> str:
    coverage = f"employee {query.employee_id}" if query.employee_id else f"scope {query.scope}"
    values = sum(f.finding_type in (F.KPI_VALUE, F.BUSINESS_UNIT_DIFFERENCE) for f in findings)
    return (
        f"{values} measured value(s) and {len(findings) - values} gap(s) or data limitation(s) "
        f"({coverage}, {query.start_date} to {query.end_date}, "
        f"reference date {query.reference_date})"
    )
