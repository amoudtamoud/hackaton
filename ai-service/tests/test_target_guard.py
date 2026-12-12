"""A question about one person must never silently become a question about a team."""

import json

import pytest

from app.agents.master_agent import MasterAgent
from app.core.execution_budget import execution_budget
from app.core.target_guard import has_unreported_name, is_quoted
from app.core.user_context import synthetic_user_context
from app.graph.workflow import build_workflow, run_planning
from app.schemas.agent import UserRole
from tests.llm_fakes import Provider, completion, make_service, make_settings

PERSON = {"text": "Sam Example", "kind": "PERSON"}


async def plan(question, agent="COMPLIANCE_AGENT", role=UserRole.MANAGER, **fields):
    content = {
        "intent": "i",
        "status": "READY",
        "requested_scope": "DIRECT_REPORTS",
        "tasks": [{"task_id": "t1", "agent": agent, "objective": "o"}],
    }
    workflow = build_workflow(
        MasterAgent(make_service(Provider(completion(json.dumps(content | fields)))))
    )
    with execution_budget(make_settings()) as budget:
        result = await run_planning(workflow, question, synthetic_user_context(role))
    assert budget.llm_calls == 1
    return result


@pytest.mark.parametrize("agent", ["COMPLIANCE_AGENT", "ANALYTICS_AGENT"])
@pytest.mark.parametrize(
    ("question", "fields"),
    [
        # The model missed the name entirely.
        ("What must Sam Example still complete?", {}),
        ("Is emp-003 compliant?", {}),
        # It saw the name without making it the target, or misread what it is.
        ("What must Sam Example still complete?", {"names": [PERSON]}),
        ("Is Sam compliant?", {"names": [{"text": "Sam", "kind": "OTHER"}]}),
        ("Is sam example compliant?", {"names": [PERSON | {"text": "sam example"}]}),
        # It extracted only a part of the name, or somebody else.
        ("Is Sam Example compliant?", {"target_employee": "Sam"}),
        (
            "Is Sam Example compliant?",
            {"requested_scope": "NAMED_EMPLOYEE", "target_employee": "Alex Example"},
        ),
        # Several people, or an openly uncertain reading.
        (
            "Compare Sam Example and Robin Sample",
            {
                "requested_scope": "NAMED_EMPLOYEE",
                "target_employee": "Sam Example",
                "names": [PERSON, {"text": "Robin Sample", "kind": "PERSON"}],
            },
        ),
        ("Are they compliant?", {"requested_scope": "UNCERTAIN"}),
        ("Is the new colleague compliant?", {"requested_scope": "NAMED_EMPLOYEE"}),
    ],
)
async def test_uncertain_target_asks_for_clarification(question, fields, agent):
    result = await plan(question, agent, **fields)

    assert result.status == "CLARIFICATION_REQUIRED"
    assert result.clarification_question
    assert result.tasks == []


async def test_missed_lowercase_name_needs_an_explicit_group():
    # Nothing in the spelling reveals the name, and the model quotes no group.
    result = await plan("is sam late?")

    assert result.status == "CLARIFICATION_REQUIRED"


@pytest.mark.parametrize(
    ("question", "fields"),
    [
        ("Who is overdue in my team?", {}),
        ("Qui est en retard dans mon équipe ?", {}),
        (
            "Who in my team has not finished Cyber Basics?",
            {"names": [{"text": "Cyber Basics", "kind": "COURSE"}]},
        ),
    ],
)
async def test_clear_team_questions_are_planned(question, fields):
    result = await plan(question, **fields)

    assert result.status == "READY"
    assert result.tasks[0].target_employee is None


async def test_clear_named_question_is_planned():
    result = await plan(
        "Is Sam Example's training overdue?",
        requested_scope="NAMED_EMPLOYEE",
        target_employee="Sam Example",
        names=[PERSON],
    )

    assert result.tasks[0].target_employee == "Sam Example"


@pytest.mark.parametrize(
    ("agent", "fields"),
    [
        ("ANALYTICS_AGENT", {}),
        ("COMPLIANCE_AGENT", {}),
        # The model was unsure, or took the group for a person.
        ("ANALYTICS_AGENT", {"requested_scope": "UNCERTAIN"}),
        (
            "ANALYTICS_AGENT",
            {
                "requested_scope": "NAMED_EMPLOYEE",
                "target_employee": "the business unit requiring the most attention",
            },
        ),
        (
            "ANALYTICS_AGENT",
            {"requested_scope": "NAMED_EMPLOYEE", "target_employee": "business units"},
        ),
    ],
)
async def test_business_unit_comparison_needs_no_clarification(agent, fields):
    result = await plan(
        "Compare compliance across business units and identify the business unit requiring the "
        "most attention.",
        agent,
        UserRole.TRAINING,
        **({"requested_scope": "COMPANY"} | fields),
    )

    assert result.status == "READY"
    assert result.execution_mode == "SINGLE"
    assert (result.tasks[0].scope, result.tasks[0].target_employee) == ("COMPANY", None)
    assert result.clarification_reason is None


async def test_authorization_comes_before_clarification():
    result = await plan("Is Sam Example late?", role=UserRole.EMPLOYEE, names=[PERSON])

    assert result.status == "FORBIDDEN"


async def test_invented_business_unit_is_not_used_as_a_filter():
    result = await plan(
        "What is the compliance rate of my team?", "ANALYTICS_AGENT", business_unit="Unit Z"
    )

    assert result.status == "CLARIFICATION_REQUIRED"
    assert "business unit" in result.clarification_question


