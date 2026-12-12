"""Read-only data quality tools, restricted to the training department.

The agent selects them in code, and each one checks the permission again before it calls the
backend. Imported values are returned as data and never interpreted.
"""

from collections.abc import Awaitable, Callable, Iterable
from typing import TypeVar

from app.clients.backend_client import (
    BackendClient,
    BackendForbiddenError,
    BackendInvalidResponseError,
)
from app.core.agent_permissions import is_access_authorized
from app.schemas.agent import AgentType, UserContext
from app.schemas.data_quality import (
    ChangeEvidence,
    ChangeReport,
    DataQualityOverview,
    DataQualityQuery,
    DataQualityResponse,
    DiagnosticsResponse,
    IdentitiesResponse,
    ManagerIssuesResponse,
    MissingHoursResponse,
    MovementsResponse,
    RecordHistory,
)

DataQualityTool = Callable[
    [BackendClient, UserContext, DataQualityQuery], Awaitable[DataQualityResponse]
]
T = TypeVar("T", bound=DataQualityResponse)


async def get_data_quality_overview(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> DataQualityOverview:
    """Changes, movements and every kind of exception in one call."""
    _authorize(context, query)
    response = _checked(query, await client.get_data_quality_overview(context, query))
    _check_people(
        query,
        (
            record.employee_id
            for record in [
                *response.changes,
                *response.movements,
                *response.manager_issues,
                *response.diagnostics,
            ]
        ),
    )
    _check_links(response)
    return response


async def get_import_diagnostics(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> DiagnosticsResponse:
    _authorize(context, query)
    response = _checked(query, await client.get_import_diagnostics(context, query))
    _check_people(query, (d.employee_id for d in response.diagnostics))
    return response


async def get_directory_change_report(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> ChangeReport:
    _authorize(context, query)
    response = _checked(query, await client.get_directory_change_report(context, query))
    _check_people(query, (c.employee_id for c in response.changes))
    return response


async def get_directory_record_history(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> RecordHistory:
    """History of the one directory record or employee in the query."""
    if not (query.external_id or query.employee_id):
        raise ValueError("a directory record is required")
    _authorize(context, query)
    response = _checked(query, await client.get_directory_record_history(context, query))
    _check_people(query, [response.employee_id])
    if query.external_id:
        _require(
            response.external_id.casefold() == query.external_id.casefold(),
            "The backend returned another directory record",
        )
    return response


async def get_employee_movements(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> MovementsResponse:
    _authorize(context, query)
    response = _checked(query, await client.get_employee_movements(context, query))
    _check_people(query, (m.employee_id for m in response.movements))
    return response


async def get_unresolved_identities(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> IdentitiesResponse:
    _authorize(context, query)
    return _checked(query, await client.get_unresolved_identities(context, query))


async def get_missing_activity_hours(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> MissingHoursResponse:
    _authorize(context, query)
    return _checked(query, await client.get_missing_activity_hours(context, query))


async def get_manager_reference_issues(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> ManagerIssuesResponse:
    _authorize(context, query)
    response = _checked(query, await client.get_manager_reference_issues(context, query))
    _check_people(query, (i.employee_id for i in response.manager_issues))
    return response


async def get_directory_change_evidence(
    client: BackendClient, context: UserContext, query: DataQualityQuery
) -> ChangeEvidence:
    """One movement with its directory change and the continuity of the identity."""
    if not query.movement_id:
        raise ValueError("a movement is required")
    _authorize(context, query)
    response = _checked(query, await client.get_directory_change_evidence(context, query))
    _require(
        response.movement.movement_id.casefold() == query.movement_id.casefold(),
        "The backend returned another movement",
    )
    people = [response.movement.employee_id]
    if response.change:
        people.append(response.change.employee_id)
    _check_people(query, people)
    return response


def _authorize(context: UserContext, query: DataQualityQuery) -> None:
    if not is_access_authorized(context.role, AgentType.DATA_QUALITY, query.scope):
        raise BackendForbiddenError("This data is outside the authorized scope")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise BackendInvalidResponseError(message)


def _checked(query: DataQualityQuery, response: T) -> T:
    _require(response.query == query, "The backend answered for another scope or filter")
    return response


def _check_people(query: DataQualityQuery, people: Iterable[str | None]) -> None:
    if query.employee_id is not None:
        _require(
            all(person == query.employee_id for person in people),
            "The backend returned data outside the requested scope",
        )


def _check_links(overview: DataQualityOverview) -> None:
    """A change that names a movement must match it."""
    movements = {m.movement_id: m for m in overview.movements}
    for change in overview.changes:
        if change.movement_id is None:
            continue
        movement = movements.get(change.movement_id)
        _require(
            movement is not None
            and change.external_id in (movement.external_id_before, movement.external_id_after),
            "The directory changes do not match the movements",
        )
