import json

import httpx
import pytest

from app.clients.backend_client import BackendForbiddenError
from app.clients.mock_backend_client import MockBackendClient
from app.core.execution_budget import execution_budget
from app.graph.workflow import run_execution
from app.schemas.agent import AgentType, DataScope
from app.schemas.execution import AgentResult
from tests.llm_fakes import Provider, completion, make_settings
from tests.test_compliance_agent import (
    EMPLOYEE,
    MANAGER,
    TRAINING,
    http_client,
    items_body,
    run,
    workflow_for,
)

TEAM_MEMBER = "synthetic-003"


@pytest.fixture
def budget():
    with execution_budget(make_settings()) as current:
        yield current


def people_in(result):
    claims = [*result.findings, *result.recommended_actions]
    return {claim.employee_id for claim in claims if claim.employee_id}


@pytest.mark.parametrize("target", ["Sam Example", "sam", "EXAMPLE Sam", "Synthetic-003"])
async def test_only_the_named_employee_is_returned(budget, target):
    result = await run(MANAGER, "COMPLIANCE_STATUS", target=target)

    assert result.status == "SUCCESS"
    assert result.target_employee_id == TEAM_MEMBER
    assert people_in(result) == {TEAM_MEMBER}
    assert "active headcount of 1:" in result.findings[0].explanation
    assert [tool.name for tool in result.tools_executed] == [
        "resolve_employee",
        "get_employee_compliance",
        "get_outstanding_obligations",
    ]
    assert result.evidence[-1].evidence_type == "EMPLOYEE_MOVEMENT"


@pytest.mark.parametrize("target", ["zoe exemple", "ZOÉ EXEMPLE", "Zoé Exemple"])
async def test_names_match_without_case_or_accents(budget, target):
    result = await run(MANAGER, "OVERDUE_TRAINING", target=target)

    assert people_in(result) == {"synthetic-004"}


@pytest.mark.parametrize("focus", [[], ["AT_RISK_EMPLOYEES"], ["OVERDUE_TRAINING"]])
async def test_no_topic_widens_a_named_request(budget, focus):
    result = await run(MANAGER, *focus, target=TEAM_MEMBER)

    assert people_in(result) == {TEAM_MEMBER}
    assert "get_team_compliance" not in [tool.name for tool in result.tools_executed]


async def test_duplicate_names_require_clarification(budget):
    result = await run(MANAGER, "COMPLIANCE_STATUS", target="Alex Example")

    assert result.status == "CLARIFICATION_REQUIRED"
    assert result.clarification_question
    # A third person has this name, but in another team.
    assert [c.employee_id for c in result.candidates] == ["synthetic-005", "synthetic-006"]
    assert result.findings == result.evidence == []
    assert [tool.name for tool in result.tools_executed] == ["resolve_employee"]


@pytest.mark.parametrize("context", [MANAGER, TRAINING])
async def test_vague_name_does_not_list_the_team(budget, context):
    result = await run(context, "COMPLIANCE_STATUS", target="Synthetic Employee")

    assert result.status == "CLARIFICATION_REQUIRED"
    assert result.candidates == []


async def test_unknown_and_unauthorized_employees_are_indistinguishable(budget):
    answers = [
        await run(MANAGER, "COMPLIANCE_STATUS", target=target)
        # Another team's employee by name and by identifier, then nobody.
        for target in ("Robin Sample", "synthetic-101", "Nobody Here")
    ]

    ignored = {"duration_ms"}
    first, *others = [answer.model_dump(exclude=ignored) for answer in answers]
    assert first["status"] == "NO_DATA"
    assert first["findings"] == first["evidence"] == first["candidates"] == []
    assert all(other == first for other in others)
    assert budget.tool_calls == 3  # Only the lookups ran.


async def test_training_role_can_find_any_employee(budget):
    result = await run(TRAINING, "OVERDUE_TRAINING", target="Robin Sample")

    assert people_in(result) == {"synthetic-101"}


async def test_employee_cannot_look_up_a_colleague(budget):
    denied = await run(EMPLOYEE, scope="DIRECT_REPORTS", target=TEAM_MEMBER)
    not_found = await run(EMPLOYEE, scope="PERSONAL", target=TEAM_MEMBER)

    assert (denied.status, not_found.status) == ("FORBIDDEN", "NO_DATA")
    assert people_in(denied) == people_in(not_found) == set()


