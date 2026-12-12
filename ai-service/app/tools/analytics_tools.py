"""Read-only analytics tools.

Like the compliance tools, they are selected in code. Every response must repeat the query,
contain the expected metrics and reconcile, or it is rejected.
"""

from collections.abc import Awaitable, Callable

from app.clients.backend_client import (
    BackendClient,
    BackendForbiddenError,
    BackendInvalidResponseError,
)
from app.core.agent_permissions import is_access_authorized
from app.schemas.agent import AgentType, UserContext
from app.schemas.analytics import (
    AnalyticsQuery,
    BusinessUnitCompliance,
    DataCoverage,
    KpiEvidence,
    KpiOverview,
    MetricName,
    MetricsResponse,
    MetricValue,
)

AnalyticsTool = Callable[
    [BackendClient, UserContext, AnalyticsQuery],
    Awaitable[MetricsResponse | BusinessUnitCompliance | DataCoverage],
]

M = MetricName

_REQUESTS = {M.TRAINING_REQUESTS, M.APPROVED_REQUESTS, M.PENDING_REQUESTS, M.REJECTED_REQUESTS}
_IMPLEMENTATION = {
    M.APPROVED_REQUESTS,
    M.IMPLEMENTED_TRAININGS,
    M.IMPLEMENTATION_RATE,
    M.APPROVED_WITHOUT_QUALIFYING_ACTIVITY,
    M.APPROVED_WITHOUT_LINKED_ACTIVITY,
}
_STATUS = {
    M.STATUS_COMPLETED,
    M.STATUS_NOT_COMPLETED,
    M.STATUS_IN_PROGRESS,
    M.STATUS_NOT_STARTED,
    M.INDIVIDUAL_PARTICIPATIONS,
}
_HOURS = {
    M.TOTAL_TRAINING_HOURS,
    M.AVERAGE_TRAINING_HOURS,
    M.ACTIVE_EMPLOYEES,
    M.EMPLOYEES_WITHOUT_ACTIVITY,
    M.RECORDS_MISSING_HOURS,
}
_PARTICIPATION = {M.DISTINCT_COURSES, M.INDIVIDUAL_PARTICIPATIONS, M.REPEATED_ATTEMPTS}
_COMPLIANCE = {
    M.EMPLOYEE_COMPLIANCE_RATE,
    M.TRAINING_COMPLIANCE_RATE,
    M.OBLIGATION_COMPLIANCE_RATE,
    M.UNRESOLVED_EMPLOYEES,
}


