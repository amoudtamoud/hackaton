import json

import httpx
import pytest

from app.agents.learning_agent import LearningAgent
from app.agents.master_agent import MasterAgent
from app.clients import create_backend_client
from app.clients.backend_client import (
    LEARNING_ENDPOINTS,
    BackendUnavailableError,
    HttpBackendClient,
)
from app.clients.mock_learning_client import LEARNING_FIXTURE_FILE, MockLearningClient
from app.core.execution_budget import execution_budget
from app.core.user_context import synthetic_user_context
from app.graph.workflow import build_workflow, create_specialists, get_workflow, run_execution
from app.schemas.agent import (
    AgentTask,
    AgentType,
    DataScope,
    LearningConstraints,
    LearningFocus,
    UserRole,
)
from app.schemas.execution import AgentResult
from app.tools import learning_tools as tools
from tests.llm_fakes import (
    SessionClient,
    USER_TOKEN,
    Provider,
    completion,
    make_service,
    make_settings,
)

EMPLOYEE = synthetic_user_context(UserRole.EMPLOYEE)
MANAGER = synthetic_user_context(UserRole.MANAGER)
TRAINING = synthetic_user_context(UserRole.TRAINING)
FIXTURE = json.loads(LEARNING_FIXTURE_FILE.read_text(encoding="utf-8"))
AI = {"learning_goal": "artificial intelligence", "keywords": ["AI", "machine learning"]}


@pytest.fixture
def budget():
    with execution_budget(make_settings()) as current:
        yield current


async def run(context, *focus, scope="PERSONAL", target=None, client=None, **wishes):
    task = AgentTask(
        task_id="t1",
        agent="LEARNING_AGENT",
        objective="o",
        scope=scope,
        focus=list(focus),
        target_employee=target,
        learning=LearningConstraints(**wishes),
    )
    return await LearningAgent(client or MockLearningClient()).execute(task, context)


async def team(target, *focus, **options):
    return await run(MANAGER, *focus, scope="DIRECT_REPORTS", target=target, **options)


def client_with(tmp_path, change):
    data = json.loads(json.dumps(FIXTURE))
    change(data)
    file = tmp_path / "learning.json"
    file.write_text(json.dumps(data), encoding="utf-8")
    return MockLearningClient(learning_file=file)


# --- Fixture -----------------------------------------------------------------------------


def test_fixture_is_synthetic_and_complete():
    catalogue = FIXTURE["catalogue"]
    assert FIXTURE["notice"].startswith("MOCK")
    assert len(catalogue) >= 15
    assert len({c["provider"] for c in catalogue}) == 3
    assert {c["active"] for c in catalogue} == {True, False}
    assert all("learning.example" in (c["externalUrl"] or "learning.example") for c in catalogue)
    sources = [
        item["source"]
        for section in FIXTURE.values()
        if isinstance(section, list)
        for item in section
    ]
    assert all(s["recordId"].startswith("MOCK-") for s in sources)
    assert len({(s["file"], s["row"]) for s in sources}) == len(sources)


# --- Recommendations and plans -----------------------------------------------------------


async def test_free_plan_within_six_hours(budget):
    result = await run(EMPLOYEE, "RECOMMENDATIONS", **AI, free_only=True, max_duration_hours=6)

    plan = result.learning.learning_plan
    courses = plan.ordered_course_recommendations
    assert result.status == "SUCCESS"
    assert [c.course_id for c in courses] == ["CRS-002", "CRS-003", "CRS-004"]
    assert plan.total_duration_hours == 5.5
    assert plan.remaining_time_budget == 0.5
    assert plan.total_cost_eur == 0
    assert all(c.approval_required is False and c.cost_eur == 0 for c in courses)
    assert [c.platform_access for c in courses] == ["ACTIVE", "ACTIVE", "UNKNOWN"]
    assert (budget.llm_calls, budget.tool_calls) == (0, 1)


