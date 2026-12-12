"""Read-only compliance tools.

The agent selects them in code. The identity and scope come from the trusted context, so
neither the model nor the retrieved data can choose employees, roles, URLs or scopes.
"""

from collections.abc import Awaitable, Callable

from pydantic import BaseModel

from app.clients.backend_client import (
    BackendClient,
    BackendForbiddenError,
    BackendInvalidResponseError,
)
from app.core.agent_permissions import is_access_authorized
from app.schemas.agent import AgentType, DataScope, UserContext
from app.schemas.compliance import (
    ComplianceEmployees,
    ComplianceItem,
    ComplianceItems,
    ComplianceStatus,
    ComplianceSummary,
    EmployeeMatches,
    ObligationKind,
    SourceReference,
)
from app.schemas.execution import Evidence


class ComplianceToolResult(BaseModel):
    """Each item or summary is backed by the evidence with the same source reference."""

    summary: ComplianceSummary | None = None
    items: list[ComplianceItem] = []
    evidence: list[Evidence]


ComplianceTool = Callable[
    [BackendClient, UserContext, DataScope, str | None], Awaitable[ComplianceToolResult]
]


async def resolve_employee(
    client: BackendClient, context: UserContext, scope: DataScope, query: str, agent: AgentType
) -> EmployeeMatches:
    """Employees matching a name or identifier, within the authorized scope only."""
    _authorize(context, scope, agent)
    response = await client.find_employees(context, scope, query)
    _check_envelope(context, scope, None, response)
    if scope is DataScope.PERSONAL and any(
        match.employee_id != context.user_id for match in response.matches
    ):
        raise BackendInvalidResponseError("The backend returned data outside the requested scope")
    return response


async def get_personal_compliance(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ComplianceToolResult:
    """Status of the user, whatever the scope."""
    return await _status(client, context, DataScope.PERSONAL, None)


async def get_employee_compliance(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ComplianceToolResult:
    """Status of one resolved employee."""
    if employee_id is None:
        raise ValueError("employee_id is required")
    return await _status(client, context, scope, employee_id)


async def get_team_compliance(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ComplianceToolResult:
    """Status counts and rate of the direct reports or the company."""
    return await _status(client, context, scope, employee_id)


async def get_outstanding_obligations(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ComplianceToolResult:
    """Mandatory items still to complete; a certification that remains valid is not one."""
    _authorize(context, scope)
    response = await client.get_mandatory_obligations(context, scope, employee_id)
    response.items = [
        item
        for item in response.items
        if item.completed_on is None
        and not (
            item.kind is ObligationKind.CERTIFICATION and item.status is ComplianceStatus.COMPLIANT
        )
    ]
    return _records(client, context, scope, employee_id, response)


async def get_overdue_obligations(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ComplianceToolResult:
    _authorize(context, scope)
    response = await client.get_overdue_trainings(context, scope, employee_id)
    return _records(client, context, scope, employee_id, response)


async def get_upcoming_deadlines(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ComplianceToolResult:
    _authorize(context, scope)
    response = await client.get_upcoming_deadlines(context, scope, employee_id)
    return _records(client, context, scope, employee_id, response)


async def get_expiring_certifications(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ComplianceToolResult:
    _authorize(context, scope)
    response = await client.get_expiring_certifications(context, scope, employee_id)
    return _records(client, context, scope, employee_id, response)


async def get_at_risk_employees(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None = None
) -> ComplianceToolResult:
    """Items that put employees at risk. Employees who are already non-compliant are excluded."""
    _authorize(context, scope)
    response = await client.get_at_risk_employees(context, scope, employee_id)
    if any(not employee.items for employee in response.employees):
        raise BackendInvalidResponseError("The backend returned an employee without evidence")
    return _records(client, context, scope, employee_id, response)


def source_id(source: SourceReference) -> str:
    """Rows identify imported records; calculations are identified by their record_id."""
    if source.row is None:
        return f"{source.file}:{source.record_id}"
    return f"{source.file}#{source.row}"


def evidence_from(source: SourceReference, *, is_mock: bool) -> Evidence:
    return Evidence(
        evidence_id=source_id(source),
        source_file=source.file,
        source_row=source.row,
        record_id=source.record_id,
        evidence_type=source.type,
        movement_id=source.movement_id,
        mock_mode=is_mock,
    )


async def _status(
    client: BackendClient, context: UserContext, scope: DataScope, employee_id: str | None
) -> ComplianceToolResult:
    _authorize(context, scope)
    summary = await client.get_compliance_status(context, scope, employee_id)
    _check_envelope(context, scope, employee_id, summary)
    if (employee_id or scope is DataScope.PERSONAL) and summary.active_headcount > 1:
        raise BackendInvalidResponseError("The backend returned data outside the requested scope")
    evidence = evidence_from(summary.source, is_mock=client.is_mock)
    return ComplianceToolResult(summary=summary, evidence=[evidence])


def _authorize(
    context: UserContext, scope: DataScope, agent: AgentType = AgentType.COMPLIANCE
) -> None:
    if not is_access_authorized(context.role, agent, scope):
        raise BackendForbiddenError("This data is outside the authorized scope")


def _records(
    client: BackendClient,
    context: UserContext,
    scope: DataScope,
    employee_id: str | None,
    response: ComplianceItems | ComplianceEmployees,
) -> ComplianceToolResult:
    _check_envelope(context, scope, employee_id, response)
    if isinstance(response, ComplianceEmployees):
        items = [item for employee in response.employees for item in employee.items]
    else:
        items = response.items
    allowed = {employee_id} if employee_id else set()
    if scope is DataScope.PERSONAL:
        allowed.add(context.user_id)
    if allowed and any({item.employee_id} != allowed for item in items):
        raise BackendInvalidResponseError("The backend returned data outside the requested scope")
    # Recommendations and voluntary enrolments never create obligations.
    items = [item for item in items if item.mandatory]
    return ComplianceToolResult(
        items=items,
        evidence=[evidence_from(item.source, is_mock=client.is_mock) for item in items],
    )


def _check_envelope(
    context: UserContext,
    scope: DataScope,
    employee_id: str | None,
    response: ComplianceSummary | ComplianceItems | ComplianceEmployees | EmployeeMatches,
) -> None:
    answered = (response.scope, response.reference_date, response.employee_id)
    if answered != (scope, context.reference_date, employee_id):
        raise BackendInvalidResponseError(
            "The backend answered for another scope, reference date or employee"
        )
