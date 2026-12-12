from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path

from pydantic import BaseModel

from app.clients.backend_client import BackendForbiddenError, BackendUnavailableError
from app.core.agent_permissions import is_access_authorized
from app.core.text import normalize_text
from app.schemas.agent import AgentType, DataScope, UserContext
from app.schemas.compliance import (
    ComplianceEmployees,
    ComplianceItem,
    ComplianceItems,
    ComplianceStatus,
    ComplianceSummary,
    EmployeeCompliance,
    EmployeeMatch,
    EmployeeMatches,
    EvidenceType,
    ObligationKind,
    SourceReference,
    compliance_rate_of,
)

FIXTURE_FILE = Path(__file__).resolve().parents[2] / "fixtures" / "compliance.json"


class Employee(EmployeeCompliance):
    manager_id: str | None
    business_unit: str | None
    source: SourceReference


class _Fixture(BaseModel):
    reference_date: date
    employees: list[Employee]


class MockBackendClient:
    """Stands in for the backend during development, using synthetic fixtures only.

    Obligation and employee statuses are stored in the fixture, as the backend would
    calculate them for its reference date.
    """

    is_mock = True

    def __init__(self, fixture_file: Path = FIXTURE_FILE) -> None:
        self._fixture = _Fixture.model_validate_json(fixture_file.read_bytes())
        self._source_name = fixture_file.name

    async def find_employees(
        self, context: UserContext, scope: DataScope, query: str
    ) -> EmployeeMatches:
        employees = self._authorized_employees(context, scope)
        found = [e for e in employees if e.employee_id.casefold() == query.strip().casefold()]
        if not found:
            words = _words(query)
            found = [e for e in employees if words and words <= _words(e.employee_name)]
        return EmployeeMatches(
            scope=scope,
            reference_date=self._fixture.reference_date,
            matches=[
                EmployeeMatch(
                    employee_id=employee.employee_id,
                    employee_name=employee.employee_name,
                    source=employee.source,
                )
                for employee in found
            ],
        )

    async def get_compliance_status(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceSummary:
        employees = self._authorized_employees(context, scope, employee_id)
        counts = Counter(employee.status for employee in employees)
        return ComplianceSummary(
            scope=scope,
            reference_date=self._fixture.reference_date,
            employee_id=employee_id,
            active_headcount=len(employees),
            compliant=counts[ComplianceStatus.COMPLIANT],
            at_risk=counts[ComplianceStatus.AT_RISK],
            non_compliant=counts[ComplianceStatus.NON_COMPLIANT],
            unresolved=counts[ComplianceStatus.UNRESOLVED],
            not_applicable=counts[ComplianceStatus.NOT_APPLICABLE],
            compliance_rate=compliance_rate_of(
                counts[ComplianceStatus.COMPLIANT],
                counts[ComplianceStatus.AT_RISK],
                counts[ComplianceStatus.NON_COMPLIANT],
            ),
            source=SourceReference(
                file=self._source_name, record_id="MOCK-SUMMARY", type=EvidenceType.CALCULATION
            ),
        )

    async def get_mandatory_obligations(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems:
        return self._items(context, scope, employee_id, lambda item: True)

    async def get_overdue_trainings(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems:
        return self._items(
            context,
            scope,
            employee_id,
            lambda item: item.kind is ObligationKind.TRAINING
            and item.status is ComplianceStatus.NON_COMPLIANT,
        )

    async def get_upcoming_deadlines(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems:
        return self._items(
            context,
            scope,
            employee_id,
            lambda item: item.kind is ObligationKind.TRAINING
            and item.completed_on is None
            and item.days_remaining is not None
            and item.days_remaining >= 0,
        )

    async def get_expiring_certifications(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceItems:
        return self._items(
            context,
            scope,
            employee_id,
            lambda item: item.kind is ObligationKind.CERTIFICATION
            and item.status in (ComplianceStatus.AT_RISK, ComplianceStatus.NON_COMPLIANT),
        )

    async def get_at_risk_employees(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ComplianceEmployees:
        return ComplianceEmployees(
            scope=scope,
            reference_date=self._fixture.reference_date,
            employee_id=employee_id,
            employees=[
                EmployeeCompliance(
                    employee_id=employee.employee_id,
                    employee_name=employee.employee_name,
                    status=employee.status,
                    items=[i for i in employee.items if i.status is ComplianceStatus.AT_RISK],
                )
                for employee in self._authorized_employees(context, scope, employee_id)
                if employee.status is ComplianceStatus.AT_RISK
            ],
        )

    def _items(
        self,
        context: UserContext,
        scope: DataScope,
        employee_id: str | None,
        include: Callable[[ComplianceItem], bool],
    ) -> ComplianceItems:
        return ComplianceItems(
            scope=scope,
            reference_date=self._fixture.reference_date,
            employee_id=employee_id,
            items=[
                item
                for employee in self._authorized_employees(context, scope, employee_id)
                for item in employee.items
                if item.mandatory and include(item)
            ],
        )

    def _authorized_employees(
        self,
        context: UserContext,
        scope: DataScope,
        employee_id: str | None = None,
        agent: AgentType = AgentType.COMPLIANCE,
    ) -> list[Employee]:
        if not is_access_authorized(context.role, agent, scope):
            raise BackendForbiddenError("The backend denied access to this data")
        if context.reference_date != self._fixture.reference_date:
            raise BackendUnavailableError("Mock data supports only its own reference date")
        # Analytics requests carry the filters in their query.
        if context.business_filters and agent is not AgentType.ANALYTICS:
            raise BackendUnavailableError("Mock records do not support filters")
        employees = self._fixture.employees
        if scope is DataScope.DIRECT_REPORTS:
            employees = [e for e in employees if e.manager_id == context.user_id]
        elif scope is DataScope.PERSONAL:
            employees = [e for e in employees if e.employee_id == context.user_id]
        if employee_id is None:
            return employees
        selected = [e for e in employees if e.employee_id == employee_id]
        if not selected:
            # The same answer for unknown and unauthorized employees.
            raise BackendForbiddenError("The backend denied access to this data")
        return selected


def _words(text: str) -> set[str]:
    return set(normalize_text(text).split())
