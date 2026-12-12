import json

import pytest
from pydantic import ValidationError

from app.clients.mock_backend_client import FIXTURE_FILE, MockBackendClient
from app.core.execution_budget import execution_budget
from app.schemas.agent import DataScope
from app.schemas.compliance import ComplianceSummary
from tests.llm_fakes import make_settings
from tests.test_compliance_agent import TRAINING, run


def company(tmp_path, **counts):
    """Mock backend for a company with the given number of employees per status."""
    template = json.loads(FIXTURE_FILE.read_text(encoding="utf-8"))
    employee = template["employees"][0] | {"items": []}
    template["employees"] = [
        employee | {"employee_id": f"{status}-{i}", "status": status}
        for status, count in counts.items()
        for i in range(count)
    ]
    path = tmp_path / "company.json"
    path.write_text(json.dumps(template), encoding="utf-8")
    return MockBackendClient(path)


async def summary_of(client):
    return await client.get_compliance_status(TRAINING, DataScope.COMPANY)


async def test_reference_example(tmp_path):
    client = company(
        tmp_path, COMPLIANT=50, AT_RISK=20, NON_COMPLIANT=15, UNRESOLVED=10, NOT_APPLICABLE=5
    )

    summary = await summary_of(client)
    with execution_budget(make_settings()):
        result = await run(TRAINING, "COMPLIANCE_STATUS", client=client)

    assert summary.active_headcount == 100
    assert summary.compliance_rate == pytest.approx(100 * 70 / 85, abs=1e-12)
    assert result.findings[0].explanation.startswith(
        "Compliance rate 82.35% for an active headcount of 100:"
    )
    assert "10 employee(s) could not be evaluated" in result.limitations


@pytest.mark.parametrize(
    ("counts", "rate"),
    [
        ({"COMPLIANT": 1, "NON_COMPLIANT": 1, "UNRESOLVED": 8}, 50),
        ({"COMPLIANT": 1, "NON_COMPLIANT": 1, "NOT_APPLICABLE": 8}, 50),
        ({"AT_RISK": 3, "NON_COMPLIANT": 1}, 75),
        ({"NON_COMPLIANT": 2}, 0),
        ({"UNRESOLVED": 2, "NOT_APPLICABLE": 3}, None),
        ({}, None),
    ],
    ids=[
        "unresolved-excluded",
        "not-applicable-excluded",
        "at-risk-in-numerator",
        "zero-rate",
        "zero-denominator",
        "no-employee",
    ],
)
async def test_rate(tmp_path, counts, rate):
    summary = await summary_of(company(tmp_path, **counts))

    assert summary.compliance_rate == rate
    assert summary.active_headcount == sum(counts.values())


async def test_zero_denominator_is_displayed_as_not_applicable(tmp_path):
    with execution_budget(make_settings()):
        result = await run(
            TRAINING, "COMPLIANCE_STATUS", client=company(tmp_path, UNRESOLVED=2)
        )

    assert "Compliance rate N/A for an active headcount of 2" in result.findings[0].explanation


async def test_unresolved_employee_keeps_known_obligations():
    with execution_budget(make_settings()):
        result = await run(TRAINING, "OUTSTANDING_OBLIGATIONS", target="synthetic-102")

    assert [(f.title, f.status) for f in result.findings] == [
        ("Workplace Safety", "AT_RISK"),
        ("Chemical Handling", "UNRESOLVED"),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"complianceRate": 70.0},  # The old formula: unresolved in the denominator.
        {"complianceRate": None},
        {"activeHeadcount": 99},
    ],
)
def test_contradictory_backend_summary_is_rejected(change):
    body = {
        "scope": "COMPANY",
        "referenceDate": "2026-12-10",
        "activeHeadcount": 100,
        "compliant": 50,
        "atRisk": 20,
        "nonCompliant": 15,
        "unresolved": 10,
        "notApplicable": 5,
        "complianceRate": 82.35,
        "source": {"file": "c", "recordId": "r", "type": "CALCULATION"},
    }
    ComplianceSummary.model_validate(body)

    with pytest.raises(ValidationError):
        ComplianceSummary.model_validate(body | change)
