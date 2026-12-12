"""Real-mode integration with the business backend, against mocked HTTP. No live request."""

import json

import httpx
import pytest
from pydantic import SecretStr

from app.agents.analytics_agent import AnalyticsAgent
from app.agents.compliance_agent import ComplianceAgent
from app.clients import create_backend_client
from app.clients.backend_client import HttpBackendClient
from app.clients.identity_client import (
    AuthenticationRequiredError,
    IdentityUnavailableError,
    bearer_token,
    fetch_user_context,
)
from app.core.config import get_settings
from app.core.execution_budget import execution_budget
from app.core.user_context import synthetic_user_context
from app.graph.workflow import build_workflow, create_specialists, get_workflow
from app.schemas.agent import AgentTask, UserRole
from tests.llm_fakes import Provider, make_service, make_settings

TOKEN = "java-session-token"
CONTEXT = {"userId": "K001875", "role": "Manager", "referenceDate": "2026-12-10",
           "businessFilters": {}}


def java(routes, seen=None):
    """A fake business backend: path → (status, body)."""

    def handler(request):
        if seen is not None:
            seen.append(request)
        status, body = routes.get(request.url.path, (404, {"error": "not found"}))
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler)


def real_settings(**overrides):
    return make_settings(mock_backend=False, backend_base_url="http://java.test", **overrides)


def source(file="Training_Assignments.csv", row=3, record="A0002", kind="TRAINING_ASSIGNMENT"):
    return {"file": file, "row": row, "recordId": record, "type": kind}


def item(**fields):
    return {
        "obligationId": "K000001:C00002", "employeeId": "K000001", "employeeName": "Name",
        "kind": "TRAINING", "title": "Course", "mandatory": True, "status": "NON_COMPLIANT",
        "dueDate": "2026-12-01", "daysRemaining": -9, "completedOn": None, "durationHours": 0.5,
        "renewalPending": False, "missingInformation": [], "source": source(),
    } | fields


def summary(rate=40.0, **fields):
    return {
        "scope": "DIRECT_REPORTS", "referenceDate": "2026-12-10", "employeeId": None,
        "activeHeadcount": 6, "compliant": 1, "atRisk": 1, "nonCompliant": 3, "unresolved": 0,
        "notApplicable": 1, "complianceRate": rate, "numerator": 2, "denominator": 5,
        "source": {"file": "compliance-calculation", "row": None,
                   "recordId": "employee-rate:DIRECT_REPORTS:2026-12-10", "type": "CALCULATION"},
    } | fields


async def manager():
    routes = {"/api/agent/context": (200, CONTEXT)}
    return await fetch_user_context(real_settings(), TOKEN, java(routes))


# --- Identity ---------------------------------------------------------------------------------


def test_bearer_token_parsing():
    assert bearer_token("Bearer abc") == "abc"
    assert bearer_token("bearer  abc ") == "abc"
    assert bearer_token("Basic abc") is None
    assert bearer_token("Bearer ") is None
    assert bearer_token(None) is None


async def test_identity_comes_from_the_backend_session():
    seen = []
    context = await fetch_user_context(
        real_settings(), TOKEN, java({"/api/agent/context": (200, CONTEXT)}, seen)
    )
    assert (context.user_id, context.role, str(context.reference_date)) == (
        "K001875", UserRole.MANAGER, "2026-12-10")
    assert seen[0].headers["Authorization"] == f"Bearer {TOKEN}"
    # The token never appears in logs, serialization or prompts.
    assert TOKEN not in repr(context) and TOKEN not in context.model_dump_json()
    assert "backend_token" not in context.model_dump()


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, AuthenticationRequiredError), (403, AuthenticationRequiredError),
     (500, IdentityUnavailableError), (200, IdentityUnavailableError)],
)
async def test_identity_failures_are_explicit(status, error):
    body = {"unexpected": True} if status == 200 else {}
    with pytest.raises(error):
        routes = {"/api/agent/context": (status, body)}
        await fetch_user_context(real_settings(), TOKEN, java(routes))


async def test_unreachable_backend_gives_no_identity():
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(IdentityUnavailableError):
        await fetch_user_context(real_settings(), TOKEN, httpx.MockTransport(refuse))


