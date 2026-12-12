"""Integrity triage: the backend sends one person's flags, already detected and authorized."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Rule = Literal["BURST", "TOO_FAST", "NO_ACTIVITY", "DAY_OVERLOAD"]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH"]


class TriageEmployee(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    employee_id: str = Field(alias="employeeId", max_length=32)
    business_unit: str | None = Field(default=None, alias="businessUnit", max_length=200)
    job_title: str | None = Field(default=None, alias="jobTitle", max_length=200)


class TriageFlag(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    flag_id: int = Field(alias="flagId")
    rule: Rule
    date: str | None = None
    review_status: str = Field(alias="reviewStatus", max_length=16)
    summary: str = Field(max_length=1000)
    evidence: dict[str, Any]


class TriageRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    reference_date: str = Field(alias="referenceDate")
    employee: TriageEmployee
    baseline: dict[str, int | None] = {}
    thresholds: dict[str, float] = {}
    flags: list[TriageFlag] = Field(min_length=1, max_length=200)


class TriageDraft(BaseModel):
    """What the model must return. The reviewer, not the model, decides."""

    risk_level: RiskLevel = Field(
        description="How urgently a person should review this case: LOW, MEDIUM or HIGH."
    )
    summary: str = Field(
        description="Two to four plain sentences for the reviewer. Every number must appear "
        "in the case file."
    )
    benign_explanations: list[str] = Field(
        description="Up to three innocent explanations the reviewer should rule out first."
    )
    reviewer_questions: list[str] = Field(
        description="Up to three concrete questions the reviewer can check or ask."
    )


class TriageResponse(TriageDraft):
    model: str
    flags_considered: int
