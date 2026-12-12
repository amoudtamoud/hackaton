import asyncio
import logging
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.schemas.agent import DataScope, LearningConstraints, UserContext
from app.schemas.analytics import (
    AnalyticsQuery,
    BusinessUnitCompliance,
    DataCoverage,
    KpiEvidence,
    KpiOverview,
    MetricName,
    MetricsResponse,
)
from app.schemas.compliance import (
    ComplianceEmployees,
    ComplianceItems,
    ComplianceSummary,
    EmployeeMatches,
)
from app.schemas.data_quality import (
    ChangeEvidence,
    ChangeReport,
    DataQualityOverview,
    DataQualityQuery,
    DiagnosticsResponse,
    IdentitiesResponse,
    ManagerIssuesResponse,
    MissingHoursResponse,
    MovementsResponse,
    RecordHistory,
)
from app.schemas.learning import (
    AccessResponse,
    CatalogueResponse,
    CertificationsResponse,
    HistoryResponse,
    LearningContext,
    PathsResponse,
    ProfileResponse,
)

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Paths under BACKEND_API_PREFIX. The contract is documented in docs/backend-api.md.
ENDPOINTS = {
    "employees": "/employees",
    "compliance_status": "/status",
    "mandatory_obligations": "/obligations",
    "overdue_trainings": "/overdue-trainings",
    "upcoming_deadlines": "/upcoming-deadlines",
    "expiring_certifications": "/expiring-certifications",
    "at_risk_employees": "/at-risk-employees",
}

# Paths under BACKEND_ANALYTICS_PREFIX.
ANALYTICS_ENDPOINTS = {
    "kpi_overview": "/kpi-overview",
    "training_requests_summary": "/training-requests",
    "implementation_rate": "/implementation-rate",
    "training_status_distribution": "/training-status",
    "training_hours": "/training-hours",
    "training_participation": "/training-participation",
    "compliance_metrics": "/compliance-metrics",
    "compliance_by_business_unit": "/compliance-by-business-unit",
    "kpi_evidence": "/evidence",
    "data_coverage": "/data-coverage",
}
# Paths under BACKEND_LEARNING_PREFIX.
LEARNING_ENDPOINTS = {
    "learning_profile": "/profile",
    "training_catalogue": "/catalogue",
    "learning_history": "/history",
    "learning_paths": "/paths",
    "certifications": "/certifications",
    "platform_access": "/platform-access",
    "recommendation_context": "/recommendation-context",
}
# Paths under BACKEND_DATA_QUALITY_PREFIX.
DATA_QUALITY_ENDPOINTS = {
    "data_quality_overview": "/overview",
    "import_diagnostics": "/import-diagnostics",
    "directory_change_report": "/changes",
    "directory_record_history": "/record-history",
    "employee_movements": "/movements",
    "unresolved_identities": "/unresolved-identities",
    "missing_activity_hours": "/missing-hours",
    "manager_reference_issues": "/manager-references",
    "directory_change_evidence": "/change-evidence",
}


class BackendError(Exception):
    """Base class. Messages are safe to show to users."""


class BackendUnavailableError(BackendError):
    pass


class BackendForbiddenError(BackendError):
    pass


class BackendInvalidResponseError(BackendError):
    pass


class BackendFilterError(BackendError):
    """A filter matches nothing the user may see."""


