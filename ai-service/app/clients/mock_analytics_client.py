"""Synthetic analytics for development. The production calculations belong to the backend."""

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from math import fsum
from pathlib import Path
from typing import Any

from app.clients.backend_client import BackendFilterError
from app.clients.mock_backend_client import FIXTURE_FILE, Employee, MockBackendClient
from app.core.text import normalize_text
from app.schemas.agent import AgentType, Population, UserContext
from app.schemas.analytics import (
    UNKNOWN_BUSINESS_UNIT,
    AnalyticsQuery,
    BusinessUnitCompliance,
    BusinessUnitRow,
    Contribution,
    DataCoverage,
    KpiEvidence,
    KpiOverview,
    KpiRecord,
    MetricName,
    MetricsResponse,
    MetricValue,
    ProviderCoverage,
)
from app.schemas.compliance import (
    ComplianceStatus,
    EvidenceType,
    ObligationKind,
    SourceReference,
    compliance_rate_of,
)

ANALYTICS_FIXTURE_FILE = FIXTURE_FILE.with_name("analytics.json")
EVIDENCE_LIMIT = 20

# From best to worst, to keep one status per participation.
_STATUS_ORDER = [
    MetricName.STATUS_COMPLETED,
    MetricName.STATUS_IN_PROGRESS,
    MetricName.STATUS_NOT_COMPLETED,
    MetricName.STATUS_NOT_STARTED,
]
_COUNTED = (ComplianceStatus.COMPLIANT, ComplianceStatus.AT_RISK)
_EVALUATED = (*_COUNTED, ComplianceStatus.NON_COMPLIANT)


@dataclass(frozen=True)
class Activity:
    """Provider record in a common form. Hours stay None when they were not observed."""

    provider: str
    employee_id: str
    content_id: str
    activity_date: date | None
    hours: float | None
    progress: float | None
    completed: bool
    ended_without_completion: bool
    request_id: str | None

    @property
    def is_positive(self) -> bool:
        return self.completed or (self.progress or 0) > 0 or (self.hours or 0) > 0

    @property
    def status(self) -> MetricName:
        if self.completed:
            return MetricName.STATUS_COMPLETED
        if self.ended_without_completion:
            return MetricName.STATUS_NOT_COMPLETED
        return MetricName.STATUS_IN_PROGRESS if self.is_positive else MetricName.STATUS_NOT_STARTED


def normalize_activity(raw: dict[str, Any]) -> Activity:
    """Apply each provider's rules for observed hours and activity date."""
    provider = raw["provider"]
    progress, completed = raw.get("progress"), raw.get("completed", False)
    if provider == "IFCAM":
        minutes = raw["spent_minutes"]
        hours = None if minutes is None else minutes / 60
        day = raw["last_access"] or raw["completed_on"] or raw["registered_on"]
    elif provider == "LINKEDIN":
        hours = _parse_hours(raw["viewed_hours"])
        day = raw["last_viewed"] or raw["completed_on"] or raw["started_on"]
    elif provider == "PLURALSIGHT":
        # content_duration is an estimate, so it never stands in for observed hours.
        hours = raw["total_hours"]
        day = raw["last_view_date"]
        progress = raw["completion_percentage"]
        completed = progress is not None and progress >= 1
    elif provider == "SUPPLEMENTARY":
        hours, day = raw["hours"], raw["activity_date"]
    else:
        raise ValueError("unknown provider")
    return Activity(
        provider=provider,
        employee_id=raw["employee_id"],
        content_id=raw["content_id"],
        activity_date=date.fromisoformat(day) if day else None,
        hours=hours,
        progress=progress,
        completed=completed,
        ended_without_completion=raw.get("ended_without_completion", False),
        request_id=raw.get("request_id"),
    )


def _parse_hours(text: str | None) -> float | None:
    """Decimal hours or HH:MM:SS."""
    if text is None or not text.strip():
        return None
    if ":" not in text:
        return float(text)
    hours, minutes, seconds = (int(part) for part in text.split(":"))
    return hours + minutes / 60 + seconds / 3600