async def test_mandatory_training_comes_before_recommendations(budget):
    result = await run(EMPLOYEE, "RECOMMENDATIONS", **AI)

    mandatory = result.learning.mandatory_priorities
    assert [m.title for m in mandatory] == [
        "Information Security Essentials",
        "Data Protection Fundamentals",
        "Responsible Artificial Intelligence",
        "Statistics Refresher",
    ]
    actions = [a.action for a in result.recommended_actions]
    assert actions[0] == (
        "Complete the mandatory assignment due on 2026-12-10 before any recommended course"
    )
    assert actions[-1].startswith("First complete the 4 open mandatory item(s)")


async def test_obligation_for_a_deactivated_course_remains(budget):
    result = await team("synthetic-004", "RECOMMENDATIONS", learning_goal="communication")

    (item,) = result.learning.mandatory_priorities
    assert item.title == "Workplace Safety"
    assert "obligation remains" in item.limitations[0]
    offered = result.learning.learning_plan.ordered_course_recommendations
    assert "Workplace Safety" not in {c.title for c in offered}


async def test_paid_course_explains_the_approval_without_requesting_it(budget):
    result = await run(
        EMPLOYEE,
        "RECOMMENDATIONS",
        learning_goal="cloud architecture",
        max_cost_eur=200,
    )

    plan = result.learning.learning_plan
    assert plan.total_cost_eur == 120
    assert "MANAGER -> TRAINING -> FINANCE" in plan.recommended_next_action
    assert "confirm access" in plan.recommended_next_action.lower()
    assert "approval-policy:MOCK-POLICY-1" in plan.evidence_references


async def test_no_eligible_course_is_explained(budget):
    result = await run(EMPLOYEE, "RECOMMENDATIONS", learning_goal="pottery", free_only=True)

    assert result.status == "NO_DATA"
    assert result.learning is None
    assert any("No condition was relaxed" in note for note in result.limitations)
    assert any("not related to the learning goal" in note for note in result.limitations)


async def test_missing_profile_data_is_stated(budget):
    result = await team("synthetic-005", "RECOMMENDATIONS", **AI)

    course = result.learning.learning_plan.ordered_course_recommendations[0]
    assert result.status == "SUCCESS"
    assert {c.criterion for c in course.score_breakdown if c.points is None} >= {"LEARNING_GAP"}
    assert any("learning gap" in note for note in result.limitations)


# --- Paths, certifications, access, history and search -----------------------------------


async def test_path_progress_three_of_five(budget):
    result = await run(EMPLOYEE, "LEARNING_PATH")

    (path,) = result.learning.learning_paths
    assert (path.completed_mandatory_modules, path.total_mandatory_modules) == (3, 5)
    assert path.display_progress == "60.00%"
    assert path.optional_modules == 1
    remaining = path.remaining_mandatory_modules
    assert [m.title for m in remaining] == [
        "Responsible Artificial Intelligence",
        "Statistics Refresher",
    ]
    assert [a.evidence_ids for a in result.recommended_actions] == [
        m.evidence_references for m in remaining
    ]
    assert [t.name for t in result.tools_executed] == ["get_learning_paths"]


async def test_path_progress_five_of_five(budget):
    result = await team("synthetic-002", "LEARNING_PATH")

    (path,) = result.learning.learning_paths
    assert path.display_progress == "100.00%"
    assert path.remaining_mandatory_modules == []
    assert result.recommended_actions == []


async def test_path_without_mandatory_modules(budget):
    result = await team("synthetic-003", "LEARNING_PATH")

    (path,) = result.learning.learning_paths
    assert (path.progress_percent, path.display_progress) == (None, "N/A")
    assert path.validation_issues


async def test_repeated_mandatory_module_counts_once(budget, tmp_path):
    def repeat(data):
        first = data["pathModules"][0]
        copy = first["source"] | {"row": 99, "recordId": "MOCK-LP-0099"}
        data["pathModules"].append(first | {"position": 9, "source": copy})

    result = await run(EMPLOYEE, "LEARNING_PATH", client=client_with(tmp_path, repeat))

    (path,) = result.learning.learning_paths
    assert path.total_mandatory_modules == 5
    assert any("counted once" in issue for issue in path.validation_issues)