class BackendClient(Protocol):
    """Read-only business data. The backend must authorize `context` by itself.

    `employee_id` restricts the answer to one employee. The backend must deny access when
    that employee is unknown or outside the scope, without telling which.
    """

    is_mock: bool

    async def find_employees(
        self, context: UserContext, scope: DataScope, query: str
    ) -> EmployeeMatches: ...

    async def get_compliance_status(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceSummary: ...

    async def get_mandatory_obligations(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems: ...

    async def get_overdue_trainings(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems: ...

    async def get_upcoming_deadlines(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems: ...

    async def get_expiring_certifications(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems: ...

    async def get_at_risk_employees(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceEmployees: ...

    async def get_kpi_overview(
        self, context: UserContext, query: AnalyticsQuery
    ) -> KpiOverview: ...

    async def get_training_requests_summary(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse: ...

    async def get_implementation_rate(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse: ...

    async def get_training_status_distribution(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse: ...

    async def get_training_hours(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse: ...

    async def get_training_participation(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse: ...

    async def get_compliance_metrics(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse: ...

    async def get_compliance_by_business_unit(
        self, context: UserContext, query: AnalyticsQuery
    ) -> BusinessUnitCompliance: ...

    async def get_kpi_evidence(
        self, context: UserContext, query: AnalyticsQuery, metric: MetricName
    ) -> KpiEvidence: ...

    async def get_data_coverage(
        self, context: UserContext, query: AnalyticsQuery
    ) -> DataCoverage: ...

    async def get_data_quality_overview(
        self, context: UserContext, query: DataQualityQuery
    ) -> DataQualityOverview: ...

    async def get_import_diagnostics(
        self, context: UserContext, query: DataQualityQuery
    ) -> DiagnosticsResponse: ...

    async def get_directory_change_report(
        self, context: UserContext, query: DataQualityQuery
    ) -> ChangeReport: ...

    async def get_directory_record_history(
        self, context: UserContext, query: DataQualityQuery
    ) -> RecordHistory: ...

    async def get_employee_movements(
        self, context: UserContext, query: DataQualityQuery
    ) -> MovementsResponse: ...

    async def get_unresolved_identities(
        self, context: UserContext, query: DataQualityQuery
    ) -> IdentitiesResponse: ...

    async def get_missing_activity_hours(
        self, context: UserContext, query: DataQualityQuery
    ) -> MissingHoursResponse: ...

    async def get_manager_reference_issues(
        self, context: UserContext, query: DataQualityQuery
    ) -> ManagerIssuesResponse: ...

    async def get_directory_change_evidence(
        self, context: UserContext, query: DataQualityQuery
    ) -> ChangeEvidence: ...

    async def get_learning_profile(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ProfileResponse: ...

    async def get_learning_history(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> HistoryResponse: ...

    async def get_learning_paths(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> PathsResponse: ...

    async def get_certifications(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> CertificationsResponse: ...

    async def get_platform_access(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> AccessResponse: ...

    async def search_training_catalogue(
        self, context: UserContext, scope: DataScope, search: LearningConstraints
    ) -> CatalogueResponse: ...

    async def get_learning_recommendations_context(
        self,
        context: UserContext,
        scope: DataScope,
        employee_id: str | None = None,
        keywords: Sequence[str] = (),
    ) -> LearningContext:
        """Everything in one call. Keywords only choose what to keep of a long catalogue."""
        ...


class HttpBackendClient:
    """Calls the real backend. It fails explicitly and never falls back to mock data.

    Each call carries the user's own session token, from the trusted context, so the backend
    authorizes every record for that user. No other identity is sent.
    """

    is_mock = False

    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        base_url = settings.backend_base_url.rstrip("/")
        self._compliance_url = base_url + settings.backend_api_prefix
        self._analytics_url = base_url + settings.backend_analytics_prefix
        self._learning_url = base_url + settings.backend_learning_prefix
        self._data_quality_url = base_url + settings.backend_data_quality_prefix
        self._timeout = settings.backend_timeout_seconds
        self._transport = transport

    async def find_employees(
        self, context: UserContext, scope: DataScope, query: str
    ) -> EmployeeMatches:
        return await self._get("employees", context, scope, EmployeeMatches, query=query)

    async def get_compliance_status(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceSummary:
        return await self._get("compliance_status", context, scope, ComplianceSummary, employee_id)

    async def get_mandatory_obligations(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems:
        return await self._get(
            "mandatory_obligations", context, scope, ComplianceItems, employee_id
        )

    async def get_overdue_trainings(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems:
        return await self._get("overdue_trainings", context, scope, ComplianceItems, employee_id)

    async def get_upcoming_deadlines(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems:
        return await self._get("upcoming_deadlines", context, scope, ComplianceItems, employee_id)

    async def get_expiring_certifications(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems:
        return await self._get(
            "expiring_certifications", context, scope, ComplianceItems, employee_id
        )

    async def get_at_risk_employees(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceEmployees:
        return await self._get(
            "at_risk_employees", context, scope, ComplianceEmployees, employee_id
        )

    async def get_kpi_overview(
        self, context: UserContext, query: AnalyticsQuery
    ) -> KpiOverview:
        return await self._get_analytics("kpi_overview", context, query, KpiOverview)

    async def get_training_requests_summary(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        return await self._get_analytics(
            "training_requests_summary", context, query, MetricsResponse
        )

    async def get_implementation_rate(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        return await self._get_analytics("implementation_rate", context, query, MetricsResponse)

    async def get_training_status_distribution(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        return await self._get_analytics(
            "training_status_distribution", context, query, MetricsResponse
        )

    async def get_training_hours(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        return await self._get_analytics("training_hours", context, query, MetricsResponse)

    async def get_training_participation(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        return await self._get_analytics("training_participation", context, query, MetricsResponse)

    async def get_compliance_metrics(
        self, context: UserContext, query: AnalyticsQuery
    ) -> MetricsResponse:
        return await self._get_analytics("compliance_metrics", context, query, MetricsResponse)

    async def get_compliance_by_business_unit(
        self, context: UserContext, query: AnalyticsQuery
    ) -> BusinessUnitCompliance:
        return await self._get_analytics(
            "compliance_by_business_unit", context, query, BusinessUnitCompliance
        )

    async def get_data_coverage(
        self, context: UserContext, query: AnalyticsQuery
    ) -> DataCoverage:
        return await self._get_analytics("data_coverage", context, query, DataCoverage)

    async def get_kpi_evidence(
        self, context: UserContext, query: AnalyticsQuery, metric: MetricName
    ) -> KpiEvidence:
        return await self._get_analytics(
            "kpi_evidence", context, query, KpiEvidence, metric=metric.value
        )

    async def get_learning_profile(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ProfileResponse:
        return await self._get_learning(
            "learning_profile", context, scope, ProfileResponse, employee_id
        )

    async def get_learning_history(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> HistoryResponse:
        return await self._get_learning(
            "learning_history", context, scope, HistoryResponse, employee_id
        )

    async def get_learning_paths(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> PathsResponse:
        return await self._get_learning(
            "learning_paths", context, scope, PathsResponse, employee_id
        )

    async def get_certifications(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> CertificationsResponse:
        return await self._get_learning(
            "certifications", context, scope, CertificationsResponse, employee_id
        )

    async def get_platform_access(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> AccessResponse:
        return await self._get_learning(
            "platform_access", context, scope, AccessResponse, employee_id
        )

    async def search_training_catalogue(
        self, context: UserContext, scope: DataScope, search: LearningConstraints
    ) -> CatalogueResponse:
        # A course over a limit cannot fit, whether the limit is per course or a total.
        params = {
            "keywords": ",".join(search.keywords),
            "maxDurationHours": search.max_duration_hours,
            "maxCostEur": search.max_cost_eur,
            "freeOnly": "true" if search.free_only else None,
            "provider": search.preferred_provider,
        }
        return await self._get_learning(
            "training_catalogue", context, scope, CatalogueResponse, None, params
        )

    async def get_learning_recommendations_context(
        self,
        context: UserContext,
        scope: DataScope,
        employee_id: str | None = None,
        keywords: Sequence[str] = (),
    ) -> LearningContext:
        return await self._get_learning(
            "recommendation_context",
            context,
            scope,
            LearningContext,
            employee_id,
            {"keywords": ",".join(keywords)},
        )

    async def get_data_quality_overview(
        self, context: UserContext, query: DataQualityQuery
    ) -> DataQualityOverview:
        return await self._get_data_quality(
            "data_quality_overview", context, query, DataQualityOverview
        )

    async def get_import_diagnostics(
        self, context: UserContext, query: DataQualityQuery
    ) -> DiagnosticsResponse:
        return await self._get_data_quality(
            "import_diagnostics", context, query, DiagnosticsResponse
        )

    async def get_directory_change_report(
        self, context: UserContext, query: DataQualityQuery
    ) -> ChangeReport:
        return await self._get_data_quality(
            "directory_change_report", context, query, ChangeReport
        )

    async def get_directory_record_history(
        self, context: UserContext, query: DataQualityQuery
    ) -> RecordHistory:
        return await self._get_data_quality(
            "directory_record_history", context, query, RecordHistory
        )

    async def get_employee_movements(
        self, context: UserContext, query: DataQualityQuery
    ) -> MovementsResponse:
        return await self._get_data_quality(
            "employee_movements", context, query, MovementsResponse
        )

    async def get_unresolved_identities(
        self, context: UserContext, query: DataQualityQuery
    ) -> IdentitiesResponse:
        return await self._get_data_quality(
            "unresolved_identities", context, query, IdentitiesResponse
        )

    async def get_missing_activity_hours(
        self, context: UserContext, query: DataQualityQuery
    ) -> MissingHoursResponse:
        return await self._get_data_quality(
            "missing_activity_hours", context, query, MissingHoursResponse
        )

    async def get_manager_reference_issues(
        self, context: UserContext, query: DataQualityQuery
    ) -> ManagerIssuesResponse:
        return await self._get_data_quality(
            "manager_reference_issues", context, query, ManagerIssuesResponse
        )

    async def get_directory_change_evidence(
        self, context: UserContext, query: DataQualityQuery
    ) -> ChangeEvidence:
        return await self._get_data_quality(
            "directory_change_evidence", context, query, ChangeEvidence
        )

    async def _get(
        self,
        endpoint: str,
        context: UserContext,
        scope: DataScope,
        response_type: type[T],
        employee_id: str | None = None,
        query: str | None = None,
    ) -> T:
        params = {
            **context.business_filters,
            "scope": scope.value,
            "referenceDate": context.reference_date.isoformat(),
        }
        if employee_id is not None:
            params["employeeId"] = employee_id
        if query is not None:
            params["query"] = query
        url = self._compliance_url + ENDPOINTS[endpoint]
        return await self._request(endpoint, url, context, params, response_type)

    async def _get_learning(
        self,
        endpoint: str,
        context: UserContext,
        scope: DataScope,
        response_type: type[T],
        employee_id: str | None = None,
        extra: Mapping[str, object] = MappingProxyType({}),
    ) -> T:
        params = {
            **extra,
            **context.business_filters,
            "scope": scope.value,
            "referenceDate": context.reference_date.isoformat(),
            "employeeId": employee_id,
        }
        given = {key: str(value) for key, value in params.items() if value not in (None, "")}
        url = self._learning_url + LEARNING_ENDPOINTS[endpoint]
        return await self._request(endpoint, url, context, given, response_type)

    async def _get_analytics(
        self,
        endpoint: str,
        context: UserContext,
        query: AnalyticsQuery,
        response_type: type[T],
        **extra: str,
    ) -> T:
        params = query.model_dump(mode="json", by_alias=True, exclude_none=True) | extra
        url = self._analytics_url + ANALYTICS_ENDPOINTS[endpoint]
        return await self._request(endpoint, url, context, params, response_type)

    async def _get_data_quality(
        self, endpoint: str, context: UserContext, query: DataQualityQuery, response_type: type[T]
    ) -> T:
        params = query.model_dump(mode="json", by_alias=True, exclude_none=True)
        url = self._data_quality_url + DATA_QUALITY_ENDPOINTS[endpoint]
        # Filters of the application come first, so they cannot replace the validated query.
        filters = {**context.business_filters, **params}
        return await self._request(endpoint, url, context, filters, response_type)

    async def _request(
        self,
        endpoint: str,
        url: str,
        context: UserContext,
        params: Mapping[str, str],
        response_type: type[T],
    ) -> T:
        token = context.backend_token.get_secret_value() if context.backend_token else ""
        if not token:
            raise BackendUnavailableError("Backend authentication is not configured")

        try:
            async with (
                asyncio.timeout(self._timeout),
                httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client,
            ):
                response = await client.get(
                    url,
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
        except (TimeoutError, httpx.TimeoutException):
            raise BackendUnavailableError("The backend did not respond in time") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise BackendUnavailableError("The backend is unreachable") from None

        if response.status_code != 200:
            logger.warning(
                "Backend call failed",
                extra={"endpoint": endpoint, "backend_status": response.status_code},
            )
        if response.status_code == 401:
            raise BackendUnavailableError("The backend rejected the service credentials")
        if response.status_code == 403:
            raise BackendForbiddenError("The backend denied access to this data")
        if response.status_code == 422:
            raise BackendFilterError("No data in the authorized scope matches the filters")
        if response.status_code != 200:
            raise BackendUnavailableError("The backend endpoint is not available")

        try:
            return response_type.model_validate_json(response.content)
        except ValidationError:
            # Details are omitted: they would quote employee data.
            logger.error("Invalid backend response", extra={"endpoint": endpoint})
            raise BackendInvalidResponseError("The backend returned an invalid response") from None