@pytest.mark.parametrize(
    ("question", "suspicious"),
    [
        ("What about Zoé?", True),
        ("Que doit faire Zoé Exemple ?", True),
        ("Was muss Sam Example noch machen? Wie ist der Stand?", True),
        ("Welche Schulungen sind für mein Team überfällig?", False),
        ("What is our training implementation rate in FY2026?", False),
        ("Show KPIs for March. Compare Business Units.", False),
        ("I think I'm late, am I?", False),
    ],
)
def test_names_the_model_did_not_report(question, suspicious):
    assert has_unreported_name(question, []) is suspicious


def test_quotes_ignore_case_and_accents():
    assert is_quoted("Dans mon Équipe", "mon equipe")
    assert not is_quoted("my team", "our team")
    assert not is_quoted("my team", " ")


@pytest.mark.parametrize(
    ("question", "fields", "reason"),
    [
        ("Is Sam Example late?", {}, "UNREPORTED_NAME"),
        ("Is Sam Example late?", {"names": [PERSON]}, "PERSON_WITHOUT_TARGET"),
        ("Is Sam Example late?", {"target_employee": "Alex"}, "TARGET_NOT_IN_QUESTION"),
        ("Is he late?", {"requested_scope": "UNCERTAIN"}, "SCOPE_UNCERTAIN"),
        ("Is he late?", {"requested_scope": "NAMED_EMPLOYEE"}, "TARGET_MISSING"),
        ("Is the training overdue?", {}, "GROUP_NOT_STATED"),
        (
            "Status?",
            {"status": "CLARIFICATION_REQUIRED", "clarification_question": "Which one?"},
            "MODEL_REQUESTED",
        ),
    ],
)
async def test_clarification_reports_its_exact_reason(question, fields, reason):
    result = await plan(question, **fields)

    assert result.status == "CLARIFICATION_REQUIRED"
    assert result.clarification_reason == reason


@pytest.mark.parametrize(
    "question",
    [
        "how many training hours does sam have?",
        "training hours of sam",
        "sam example compliance rate",
        "show sam training hours",
        "what is the compliance of sam in my team?",
        "compare sam with my team",
        "what are sam's hours compared with our employees?",
        "combien d'heures de formation pour karim dans mon équipe ?",
        "heures de formation de karim",
        "taux de conformité de karim benali",
        "wie viele schulungsstunden hat jonas?",
        "Stunden von Jonas in meinem Team",
        "horas de formación de lucia",
        "¿cuántas horas tiene lucia en mi equipo?",
    ],
)
async def test_missed_name_is_found_without_capitals_in_any_supported_language(question):
    result = await plan(question, "ANALYTICS_AGENT")

    assert result.clarification_reason == "UNREPORTED_NAME"


@pytest.mark.parametrize(
    ("question", "target"),
    [
        ("how many training hours does sam example have?", "sam example"),
        ("heures de formation de karim benali", "karim benali"),
        ("wie viele stunden hat jonas beispiel?", "jonas beispiel"),
    ],
)
async def test_reported_lowercase_name_becomes_the_target(question, target):
    result = await plan(
        question,
        "ANALYTICS_AGENT",
        requested_scope="NAMED_EMPLOYEE",
        target_employee=target,
        names=[{"text": target, "kind": "PERSON"}],
    )

    assert result.status == "READY"
    assert result.tasks[0].target_employee == target


@pytest.mark.parametrize(
    ("question", "scope"),
    [
        ("What is the company-wide compliance rate?", "COMPANY"),
        ("Which business units have the lowest implementation rate?", "COMPANY"),
        ("Quel est le taux de conformité de l'entreprise ?", "COMPANY"),
        ("Compare la conformité entre les unités organisationnelles", "COMPANY"),
        ("Vergleiche die Compliance der Geschäftsbereiche", "COMPANY"),
        ("Compara el cumplimiento entre las unidades de negocio", "COMPANY"),
        ("What is the average training time in my team?", "DIRECT_REPORTS"),
        ("Quelle est la moyenne d'heures de mon équipe ?", "DIRECT_REPORTS"),
        # One person, or two different groups: the code must not choose.
        ("Is the new colleague in my team compliant?", None),
        ("Compare my team with the company", None),
        ("What is the rate?", None),
    ],
)
async def test_uncertain_scope_is_resolved_only_by_an_explicit_group(question, scope):
    result = await plan(
        question, "ANALYTICS_AGENT", UserRole.TRAINING, requested_scope="UNCERTAIN"
    )

    if scope is None:
        assert result.status == "CLARIFICATION_REQUIRED"
    else:
        assert [t.scope for t in result.tasks] == [scope]


@pytest.mark.parametrize(
    "question",
    [
        "What is our training implementation rate and how many approved requests have no "
        "recorded activity?",
        "Show the KPI overview",
        "How many training hours were completed between March and June 2026?",
        "Which employees in my team are at risk and why?",
        "Completion of cybersecurity training in our company",
        "Quel est notre taux de mise en œuvre des formations ?",
        "Wie hoch ist unsere Umsetzungsquote?",
    ],
)
def test_aggregate_questions_are_not_taken_for_names(question):
    assert not has_unreported_name(question, [])


@pytest.mark.parametrize(
    "fields",
    [
        {"requested_scope": "UNCERTAIN"},
        {"requested_scope": "NAMED_EMPLOYEE", "target_employee": "everyone in the company"},
    ],
)
async def test_corrected_scope_is_still_authorized(fields):
    result = await plan(
        "Compare the compliance of everyone in the company", "ANALYTICS_AGENT", **fields
    )

    assert result.status == "FORBIDDEN"


@pytest.mark.parametrize(
    "question",
    [
        "Show total training hours, average hours and individual participations.",
        "Explain the training indicators and compliance, identify the main risks and recommend "
        "corrective actions.",
        "Which certifications in the organization are approaching expiry?",
    ],
)
def test_ordinary_questions_name_nobody(question):
    assert not has_unreported_name(question, [])