class MockAnalyticsClient(MockBackendClient):
    """Compliance mock plus analytics, both about the same synthetic employees."""

    def __init__(
        self,
        compliance_file: Path = FIXTURE_FILE,
        analytics_file: Path = ANALYTICS_FIXTURE_FILE,
    ) -> None:
        super().__init__(compliance_file)
        data = json.loads(analytics_file.read_text(encoding="utf-8"))
        self._analytics_source = analytics_file.name
        self._external = set(data["external_employee_ids"])
        self._coverage = data["coverage"]
        # One entry per RequestID, even if a source repeats it.
        self._requests = list({r["request_id"]: r for r in data["requests"]}.values())
        self._activities = [normalize_activity(raw) for raw in data["activities"]]

    async def get_kpi_overview(
        self, context: UserContext, query: AnalyticsQuery
    ) -> KpiOverview:
        parts = [
            await self.get_training_requests_summary(context, query),
            await self.get_implementation_rate(context, query),
            await self.get_training_status_distribution(context, query),
            await self.get_training_hours(context, query),
            await self.get_training_participation(context, query),
            await self.get_compliance_metrics(context, query),
        ]
        metrics = {m.metric: m for part in parts for m in part.metrics}
        return KpiOverview(
            query=query,
            metrics=list(metrics.values()),
            coverage=await self.get_data_coverage(context, query),
            evidence=[
                await self.get_kpi_evidence(context, query, metric)
                for metric in (MetricName.IMPLEMENTATION_RATE, MetricName.EMPLOYEE_COMPLIANCE_RATE)
            ],
        )

    async def get_training_requests_summary(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        states = Counter(r["state"] for r in self._selected_requests(context, query))
        return self._metrics(
            query,
            {
                MetricName.TRAINING_REQUESTS: states.total(),
                MetricName.APPROVED_REQUESTS: states["APPROVED"],
                MetricName.PENDING_REQUESTS: states["PENDING"],
                MetricName.REJECTED_REQUESTS: states["REJECTED"],
            },
        )

    async def get_implementation_rate(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        approved, implemented, linked = self._implementation(context, query)
        count = len(approved)
        rate = 100 * len(implemented) / count if count else None
        return self._metrics(
            query,
            {
                MetricName.APPROVED_REQUESTS: count,
                MetricName.IMPLEMENTED_TRAININGS: len(implemented),
                MetricName.APPROVED_WITHOUT_QUALIFYING_ACTIVITY: count - len(implemented),
                MetricName.APPROVED_WITHOUT_LINKED_ACTIVITY: count - len(linked),
            },
            {MetricName.IMPLEMENTATION_RATE: (rate, len(implemented), count)},
        )

    async def get_training_status_distribution(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        best: dict[tuple[str, str, str], MetricName] = {}
        for activity in self._eligible(context, query):
            key = (activity.employee_id, activity.provider, activity.content_id)
            best[key] = min(
                best.get(key, activity.status), activity.status, key=_STATUS_ORDER.index
            )
        counts = Counter(best.values())
        metrics = {status: counts[status] for status in _STATUS_ORDER}
        return self._metrics(query, metrics | {MetricName.INDIVIDUAL_PARTICIPATIONS: len(best)})

    async def get_training_hours(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        headcount = len(self._employees(context, query))
        eligible = self._eligible(context, query)
        known = [a.hours for a in eligible if a.hours is not None]
        # Activity without any observation gives an unknown total, not zero hours.
        total = fsum(known) if known or not eligible else None
        average = total / headcount if headcount and total is not None else None
        return self._metrics(
            query,
            {
                MetricName.TOTAL_TRAINING_HOURS: total,
                MetricName.ACTIVE_EMPLOYEES: headcount,
                MetricName.EMPLOYEES_WITHOUT_ACTIVITY: headcount
                - len({a.employee_id for a in eligible}),
                MetricName.RECORDS_MISSING_HOURS: len(eligible) - len(known),
            },
            {MetricName.AVERAGE_TRAINING_HOURS: (average, total, headcount)},
        )

    async def get_training_participation(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        eligible = self._eligible(context, query)
        courses = {(a.provider, a.content_id) for a in eligible}
        participations = {(a.employee_id, a.provider, a.content_id) for a in eligible}
        return self._metrics(
            query,
            {
                MetricName.DISTINCT_COURSES: len(courses),
                MetricName.INDIVIDUAL_PARTICIPATIONS: len(participations),
                MetricName.REPEATED_ATTEMPTS: len(eligible) - len(participations),
            },
        )

    async def get_compliance_metrics(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        employees = self._employees(context, query)
        items = [i for e in employees for i in e.items if i.mandatory]
        trainings = [i for i in items if i.kind is ObligationKind.TRAINING]
        unresolved = sum(e.status is ComplianceStatus.UNRESOLVED for e in employees)
        return self._metrics(
            query,
            {MetricName.UNRESOLVED_EMPLOYEES: unresolved},
            {
                MetricName.EMPLOYEE_COMPLIANCE_RATE: _compliance(e.status for e in employees),
                MetricName.TRAINING_COMPLIANCE_RATE: _compliance(i.status for i in trainings),
                MetricName.OBLIGATION_COMPLIANCE_RATE: _compliance(i.status for i in items),
            },
        )

    async def get_compliance_by_business_unit(
        self, context: UserContext, query: AnalyticsQuery
    ) -> BusinessUnitCompliance:
        employees = self._employees(context, query)
        groups: dict[str, list[Employee]] = {}
        for employee in employees:
            unit = employee.business_unit or UNKNOWN_BUSINESS_UNIT
            groups.setdefault(unit, []).append(employee)
        return BusinessUnitCompliance(
            query=query,
            active_headcount=len(employees),
            total=self._ratio(
                MetricName.EMPLOYEE_COMPLIANCE_RATE, _compliance(e.status for e in employees)
            ),
            business_units=[
                BusinessUnitRow(
                    business_unit=unit,
                    active_headcount=len(members),
                    unresolved=sum(m.status is ComplianceStatus.UNRESOLVED for m in members),
                    compliance=self._ratio(
                        MetricName.EMPLOYEE_COMPLIANCE_RATE,
                        _compliance(m.status for m in members),
                        f"-BU-{index}",
                    ),
                )
                for index, (unit, members) in enumerate(sorted(groups.items()), start=1)
            ],
        )

    async def get_kpi_evidence(
        self, context: UserContext, query: AnalyticsQuery, metric: MetricName
    ) -> KpiEvidence:
        if metric is MetricName.IMPLEMENTATION_RATE:
            approved, implemented, _ = self._implementation(context, query)
            rows = [
                (r["request_id"] in implemented, r["employee_id"], r["source"]) for r in approved
            ]
        elif metric is MetricName.EMPLOYEE_COMPLIANCE_RATE:
            rows = [
                (e.status in _COUNTED, e.employee_id, e.source)
                for e in self._employees(context, query)
                if e.status in _EVALUATED
            ]
        else:
            raise BackendFilterError("No evidence is available for this metric")
        rows.sort(key=lambda row: row[0])
        counted = sum(row[0] for row in rows)
        return KpiEvidence(
            query=query,
            metric=metric,
            counted=counted,
            not_counted=len(rows) - counted,
            records=[
                KpiRecord(
                    contribution=Contribution.COUNTED if hit else Contribution.NOT_COUNTED,
                    employee_id=employee_id,
                    source=source,
                )
                for hit, employee_id, source in rows[:EVIDENCE_LIMIT]
            ],
        )

    async def get_data_coverage(
        self, context: UserContext, query: AnalyticsQuery
    ) -> DataCoverage:
        ids = {e.employee_id for e in self._employees(context, query)}
        missing_hours = Counter(
            a.provider for a in self._eligible(context, query) if a.hours is None
        )
        undated = Counter(
            a.provider
            for a in self._activities
            if a.activity_date is None and a.employee_id in ids
        )
        return DataCoverage(
            query=query,
            providers=[
                ProviderCoverage(
                    provider=row["provider"],
                    covered_from=row["covered_from"],
                    covered_to=row["covered_to"],
                    records_missing_hours=missing_hours[row["provider"]],
                    records_without_date=undated[row["provider"]],
                    source=SourceReference(
                        file=row["file"],
                        record_id=f"MOCK-COVERAGE-{row['provider']}",
                        type=EvidenceType.CALCULATION,
                    ),
                )
                for row in self._coverage
            ],
        )

    def _employees(self, context: UserContext, query: AnalyticsQuery) -> list[Employee]:
        """Active employees of the authorized scope, narrowed by the filters."""
        employees = self._authorized_employees(
            context, query.scope, query.employee_id, AgentType.ANALYTICS
        )
        if query.business_unit is not None:
            wanted = normalize_text(query.business_unit)
            employees = [
                e
                for e in employees
                if normalize_text(e.business_unit or UNKNOWN_BUSINESS_UNIT) == wanted
            ]
            if not employees:
                # The same answer for unknown and unauthorized business units.
                raise BackendFilterError("No data in the authorized scope matches the filters")
        if query.population is not None:
            external = query.population is Population.EXTERNAL
            employees = [e for e in employees if (e.employee_id in self._external) is external]
        return employees

    def _eligible(self, context: UserContext, query: AnalyticsQuery) -> list[Activity]:
        """Dated activity of active employees; both ends of the interval are included."""
        ids = {e.employee_id for e in self._employees(context, query)}
        return [
            a
            for a in self._activities
            if a.employee_id in ids
            and a.activity_date is not None
            and query.start_date <= a.activity_date <= query.end_date
        ]

    def _selected_requests(
        self, context: UserContext, query: AnalyticsQuery
    ) -> list[dict[str, Any]]:
        ids = {e.employee_id for e in self._employees(context, query)}
        return [
            r
            for r in self._requests
            if r["employee_id"] in ids
            and query.start_date <= date.fromisoformat(r["created_on"]) <= query.end_date
        ]

    def _implementation(
        self, context: UserContext, query: AnalyticsQuery
    ) -> tuple[list[dict[str, Any]], set[str], set[str]]:
        """Approved requests, then the identifiers of the implemented and of the linked ones."""
        approved = [
            r for r in self._selected_requests(context, query) if r["state"] == "APPROVED"
        ]
        ids = {r["request_id"] for r in approved}
        linked = [a for a in self._activities if a.request_id in ids]
        implemented = {a.request_id for a in linked if a.is_positive}
        return approved, implemented, {a.request_id for a in linked}

    def _metrics(
        self,
        query: AnalyticsQuery,
        values: dict[MetricName, float | None],
        ratios: dict[MetricName, tuple[float | None, float | None, float]] = {},
    ) -> MetricsResponse:
        metrics = [
            MetricValue(metric=name, value=value, source=self._source(name))
            for name, value in values.items()
        ]
        metrics += [self._ratio(name, ratio) for name, ratio in ratios.items()]
        return MetricsResponse(query=query, metrics=metrics)

    def _ratio(
        self, name: MetricName, ratio: tuple[float | None, float | None, float], suffix: str = ""
    ) -> MetricValue:
        value, numerator, denominator = ratio
        return MetricValue(
            metric=name,
            value=value,
            numerator=numerator,
            denominator=denominator,
            source=self._source(name, suffix),
        )

    def _source(self, name: MetricName, suffix: str = "") -> SourceReference:
        return SourceReference(
            file=self._analytics_source,
            record_id=f"MOCK-{name}{suffix}",
            type=EvidenceType.CALCULATION,
        )


def _compliance(statuses: Iterable[ComplianceStatus]) -> tuple[float | None, int, int]:
    """Rate, numerator and denominator."""
    counts = Counter(statuses)
    compliant, at_risk = counts[ComplianceStatus.COMPLIANT], counts[ComplianceStatus.AT_RISK]
    non_compliant = counts[ComplianceStatus.NON_COMPLIANT]
    return (
        compliance_rate_of(compliant, at_risk, non_compliant),
        compliant + at_risk,
        compliant + at_risk + non_compliant,
    )
