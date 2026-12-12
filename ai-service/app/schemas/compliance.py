"""Contract between this service and the compliance backend (camelCase on the wire)."""

from datetime import date
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from app.schemas.agent import DataScope


class ComplianceStatus(StrEnum):
    NON_COMPLIANT = "NON_COMPLIANT"
    UNRESOLVED = "UNRESOLVED"
    AT_RISK = "AT_RISK"
    COMPLIANT = "COMPLIANT"
    NOT_APPLICABLE = "NOT_APPLICABLE"


# Names of the business backend's own enumeration, accepted on the wire.
_BACKEND_STATUSES = {
    "NonCompliant": "NON_COMPLIANT",
    "Unresolved": "UNRESOLVED",
    "AtRisk": "AT_RISK",
    "Compliant": "COMPLIANT",
    "NotApplicable": "NOT_APPLICABLE",
}


def _status_name(value: object) -> object:
    return _BACKEND_STATUSES.get(value, value) if isinstance(value, str) else value


BackendStatus = Annotated[ComplianceStatus, BeforeValidator(_status_name)]


class ObligationKind(StrEnum):
    TRAINING = "TRAINING"
    CERTIFICATION = "CERTIFICATION"


class EvidenceType(StrEnum):
    TRAINING_ASSIGNMENT = "TRAINING_ASSIGNMENT"
    CERTIFICATION = "CERTIFICATION"
    EMPLOYEE_MOVEMENT = "EMPLOYEE_MOVEMENT"
    TRAINING_REQUEST = "TRAINING_REQUEST"
    LEARNING_ACTIVITY = "LEARNING_ACTIVITY"
    EMPLOYEE_PROFILE = "EMPLOYEE_PROFILE"
    TRAINING_CATALOGUE = "TRAINING_CATALOGUE"
    PLATFORM_ACCESS = "PLATFORM_ACCESS"
    LEARNING_PATH = "LEARNING_PATH"
    LEARNING_PATH_ASSIGNMENT = "LEARNING_PATH_ASSIGNMENT"
    APPROVAL_POLICY = "APPROVAL_POLICY"
    CALCULATION = "CALCULATION"
    DIRECTORY_RECORD = "DIRECTORY_RECORD"
    HR_RECORD = "HR_RECORD"
    IMPORT_DIAGNOSTIC = "IMPORT_DIAGNOSTIC"
    CONTRACT_HISTORY = "CONTRACT_HISTORY"
    # A PIFOR code of the employee's target group, mapped to a catalogue course.
    PIFOR_MAPPING = "PIFOR_MAPPING"


class ContractModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class SourceReference(ContractModel):
    file: str = Field(min_length=1)
    row: int | None = Field(default=None, ge=1)
    record_id: str = Field(min_length=1)
    type: EvidenceType
    movement_id: str | None = None


class ComplianceItem(ContractModel):
    """One training or certification of one employee. All statuses come from the backend."""

    obligation_id: str = Field(min_length=1)
    employee_id: str = Field(min_length=1)
    employee_name: str
    kind: ObligationKind
    title: str
    mandatory: bool
    status: BackendStatus
    due_date: date | None = None
    days_remaining: int | None = None
    completed_on: date | None = None
    duration_hours: float | None = None
    renewal_pending: bool = False
    missing_information: list[str] = []
    source: SourceReference


class EmployeeCompliance(ContractModel):
    employee_id: str = Field(min_length=1)
    employee_name: str
    status: BackendStatus
    items: list[ComplianceItem]


class ScopedResponse(ContractModel):
    scope: DataScope
    reference_date: date
    # Echo of the employee filter, which proves that the backend applied it.
    employee_id: str | None = None


class ComplianceSummary(ScopedResponse):
    active_headcount: int = Field(ge=0)
    compliant: int = Field(ge=0)
    at_risk: int = Field(ge=0)
    non_compliant: int = Field(ge=0)
    unresolved: int = Field(ge=0)
    not_applicable: int = Field(ge=0)
    # Full precision. Required but nullable: null means N/A (empty denominator).
    compliance_rate: float | None = Field(ge=0, le=100)
    source: SourceReference

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        """Reject contradictory figures. The backend's rate is checked, never replaced."""
        counts = [
            self.compliant,
            self.at_risk,
            self.non_compliant,
            self.unresolved,
            self.not_applicable,
        ]
        if sum(counts) != self.active_headcount:
            raise ValueError("the status counts do not add up to the headcount")
        expected = compliance_rate_of(self.compliant, self.at_risk, self.non_compliant)
        if (expected is None) != (self.compliance_rate is None):
            raise ValueError("the rate does not match the status counts")
        if expected is not None and abs(expected - self.compliance_rate) > 0.01:
            raise ValueError("the rate does not match the status counts")
        return self


def compliance_rate_of(compliant: int, at_risk: int, non_compliant: int) -> float | None:
    """Percentage at full precision. Unresolved and not applicable records are excluded.

    Only for mock data and for checking responses: the backend owns the production figure.
    """
    evaluated = compliant + at_risk + non_compliant
    return 100 * (compliant + at_risk) / evaluated if evaluated else None


class ComplianceItems(ScopedResponse):
    items: list[ComplianceItem]


class ComplianceEmployees(ScopedResponse):
    employees: list[EmployeeCompliance]


class EmployeeMatch(ContractModel):
    employee_id: str = Field(min_length=1)
    employee_name: str
    source: SourceReference


class EmployeeMatches(ScopedResponse):
    matches: list[EmployeeMatch]