async def get_kpi_overview(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> KpiOverview:
    """Metrics, with the coverage and evidence that the backend included."""
    _authorize(context, query)
    response = await client.get_kpi_overview(context, query)
    required = _REQUESTS | _IMPLEMENTATION | _STATUS | _HOURS | _PARTICIPATION | _COMPLIANCE
    _checked_metrics(query, response, required)
    if response.coverage:
        _check_query(query, response.coverage.query)
    for evidence in response.evidence or []:
        rate = response.get(evidence.metric)
        _require(rate is not None, "The backend evidence does not match the metric")
        _check_evidence(query, evidence, rate)
    return response


async def get_training_requests_summary(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> MetricsResponse:
    _authorize(context, query)
    response = await client.get_training_requests_summary(context, query)
    return _checked_metrics(query, response, _REQUESTS)


async def get_implementation_rate(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> MetricsResponse:
    _authorize(context, query)
    response = await client.get_implementation_rate(context, query)
    return _checked_metrics(query, response, _IMPLEMENTATION)


async def get_training_status_distribution(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> MetricsResponse:
    _authorize(context, query)
    response = await client.get_training_status_distribution(context, query)
    return _checked_metrics(query, response, _STATUS)


async def get_training_hours(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> MetricsResponse:
    _authorize(context, query)
    response = await client.get_training_hours(context, query)
    return _checked_metrics(query, response, _HOURS)


async def get_training_participation(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> MetricsResponse:
    _authorize(context, query)
    response = await client.get_training_participation(context, query)
    return _checked_metrics(query, response, _PARTICIPATION)


async def get_compliance_metrics(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> MetricsResponse:
    _authorize(context, query)
    response = await client.get_compliance_metrics(context, query)
    return _checked_metrics(query, response, _COMPLIANCE)


async def get_compliance_by_business_unit(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> BusinessUnitCompliance:
    """The response schema checks that the business units add up to the total."""
    _authorize(context, query)
    response = await client.get_compliance_by_business_unit(context, query)
    _check_query(query, response.query)
    return response


async def get_kpi_evidence(
    client: BackendClient, context: UserContext, query: AnalyticsQuery, rate: MetricValue
) -> KpiEvidence:
    """Records behind a rate that was already retrieved."""
    _authorize(context, query)
    response = await client.get_kpi_evidence(context, query, rate.metric)
    _check_evidence(query, response, rate)
    return response


async def get_data_coverage(
    client: BackendClient, context: UserContext, query: AnalyticsQuery
) -> DataCoverage:
    _authorize(context, query)
    response = await client.get_data_coverage(context, query)
    _check_query(query, response.query)
    return response


def _authorize(context: UserContext, query: AnalyticsQuery) -> None:
    if not is_access_authorized(context.role, AgentType.ANALYTICS, query.scope):
        raise BackendForbiddenError("This data is outside the authorized scope")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise BackendInvalidResponseError(message)


def _check_query(query: AnalyticsQuery, answered: AnalyticsQuery) -> None:
    _require(answered == query, "The backend answered for another scope, interval or filter")


def _check_evidence(query: AnalyticsQuery, response: KpiEvidence, rate: MetricValue) -> None:
    _check_query(query, response.query)
    _require(
        response.metric is rate.metric
        and response.counted == rate.numerator
        and response.counted + response.not_counted == rate.denominator
        and len(response.records) <= response.counted + response.not_counted,
        "The backend evidence does not match the metric",
    )
    if query.employee_id is not None:
        _require(
            all(record.employee_id == query.employee_id for record in response.records),
            "The backend returned data outside the requested scope",
        )


def _checked_metrics(
    query: AnalyticsQuery, response: MetricsResponse, required: set[MetricName]
) -> MetricsResponse:
    _check_query(query, response.query)
    metrics = {m.metric: m for m in response.metrics}
    _require(required <= metrics.keys(), "The backend response lacks a metric")

    def value(name: MetricName) -> float:
        return metrics[name].value or 0

    checks = []
    if _REQUESTS <= required:
        # Other states may exist, so the known ones can add up to less than the total.
        known = value(M.APPROVED_REQUESTS) + value(M.PENDING_REQUESTS) + value(M.REJECTED_REQUESTS)
        checks.append(known <= value(M.TRAINING_REQUESTS))
    if _IMPLEMENTATION <= required:
        rate, gap = metrics[M.IMPLEMENTATION_RATE], value(M.APPROVED_WITHOUT_QUALIFYING_ACTIVITY)
        checks += [
            rate.numerator == value(M.IMPLEMENTED_TRAININGS),
            rate.denominator == value(M.APPROVED_REQUESTS),
            value(M.IMPLEMENTED_TRAININGS) + gap == value(M.APPROVED_REQUESTS),
            value(M.APPROVED_WITHOUT_LINKED_ACTIVITY) <= gap,
        ]
    if _STATUS <= required:
        statuses = sum(value(name) for name in _STATUS - {M.INDIVIDUAL_PARTICIPATIONS})
        checks.append(statuses == value(M.INDIVIDUAL_PARTICIPATIONS))
    if _HOURS <= required:
        average = metrics[M.AVERAGE_TRAINING_HOURS]
        checks += [
            average.numerator == metrics[M.TOTAL_TRAINING_HOURS].value,
            average.denominator == value(M.ACTIVE_EMPLOYEES),
            value(M.EMPLOYEES_WITHOUT_ACTIVITY) <= value(M.ACTIVE_EMPLOYEES),
        ]
    _require(all(checks), "The backend metrics do not reconcile")
    return response