async def test_validated_renewal_replaces_the_expired_certification(budget):
    result = await run(EMPLOYEE, "CERTIFICATIONS")

    (item,) = result.learning.certifications
    assert (item.certification_id, item.state) == ("CERT-03", "VALID")
    assert result.recommended_actions == []
    assert any("validated renewal" in note for note in result.limitations)


async def test_unvalidated_renewal_changes_nothing(budget):
    result = await team("synthetic-003", "CERTIFICATIONS")

    (item,) = result.learning.certifications
    assert (item.certification_id, item.state) == ("CERT-04", "EXPIRED")
    assert item.renewal_course_id == "CRS-010"


async def test_access_states(budget):
    own = await run(EMPLOYEE, "PLATFORM_ACCESS")
    other = await team("synthetic-002", "PLATFORM_ACCESS")

    def states(result):
        return {a.provider: a.status for a in result.learning.platform_access}

    # There is activity on PLURALSIGHT, which proves nothing about the entitlement.
    assert states(own) == {"IFCAM": "ACTIVE", "LINKEDIN": "ACTIVE", "PLURALSIGHT": "UNKNOWN"}
    assert states(other)["LINKEDIN"] == "INACTIVE"
    unknown = own.learning.platform_access[-1]
    assert unknown.evidence_references == []
    assert "does not prove access" in unknown.explanation


async def test_history_keeps_missing_hours_unknown(budget):
    result = await run(EMPLOYEE, "LEARNING_HISTORY")

    hours = {h.title: h.observed_hours for h in result.learning.learning_history}
    assert hours["Data Literacy"] is None
    assert "1 learning record(s) have no observed hours" in result.limitations
    # Only what was asked for.
    assert result.learning.mandatory_priorities == []


async def test_catalogue_search_needs_no_employee(budget):
    result = await run(TRAINING, "COURSE_SEARCH", scope="COMPANY", keywords=["cloud"])

    assert result.learning.employee_id is None
    assert {c.course_id for c in result.learning.courses} == {"CRS-011", "CRS-019"}
    assert [t.name for t in result.tools_executed] == ["search_training_catalogue"]


async def test_missing_topic_makes_the_answer_partial(budget):
    result = await team("synthetic-005", "LEARNING_PATH", "RECOMMENDATIONS", **AI)

    assert result.status == "PARTIAL"
    assert "No learning path is assigned" in result.limitations


# --- Budget and evidence -----------------------------------------------------------------


@pytest.mark.parametrize("focus", [[f] for f in LearningFocus] + [list(LearningFocus)])
async def test_every_topic_fits_the_budget_and_cites_its_evidence(budget, focus):
    result = await team("sam example", *focus)

    assert result.status == "SUCCESS"
    assert result.target_employee_id == result.learning.employee_id == "synthetic-003"
    assert budget.tool_calls == 2  # Identity, then one learning call.
    known = {e.evidence_id for e in result.evidence}
    assert result.learning.evidence_references() <= known
    assert all(e.mock_mode for e in result.evidence)
    assert {a.employee_id for a in result.recommended_actions} <= {"synthetic-003"}


async def test_exhausted_tool_budget_returns_no_data():
    with execution_budget(make_settings(max_tool_calls=1)):
        result = await team("sam example", "RECOMMENDATIONS")

    assert result.learning is None
    assert result.status == "ERROR"
    assert any("limit reached" in note for note in result.limitations)


async def test_result_citing_unknown_evidence_is_invalid(budget):
    result = await run(EMPLOYEE, "LEARNING_PATH")

    with pytest.raises(ValueError, match="missing evidence"):
        AgentResult.model_validate(result.model_dump() | {"evidence": []})


# --- Authorization -----------------------------------------------------------------------


async def test_finance_has_no_access(budget):
    result = await run(synthetic_user_context(UserRole.FINANCE), "RECOMMENDATIONS")

    assert result.status == "FORBIDDEN"
    assert budget.tool_calls == 0


