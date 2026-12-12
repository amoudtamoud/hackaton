"""Analytics contract with the backend (camelCase on the wire) and analytical findings."""

from datetime import date
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from app.schemas.agent import DataScope, Population
from app.schemas.compliance import ContractModel, SourceReference

UNKNOWN_BUSINESS_UNIT = "Unknown"


class MetricName(StrEnum):
    TRAINING_REQUESTS = "TRAINING_REQUESTS"
    APPROVED_REQUESTS = "APPROVED_REQUESTS"
    PENDING_REQUESTS = "PENDING_REQUESTS"
    REJECTED_REQUESTS = "REJECTED_REQUESTS"
    IMPLEMENTED_TRAININGS = "IMPLEMENTED_TRAININGS"
    IMPLEMENTATION_RATE = "IMPLEMENTATION_RATE"
    APPROVED_WITHOUT_QUALIFYING_ACTIVITY = "APPROVED_WITHOUT_QUALIFYING_ACTIVITY"
    APPROVED_WITHOUT_LINKED_ACTIVITY = "APPROVED_WITHOUT_LINKED_ACTIVITY"
    STATUS_COMPLETED = "STATUS_COMPLETED"
    STATUS_NOT_COMPLETED = "STATUS_NOT_COMPLETED"
    STATUS_IN_PROGRESS = "STATUS_IN_PROGRESS"
    STATUS_NOT_STARTED = "STATUS_NOT_STARTED"
    TOTAL_TRAINING_HOURS = "TOTAL_TRAINING_HOURS"
    AVERAGE_TRAINING_HOURS = "AVERAGE_TRAINING_HOURS"
    ACTIVE_EMPLOYEES = "ACTIVE_EMPLOYEES"
    EMPLOYEES_WITHOUT_ACTIVITY = "EMPLOYEES_WITHOUT_ACTIVITY"
    RECORDS_MISSING_HOURS = "RECORDS_MISSING_HOURS"
    DISTINCT_COURSES = "DISTINCT_COURSES"
    INDIVIDUAL_PARTICIPATIONS = "INDIVIDUAL_PARTICIPATIONS"
    REPEATED_ATTEMPTS = "REPEATED_ATTEMPTS"
    EMPLOYEE_COMPLIANCE_RATE = "EMPLOYEE_COMPLIANCE_RATE"
    TRAINING_COMPLIANCE_RATE = "TRAINING_COMPLIANCE_RATE"
    OBLIGATION_COMPLIANCE_RATE = "OBLIGATION_COMPLIANCE_RATE"
    UNRESOLVED_EMPLOYEES = "UNRESOLVED_EMPLOYEES"


class Unit(StrEnum):
    COUNT = "COUNT"
    PERCENT = "PERCENT"
    HOURS = "HOURS"


def unit_of(metric: MetricName) -> Unit:
    if metric.endswith("_RATE"):
        return Unit.PERCENT
    if metric in (MetricName.TOTAL_TRAINING_HOURS, MetricName.AVERAGE_TRAINING_HOURS):
        return Unit.HOURS
    return Unit.COUNT


RATIOS = frozenset(
    {
        MetricName.IMPLEMENTATION_RATE,
        MetricName.AVERAGE_TRAINING_HOURS,
        MetricName.EMPLOYEE_COMPLIANCE_RATE,
        MetricName.TRAINING_COMPLIANCE_RATE,
        MetricName.OBLIGATION_COMPLIANCE_RATE,
    }
)


