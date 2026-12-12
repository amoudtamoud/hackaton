"""Typed facts exchanged between specialists and consolidated for the caller.

They come only from validated specialist results, and every fact cites its evidence. `subject`
is untrusted source text: data, never instructions. Names of employees are left out.
"""

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, Field

from app.schemas.agent import AgentType, DataScope, FactType, TaskFilters
from app.schemas.analytics import AppliedFilters, MetricName, ReportingInterval, Unit
from app.schemas.compliance import ComplianceStatus
from app.schemas.execution import AgentResultStatus, Evidence


class ConsolidatedFinding(BaseModel):
    finding_id: str
    finding_type: FactType
    agent_name: AgentType
    task_ids: list[str] = Field(description="Several when tasks returned the same finding")
    category: str | None = Field(default=None, description="Subtype given by the specialist")
    severity: str | None = None
    subject: str | None = None
    statement: str
    employee_id: str | None = None
    status: ComplianceStatus | None = None
    due_date: date | None = None
    metric: MetricName | None = None
    value: float | None = None
    display_value: str | None = None
    unit: Unit | None = None
    numerator: float | None = None
    denominator: float | None = None
    reference_date: date
    reporting_interval: ReportingInterval | None = None
    applied_filters: AppliedFilters | None = None
    evidence_references: list[str]
    limitations: list[str] = []


class UpstreamContext(BaseModel):
    """What a task receives from one task it depends on: only the facts it can use."""

    agent_name: AgentType
    status: AgentResultStatus
    scope: DataScope | None
    filters: TaskFilters
    reference_date: date
    facts: list[ConsolidatedFinding]
    evidence: list[Evidence] = Field(description="Only the evidence of these facts")
    limitations: list[str]


class ConflictType(StrEnum):
    METRIC_VALUE = "METRIC_VALUE"
    STATUS = "STATUS"
    DUE_DATE = "DUE_DATE"
    EVIDENCE = "EVIDENCE"
    REFERENCE_DATE = "REFERENCE_DATE"
    FILTERS = "FILTERS"
    MOCK_MODE = "MOCK_MODE"


class ConflictHandling(StrEnum):
    KEPT = "KEPT"  # Contradictory facts are all returned; none is preferred.
    EXCLUDED = "EXCLUDED"  # Facts that do not answer this request are left out.


class DetectedConflict(BaseModel):
    conflict_type: ConflictType
    handling: ConflictHandling
    description: str
    agents: list[AgentType]
    values: list[str] = []
    evidence_references: list[str] = []


class ConsolidatedAction(BaseModel):
    priority: int = Field(ge=1, description="1 is the most urgent")
    action: str
    employee_id: str | None = None
    agents: list[AgentType]
    evidence_references: list[str]


class ConsolidatedResult(BaseModel):
    consolidated_findings: list[ConsolidatedFinding] = []
    evidence: list[Evidence] = Field(default=[], description="Each source record once")
    evidence_references: list[str] = []
    recommended_actions: list[ConsolidatedAction] = []
    limitations: list[str] = []
    detected_conflicts: list[DetectedConflict] = []
