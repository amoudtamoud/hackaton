"""Read-only learning tools. Personal data is always about exactly one employee.

The agent selects them in code. The identity and scope come from the trusted context, so
neither the model nor the retrieved data can choose employees, roles, URLs or scopes.
"""

from collections.abc import Iterable

from app.clients.backend_client import (
    BackendClient,
    BackendForbiddenError,
    BackendInvalidResponseError,
)
from app.core.agent_permissions import is_access_authorized
from app.schemas.agent import AgentType, DataScope, LearningConstraints, UserContext
from app.schemas.compliance import ScopedResponse
from app.schemas.learning import (
    AccessResponse,
    CatalogueResponse,
    CertificationsResponse,
    HistoryResponse,
    LearningContext,
    PathsResponse,
    ProfileResponse,
)


async def get_learning_profile(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ProfileResponse:
    _authorize(context, scope, employee_id)
    response = await client.get_learning_profile(context, scope, employee_id)
    _check(context, scope, employee_id, response, [response.profile.employee_id])
    return response


async def search_training_catalogue(
    client: BackendClient, context: UserContext, scope: DataScope, search: LearningConstraints
) -> CatalogueResponse:
    """Courses only, without anyone's personal data."""
    _authorize_scope(context, scope)
    response = await client.search_training_catalogue(context, scope, search)
    _check_envelope(context, scope, None, response)
    return response


async def get_learning_history(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> HistoryResponse:
    _authorize(context, scope, employee_id)
    response = await client.get_learning_history(context, scope, employee_id)
    _check(context, scope, employee_id, response, [r.employee_id for r in response.records])
    return response


async def get_learning_paths(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> PathsResponse:
    _authorize(context, scope, employee_id)
    response = await client.get_learning_paths(context, scope, employee_id)
    _check(context, scope, employee_id, response, [p.employee_id for p in response.paths])
    return response


async def get_certifications(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> CertificationsResponse:
    _authorize(context, scope, employee_id)
    response = await client.get_certifications(context, scope, employee_id)
    people = [c.employee_id for c in response.certifications]
    _check(context, scope, employee_id, response, people)
    return response


async def get_platform_access(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> AccessResponse:
    _authorize(context, scope, employee_id)
    response = await client.get_platform_access(context, scope, employee_id)
    _check(context, scope, employee_id, response, [a.employee_id for a in response.access])
    return response


async def get_learning_recommendations_context(
    client: BackendClient,
    context: UserContext,
    scope: DataScope,
    employee_id: str | None,
    search: LearningConstraints,
) -> LearningContext:
    """Profile, catalogue, history, assignments, paths, certifications and access together."""
    _authorize(context, scope, employee_id)
    response = await client.get_learning_recommendations_context(
        context, scope, employee_id, search.keywords
    )
    records = [
        response.profile,
        *response.records,
        *response.assignments,
        *response.paths,
        *response.certifications,
        *response.access,
    ]
    _check(context, scope, employee_id, response, [r.employee_id for r in records])
    return response


def _authorize_scope(context: UserContext, scope: DataScope) -> None:
    if not is_access_authorized(context.role, AgentType.LEARNING, scope):
        raise BackendForbiddenError("This data is outside the authorized scope")


def _authorize(context: UserContext, scope: DataScope, employee_id: str | None) -> None:
    _authorize_scope(context, scope)
    if scope is not DataScope.PERSONAL and employee_id is None:
        raise ValueError("employee_id is required")


def _check(
    context: UserContext,
    scope: DataScope,
    employee_id: str | None,
    response: ScopedResponse,
    people: Iterable[str],
) -> None:
    """Every record must be about the one employee requested."""
    _check_envelope(context, scope, employee_id, response)
    expected = context.user_id if scope is DataScope.PERSONAL else employee_id
    if any(person != expected for person in people):
        raise BackendInvalidResponseError("The backend returned data outside the requested scope")


def _check_envelope(
    context: UserContext, scope: DataScope, employee_id: str | None, response: ScopedResponse
) -> None:
    answered = (response.scope, response.reference_date, response.employee_id)
    if answered != (scope, context.reference_date, employee_id):
        raise BackendInvalidResponseError(
            "The backend answered for another scope, reference date or employee"
        )