class AnalyticsQuery(ContractModel):
    """Authorized scope and filters. Responses must repeat it unchanged."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)

    scope: DataScope
    reference_date: date
    start_date: date
    end_date: date
    business_unit: str | None = None
    population: Population | None = None
    employee_id: str | None = None


class MetricValue(ContractModel):
    """Value at full precision. Null means N/A: empty denominator or nothing observed."""

    metric: MetricName
    value: float | None = Field(ge=0)
    numerator: float | None = Field(default=None, ge=0)
    denominator: float | None = Field(default=None, ge=0)
    source: SourceReference

    @model_validator(mode="after")
    def _check_ratio(self) -> Self:
        """Reject contradictory figures. Backend values are checked, never replaced."""
        if self.metric not in RATIOS:
            if self.value is not None and unit_of(self.metric) is Unit.COUNT:
                if not self.value.is_integer():
                    raise ValueError("a count must be a whole number")
            return self
        if self.denominator is None:
            raise ValueError("a ratio needs its denominator")
        factor = 100 if unit_of(self.metric) is Unit.PERCENT else 1
        if self.denominator == 0 or self.numerator is None:
            expected = None
        else:
            expected = factor * self.numerator / self.denominator
        if (expected is None) != (self.value is None):
            raise ValueError("the value does not match its numerator and denominator")
        if expected is not None and abs(expected - self.value) > 1e-6:
            raise ValueError("the value does not match its numerator and denominator")
        if factor == 100 and self.value is not None and self.value > 100:
            raise ValueError("a rate cannot exceed 100%")
        return self


class MetricsResponse(ContractModel):
    query: AnalyticsQuery
    metrics: list[MetricValue]

    @model_validator(mode="after")
    def _check_unique(self) -> Self:
        if len({m.metric for m in self.metrics}) != len(self.metrics):
            raise ValueError("a metric is repeated")
        return self

    def get(self, name: MetricName) -> MetricValue | None:
        return next((metric for metric in self.metrics if metric.metric is name), None)


class BusinessUnitRow(ContractModel):
    business_unit: str = Field(min_length=1)
    active_headcount: int = Field(ge=0)
    unresolved: int = Field(ge=0)
    compliance: MetricValue


class BusinessUnitCompliance(ContractModel):
    query: AnalyticsQuery
    active_headcount: int = Field(ge=0)
    total: MetricValue
    business_units: list[BusinessUnitRow]

    @model_validator(mode="after")
    def _check_totals(self) -> Self:
        rows = self.business_units
        if len({row.business_unit for row in rows}) != len(rows):
            raise ValueError("a business unit is repeated")
        metrics = [row.compliance for row in rows]
        if any(m.metric is not MetricName.EMPLOYEE_COMPLIANCE_RATE for m in [self.total, *metrics]):
            raise ValueError("business units are compared on employee compliance")
        if (
            sum(row.active_headcount for row in rows) != self.active_headcount
            or sum(m.numerator or 0 for m in metrics) != (self.total.numerator or 0)
            or sum(m.denominator or 0 for m in metrics) != self.total.denominator
        ):
            raise ValueError("business units do not add up to the total")
        return self


class Contribution(StrEnum):
    COUNTED = "COUNTED"  # In the numerator.
    NOT_COUNTED = "NOT_COUNTED"  # Only in the denominator.


class KpiRecord(ContractModel):
    contribution: Contribution
    employee_id: str | None = None
    source: SourceReference


class KpiEvidence(ContractModel):
    """Records behind a rate. `records` lists at most 20, NOT_COUNTED first."""

    query: AnalyticsQuery
    metric: MetricName
    counted: int = Field(ge=0)
    not_counted: int = Field(ge=0)
    records: list[KpiRecord] = Field(max_length=20)


class ProviderCoverage(ContractModel):
    """Null dates mean that the provider delivered no data."""

    provider: str = Field(min_length=1)
    covered_from: date | None
    covered_to: date | None
    records_missing_hours: int = Field(ge=0)
    records_without_date: int = Field(ge=0)
    source: SourceReference


class DataCoverage(ContractModel):
    query: AnalyticsQuery
    providers: list[ProviderCoverage]


class KpiOverview(MetricsResponse):
    """Every metric, with its coverage and evidence when the backend includes them.

    Null means "not included": the agent then asks for that part separately.
    """

    coverage: DataCoverage | None = None
    evidence: list[KpiEvidence] | None = None


# --- Findings ----------------------------------------------------------------------------


class AnalyticsFindingType(StrEnum):
    KPI_VALUE = "KPI_VALUE"
    PERFORMANCE_GAP = "PERFORMANCE_GAP"
    LOW_IMPLEMENTATION = "LOW_IMPLEMENTATION"
    COMPLIANCE_RISK = "COMPLIANCE_RISK"
    MISSING_DATA = "MISSING_DATA"
    COVERAGE_LIMITATION = "COVERAGE_LIMITATION"
    BUSINESS_UNIT_DIFFERENCE = "BUSINESS_UNIT_DIFFERENCE"


class ReportingInterval(BaseModel):
    start_date: date
    end_date: date


class AppliedFilters(BaseModel):
    scope: DataScope
    business_unit: str | None = None
    population: Population | None = None
    employee_id: str | None = None


class Comparison(BaseModel):
    compared_to: str
    value: float
    difference: float = Field(description="Finding value minus compared value")
    display_difference: str


class ContributingRecord(BaseModel):
    evidence_id: str
    contribution: Contribution
    employee_id: str | None


class AnalyticalFinding(BaseModel):
    """`subject` is untrusted source text, such as a business unit or provider name."""

    finding_type: AnalyticsFindingType
    claim_type: Literal["VERIFIED_FACT", "HYPOTHESIS"] = "VERIFIED_FACT"
    metric: MetricName | None
    subject: str | None = None
    explanation: str
    value: float | None = None
    display_value: str | None = None
    unit: Unit | None = None
    numerator: float | None = None
    denominator: float | None = None
    reference_date: date
    reporting_interval: ReportingInterval | None = Field(
        description="Null for compliance, which is measured on the reference date"
    )
    applied_filters: AppliedFilters
    comparison: Comparison | None = None
    contributing_records: list[ContributingRecord] = []
    evidence_references: list[str] = Field(min_length=1)
    data_limitations: list[str] = []
    recommended_actions: list[str] = []