async def test_employee_cannot_ask_about_a_colleague(budget):
    wider = await run(EMPLOYEE, "LEARNING_PATH", scope="DIRECT_REPORTS", target="Sam Example")
    personal = await run(EMPLOYEE, "LEARNING_PATH", target="Sam Example")

    assert (wider.status, personal.status) == ("FORBIDDEN", "NO_DATA")
    assert wider.learning is personal.learning is None


async def test_unauthorized_employee_is_like_an_unknown_one(budget):
    foreign = await team("synthetic-201", "RECOMMENDATIONS")
    unknown = await team("synthetic-777", "RECOMMENDATIONS")

    assert foreign.status == unknown.status == "NO_DATA"
    assert foreign.limitations == unknown.limitations


async def test_ambiguous_employee_needs_clarification(budget):
    result = await team("Alex Example", "RECOMMENDATIONS")

    assert result.status == "CLARIFICATION_REQUIRED"
    assert len(result.candidates) == 2
    assert result.learning is None


@pytest.mark.parametrize("focus", [f for f in LearningFocus if f != "COURSE_SEARCH"])
async def test_group_question_never_returns_team_data(budget, focus):
    result = await run(MANAGER, focus, scope="DIRECT_REPORTS")

    assert result.status == "CLARIFICATION_REQUIRED"
    assert budget.tool_calls == 0


# --- HTTP backend ------------------------------------------------------------------------


def http_client(handler):
    return SessionClient(
        make_settings(mock_backend=False, backend_base_url="http://b"),
        transport=httpx.MockTransport(handler),
    )


async def mock_body(name, scope=DataScope.PERSONAL, context=EMPLOYEE, employee_id=None):
    response = await getattr(MockLearningClient(), f"get_{name}")(context, scope, employee_id)
    return response.model_dump(mode="json", by_alias=True)


@pytest.mark.parametrize(
    ("name", "endpoint"),
    [
        ("learning_profile", "learning_profile"),
        ("learning_history", "learning_history"),
        ("learning_paths", "learning_paths"),
        ("certifications", "certifications"),
        ("platform_access", "platform_access"),
    ],
)
async def test_http_tools_use_the_contract(name, endpoint):
    body = await mock_body(name)
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=body)

    await getattr(tools, f"get_{name}")(http_client(handler), EMPLOYEE, DataScope.PERSONAL)

    (request,) = seen
    assert request.url.path == "/api/agent/learning" + LEARNING_ENDPOINTS[endpoint]
    assert dict(request.url.params) == {"scope": "PERSONAL", "referenceDate": "2026-12-10"}
    assert request.headers["Authorization"] == f"Bearer {USER_TOKEN}"
    assert "X-User-Id" not in request.headers


async def test_http_context_gives_the_same_plan(budget):
    body = await mock_body("learning_recommendations_context")
    client = http_client(lambda request: httpx.Response(200, json=body))

    result = await run(EMPLOYEE, "RECOMMENDATIONS", client=client, **AI, max_duration_hours=6)

    assert result.status == "SUCCESS"
    assert not result.summary.startswith("MOCK")
    assert {e.mock_mode for e in result.evidence} == {False}


async def test_http_search_sends_the_constraints(budget):
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(503)

    result = await run(
        TRAINING,
        "COURSE_SEARCH",
        scope="COMPANY",
        client=http_client(handler),
        keywords=["cloud", "java"],
        free_only=True,
        max_duration_hours=2,
    )

    assert result.status == "UNAVAILABLE"
    assert seen[0]["keywords"] == "cloud,java"
    assert (seen[0]["freeOnly"], seen[0]["maxDurationHours"]) == ("true", "2.0")


def wrong_progress(body):
    body["paths"][0]["progressPercent"] = 80


def wrong_count(body):
    body["paths"][0]["completedMandatory"] = 4


def other_employee(body):
    body["paths"][0]["employeeId"] = "synthetic-002"


def other_scope(body):
    body["scope"] = "COMPANY"