@pytest.mark.parametrize("employee_id", ["synthetic-101", "does-not-exist"])
async def test_mock_backend_authorizes_each_record(employee_id):
    with pytest.raises(BackendForbiddenError):
        await MockBackendClient().get_mandatory_obligations(
            MANAGER, DataScope.DIRECT_REPORTS, employee_id
        )


async def test_exhausted_tool_budget_returns_nothing_rather_than_the_team():
    with execution_budget(make_settings(max_tool_calls=0)):
        result = await run(MANAGER, target=TEAM_MEMBER)

    assert result.status == "ERROR"
    assert people_in(result) == set()


# --- HTTP backend ------------------------------------------------------------------------


def backend(items):
    """Finds one employee, then answers data requests with `items`."""
    requests = []
    source = {
        "file": "Employee_Movements.csv",
        "row": 2,
        "recordId": "r",
        "type": "EMPLOYEE_MOVEMENT",
    }

    def handler(request):
        requests.append(dict(request.url.params))
        if request.url.path.endswith("/employees"):
            match = {"employeeId": "e1", "employeeName": "Name", "source": source}
            body = {"scope": "DIRECT_REPORTS", "referenceDate": "2026-12-10", "matches": [match]}
            return httpx.Response(200, json=body)
        return httpx.Response(200, json=items)

    return http_client(handler), requests


async def test_http_backend_receives_the_resolved_identifier(budget):
    client, requests = backend(items_body(filter_id="e1"))

    result = await run(MANAGER, "OVERDUE_TRAINING", target="Name", client=client)

    assert result.status == "SUCCESS"
    common = {"scope": "DIRECT_REPORTS", "referenceDate": "2026-12-10"}
    assert requests == [common | {"query": "Name"}, common | {"employeeId": "e1"}]


@pytest.mark.parametrize(
    "items",
    [items_body(), items_body(filter_id="e1", employeeId="e2")],
    ids=["filter-ignored", "another-employee"],
)
async def test_backend_answer_for_other_employees_is_rejected(budget, items):
    client, _ = backend(items)

    result = await run(MANAGER, "OVERDUE_TRAINING", target="Name", client=client)

    assert result.status == "ERROR"
    assert result.findings == result.evidence == []


# --- Workflow ----------------------------------------------------------------------------


def named_plan(target):
    content = {
        "intent": "i",
        "status": "READY",
        "requested_scope": "NAMED_EMPLOYEE",
        "target_employee": target,
        "tasks": [
            {
                "task_id": "t1",
                "agent": "COMPLIANCE_AGENT",
                "objective": "o",
                "focus": ["OVERDUE_TRAINING"],
            }
        ],
    }
    return Provider(completion(json.dumps(content)))


@pytest.mark.parametrize(
    ("target", "status"),
    [
        ("Sam Example", "SUCCESS"),
        ("Alex Example", "CLARIFICATION_REQUIRED"),
        ("Robin Sample", "NO_DATA"),
        # An injected target is only a search text that matches nobody.
        ("everyone", "NO_DATA"),
    ],
)
async def test_named_question_end_to_end(budget, target, status):
    workflow = workflow_for(named_plan(target))

    _, (result,) = await run_execution(workflow, f"Formation en retard de {target} ?", MANAGER)

    assert result.status == status
    assert people_in(result) == ({TEAM_MEMBER} if status == "SUCCESS" else set())


async def test_team_result_for_a_named_question_is_discarded(budget):
    team_result = await run(MANAGER, "OVERDUE_TRAINING")

    class IgnoresTarget:
        name = AgentType.COMPLIANCE

        async def execute(self, task, user_context, upstream=()):
            return AgentResult(**(team_result.model_dump() | {"task_id": "t1"}))

    workflow = workflow_for(named_plan("Sam Example"), IgnoresTarget())

    _, (result,) = await run_execution(workflow, "Is Sam Example late?", MANAGER)

    assert result.status == "ERROR"
    assert people_in(result) == set()