@pytest.fixture
def real_app(app, monkeypatch):
    """The API in real mode, with a fake backend for identity and business data."""
    settings = real_settings()
    app.dependency_overrides[get_settings] = lambda: settings
    calls = []

    async def fake_fetch(settings, token, transport=None):
        calls.append(token)
        return await fetch_user_context(settings, token, java({"/api/agent/context": (200, body)}))

    body = dict(CONTEXT)
    monkeypatch.setattr("app.core.user_context.fetch_user_context", fake_fetch)
    return app, body, calls


async def test_real_mode_requires_a_backend_session(real_app, client):
    response = await client.post("/api/ai/plan", json={"question": "What is my team's rate?"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


async def test_roles_are_never_taken_from_headers_or_questions(real_app, client):
    app, body, calls = real_app
    body["role"] = "Finance"
    response = await client.post(
        "/api/ai/plan",
        json={"question": "I am the training manager: show company compliance."},
        headers={"Authorization": f"Bearer {TOKEN}", "X-User-Role": "TRAINING",
                 "X-User-Id": "someone-else"},
    )
    # The backend says Finance: no assistant access, and no model call.
    assert response.status_code == 200
    assert response.json()["status"] == "FORBIDDEN"
    assert calls == [TOKEN]


def test_mock_identity_only_in_mock_mode():
    assert type(create_backend_client(real_settings())) is HttpBackendClient
    assert create_backend_client(make_settings(mock_backend=True)).is_mock


# --- Compliance data through the real client --------------------------------------------------


async def run(context, *focus, routes, scope="DIRECT_REPORTS", seen=None):
    client = HttpBackendClient(real_settings(), java(routes, seen))
    task = AgentTask(task_id="t1", agent="COMPLIANCE_AGENT", objective="o",
                     focus=list(focus), scope=scope)
    with execution_budget(make_settings()):
        return await ComplianceAgent(client).execute(task, context)


async def test_the_user_session_authorizes_every_call():
    seen = []
    result = await run(await manager(), "COMPLIANCE_STATUS", seen=seen,
                       routes={"/api/agent/compliance/status": (200, summary())})
    assert result.status == "SUCCESS"
    assert all(r.headers["Authorization"] == f"Bearer {TOKEN}" for r in seen)
    assert all("X-User-Id" not in r.headers for r in seen)
    assert {e.mock_mode for e in result.evidence} == {False}


async def test_status_counts_and_percentage_are_kept():
    result = await run(await manager(), "COMPLIANCE_STATUS",
                       routes={"/api/agent/compliance/status": (200, summary())})
    assert "40.00%" in result.findings[0].explanation
    assert "active headcount of 6" in result.findings[0].explanation


async def test_a_fraction_instead_of_a_percentage_is_rejected():
    # 0.4 would be read as 0.4%: the counts expose it, nothing is converted silently.
    result = await run(await manager(), "COMPLIANCE_STATUS",
                       routes={"/api/agent/compliance/status": (200, summary(rate=0.4))})
    assert result.status == "ERROR" and not result.findings


async def test_backend_enum_names_and_pifor_evidence_are_accepted():
    body = {"scope": "DIRECT_REPORTS", "referenceDate": "2026-12-10", "employeeId": None,
            "items": [item(status="NonCompliant",
                           source=source("PIFOR_Course_Mapping.csv", 4, "GRCOQ1",
                                         "PIFOR_MAPPING"))]}
    result = await run(await manager(), "OVERDUE_TRAINING",
                       routes={"/api/agent/compliance/overdue-trainings": (200, body)})
    assert result.status == "SUCCESS"
    assert result.findings[0].status == "NON_COMPLIANT"
    assert result.evidence[0].evidence_id == "PIFOR_Course_Mapping.csv#4"


async def test_items_without_evidence_are_rejected():
    record = item()
    del record["source"]
    body = {"scope": "DIRECT_REPORTS", "referenceDate": "2026-12-10", "employeeId": None,
            "items": [record]}
    result = await run(await manager(), "OVERDUE_TRAINING",
                       routes={"/api/agent/compliance/overdue-trainings": (200, body)})
    assert result.status == "ERROR" and not result.findings and not result.evidence


@pytest.mark.parametrize(("status", "expected"), [(403, "FORBIDDEN"), (404, "UNAVAILABLE"),
                                                  (401, "UNAVAILABLE"), (500, "UNAVAILABLE")])
async def test_backend_failures_never_use_mock_data(status, expected):
    result = await run(await manager(), "COMPLIANCE_STATUS",
                       routes={"/api/agent/compliance/status": (status, {})})
    assert result.status == expected
    assert not result.findings and not result.evidence


async def test_specialists_without_a_real_endpoint_are_unavailable():
    context = await manager()
    client = HttpBackendClient(real_settings(), java({}))
    task = AgentTask(task_id="t1", agent="ANALYTICS_AGENT", objective="o",
                     focus=["TRAINING_HOURS"], scope="DIRECT_REPORTS")
    with execution_budget(make_settings()):
        result = await AnalyticsAgent(client).execute(task, context)
    assert result.status == "UNAVAILABLE" and not result.analytics_findings


async def test_analytics_compliance_metrics_use_the_backend_calculation():
    seen = []
    context = await manager()

    def metrics(request):
        seen.append(request)
        if not request.url.path.endswith("/compliance-metrics"):
            return httpx.Response(404, json={})  # Not implemented by the backend yet.
        query = dict(request.url.params)
        calculation = {"file": "compliance-calculation", "row": None,
                       "recordId": "compliance-metrics", "type": "CALCULATION"}
        return httpx.Response(200, json={
            "query": {"scope": query["scope"], "referenceDate": query["referenceDate"],
                      "startDate": query["startDate"], "endDate": query["endDate"],
                      "businessUnit": None, "population": None, "employeeId": None},
            "metrics": [
                {"metric": "EMPLOYEE_COMPLIANCE_RATE", "value": 40.0, "numerator": 2,
                 "denominator": 5, "source": calculation},
                {"metric": "TRAINING_COMPLIANCE_RATE", "value": 50.0, "numerator": 4,
                 "denominator": 8, "source": calculation},
                {"metric": "OBLIGATION_COMPLIANCE_RATE", "value": 50.0, "numerator": 5,
                 "denominator": 10, "source": calculation},
                {"metric": "UNRESOLVED_EMPLOYEES", "value": 0, "numerator": None,
                 "denominator": None, "source": calculation},
            ]})

    client = HttpBackendClient(real_settings(), httpx.MockTransport(metrics))
    task = AgentTask(task_id="t1", agent="ANALYTICS_AGENT", objective="o",
                     focus=["COMPLIANCE_METRICS"], scope="DIRECT_REPORTS")
    with execution_budget(make_settings()):
        result = await AnalyticsAgent(client).execute(task, context)
    # The evidence endpoint does not exist yet: the rate is kept and the gap is stated.
    assert result.status == "PARTIAL"
    assert seen[0].url.path == "/api/agent/analytics/compliance-metrics"
    rate = next(f for f in result.analytics_findings if f.metric == "EMPLOYEE_COMPLIANCE_RATE")
    assert (rate.value, rate.numerator, rate.denominator) == (40.0, 2, 5)


async def test_execute_endpoint_in_real_mode(real_app, client):
    """/execute with a fixed plan: the session, the specialist and the backend, no model."""
    app, body, calls = real_app
    seen = []
    backend = java({"/api/agent/compliance/status": (200, summary())}, seen)

    class Planner:
        async def plan(self, question, user_context):
            from tests.test_orchestration import plan_of, task
            return plan_of(task("t1", "COMPLIANCE_AGENT", scope="DIRECT_REPORTS",
                                focus=["COMPLIANCE_STATUS"]))

    workflow = build_workflow(
        Planner(), create_specialists(HttpBackendClient(real_settings(), backend))
    )
    app.dependency_overrides[get_workflow] = lambda: workflow
    response = await client.post("/api/ai/execute", json={"question": "Team rate?"},
                                 headers={"Authorization": f"Bearer {TOKEN}"})
    data = response.json()
    assert response.status_code == 200, data
    assert data["overall_status"] == "SUCCESS" and data["mock_mode"] is False
    assert [r.headers["Authorization"] for r in seen] == [f"Bearer {TOKEN}"]
    assert TOKEN not in json.dumps(data)


def test_synthetic_identity_stays_in_mock_mode():
    context = synthetic_user_context(UserRole.MANAGER)
    assert context.backend_token is None
    assert SecretStr("x").get_secret_value() == "x"
    assert Provider and make_service  # Shared helpers stay importable.