@pytest.mark.parametrize("corrupt", [wrong_progress, wrong_count, other_employee, other_scope])
async def test_invalid_backend_answer_is_rejected(budget, corrupt):
    body = await mock_body("learning_paths")
    corrupt(body)
    client = http_client(lambda request: httpx.Response(200, json=body))

    result = await run(EMPLOYEE, "LEARNING_PATH", client=client)

    assert result.status == "ERROR"
    assert result.learning is None


@pytest.mark.parametrize(
    ("status", "expected"), [(403, "FORBIDDEN"), (404, "UNAVAILABLE"), (500, "UNAVAILABLE")]
)
async def test_backend_failure_is_reported_without_synthetic_data(budget, status, expected):
    client = http_client(lambda request: httpx.Response(status, text="secret detail"))

    result = await run(EMPLOYEE, "RECOMMENDATIONS", client=client)

    assert result.status == expected
    assert result.learning is None
    assert "secret detail" not in result.model_dump_json()


async def test_mock_does_not_ignore_active_business_filters():
    context = EMPLOYEE.model_copy(update={"business_filters": {"business_unit": "X"}})

    with pytest.raises(BackendUnavailableError):
        await MockLearningClient().get_learning_paths(context, DataScope.PERSONAL)


# --- Workflow and API --------------------------------------------------------------------


def planned(focus, scope="PERSONAL", learning=None, **fields):
    task = {
        "task_id": "t1",
        "agent": "LEARNING_AGENT",
        "objective": "o",
        "learning_focus": [focus],
    }
    if learning is not None:
        task["learning"] = learning
    content = {"intent": "i", "status": "READY", "requested_scope": scope, "tasks": [task]}
    return Provider(completion(json.dumps(content | fields)))


def workflow_for(provider, specialists=None):
    client = create_backend_client(make_settings(mock_backend=True))
    return build_workflow(
        MasterAgent(make_service(provider)), specialists or create_specialists(client)
    )


async def test_constraints_reach_the_specialist_with_one_llm_call(budget):
    wishes = AI | {"max_duration_hours": 6, "free_only": True, "max_cost_eur": None}

    plan, (result,) = await run_execution(
        workflow_for(planned("RECOMMENDATIONS", learning=wishes)),
        "I want to learn artificial intelligence in six hours using free courses.",
        EMPLOYEE,
    )

    assert plan.execution_mode == "SINGLE"
    assert plan.tasks[0].learning.max_duration_hours == 6
    assert plan.tasks[0].learning.exclude_completed is True
    assert result.learning.learning_plan.total_duration_hours <= 6
    assert budget.llm_calls == 1


async def test_placeholders_of_the_model_are_not_constraints(budget):
    wishes = {"learning_goal": " ", "max_duration_hours": 0, "max_results": 0, "keywords": [""]}

    plan, _ = await run_execution(
        workflow_for(planned("RECOMMENDATIONS", learning=wishes)), "What should I learn?", EMPLOYEE
    )

    assert plan.tasks[0].learning == LearningConstraints()


async def test_named_employee_with_a_subject_needs_no_clarification(budget):
    provider = planned(
        "RECOMMENDATIONS",
        scope="NAMED_EMPLOYEE",
        learning={"learning_goal": "Python"},
        target_employee="Sam Example",
        names=[{"text": "Python", "kind": "OTHER"}],
    )

    plan, (result,) = await run_execution(
        workflow_for(provider), "Recommend Python courses for Sam Example", MANAGER
    )

    assert plan.status == "READY"
    assert result.target_employee_id == "synthetic-003"


async def test_missed_name_never_returns_team_data(budget):
    provider = planned("RECOMMENDATIONS", scope="DIRECT_REPORTS")

    _, (result,) = await run_execution(
        workflow_for(provider), "recommend courses for sam", MANAGER
    )

    assert result.status == "CLARIFICATION_REQUIRED"
    assert result.learning is None


@pytest.mark.parametrize("target", [None, "Sam Example"])
async def test_result_about_someone_else_is_discarded(budget, target):
    other = await team("synthetic-002", "LEARNING_PATH")

    class Faulty:
        name = AgentType.LEARNING

        async def execute(self, task, user_context, upstream=()):
            return AgentResult(
                **(other.model_dump() | {"task_id": "t1", "target_employee_id": "synthetic-003"})
            )

    provider = planned(
        "LEARNING_PATH", "NAMED_EMPLOYEE" if target else "PERSONAL", target_employee=target
    )

    _, (result,) = await run_execution(
        workflow_for(provider, {AgentType.LEARNING: Faulty()}), "Path of Sam Example", MANAGER
    )

    assert result.status == "ERROR"
    assert result.learning is None


async def test_execute_endpoint(app, client):
    app.dependency_overrides[get_workflow] = lambda: workflow_for(planned("LEARNING_PATH"))

    response = await client.post("/api/ai/execute", json={"question": "What is my progress?"})

    body = response.json()
    assert response.status_code == 200
    # The development user is a manager without any learning path.
    assert body["agent_results"][0]["status"] == "NO_DATA"
    assert body["token_usage"]["llm_calls"] == 1


# --- Routing between learning and compliance ---------------------------------------------


def planned_both(**fields):
    tasks = [
        {"task_id": "t1", "agent": "LEARNING_AGENT", "objective": "o"}
        | {"learning_focus": ["LEARNING_PATH"]},
        {"task_id": "t2", "agent": "COMPLIANCE_AGENT", "objective": "o"}
        | {"focus": ["OUTSTANDING_OBLIGATIONS"]},
    ]
    content = {"intent": "i", "status": "READY", "requested_scope": "PERSONAL", "tasks": tasks}
    return Provider(completion(json.dumps(content | fields)))


@pytest.mark.parametrize(
    ("question", "agent"),
    [
        # Mandatory modules of a path are learning.
        ("How far am I in my learning path and which mandatory modules remain?", "LEARNING_AGENT"),
        ("Quels modules obligatoires de mon parcours me reste-t-il ?", "LEARNING_AGENT"),
        ("Que módulos obrigatórios faltam no meu percurso?", "LEARNING_AGENT"),
        ("Which courses do you recommend for my career?", "LEARNING_AGENT"),
        # Mandatory training and deadlines are compliance.
        ("Which mandatory training is overdue?", "COMPLIANCE_AGENT"),
        ("Quelles sont mes formations obligatoires en retard ?", "COMPLIANCE_AGENT"),
        ("Am I compliant, and what are my obligations?", "COMPLIANCE_AGENT"),
    ],
)
async def test_only_the_domain_of_the_question_is_kept(budget, question, agent):
    plan, (result,) = await run_execution(workflow_for(planned_both()), question, EMPLOYEE)

    assert plan.execution_mode == "SINGLE"
    assert plan.selected_agents == [agent]
    assert result.status == "SUCCESS"


@pytest.mark.parametrize(
    "question",
    [
        "Show my learning path progress and my overdue mandatory training",
        "Suis-je conforme, et où en est mon parcours ?",
        "What should I do next?",  # Neither domain is mentioned: the plan is left alone.
    ],
)
async def test_combined_requests_run_both_agents(budget, question):
    plan, results = await run_execution(workflow_for(planned_both()), question, EMPLOYEE)

    assert plan.selected_agents == ["LEARNING_AGENT", "COMPLIANCE_AGENT"]
    assert plan.execution_mode == "PARALLEL"
    assert [r.status for r in results] == ["SUCCESS"] * 2


async def test_planner_is_told_the_boundary_between_the_domains(budget):
    provider = planned_both()

    await run_execution(workflow_for(provider), "My path?", EMPLOYEE)

    prompt = provider.requests[0]["messages"][0]["content"]
    lines = {line.split(":")[0]: line for line in prompt.splitlines() if "_AGENT: " in line}
    assert "Not for learning paths" in lines["- COMPLIANCE_AGENT"]
    assert "Learning path progress" in lines["- LEARNING_AGENT"]
    assert "explicitly asks" in prompt.replace("\n", " ")
