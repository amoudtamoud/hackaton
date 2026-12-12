"""Compliance Agent against the real business backend: Java, PostgreSQL and HTTP.

Requires a running backend whose data was initialized (see README). No LLM call is made: the
specialists run directly, or through /api/ai/execute with a fixed plan instead of the planner.
Every Python figure is compared with the backend's own answer for the same scope and date.

  python scripts/test_java_integration.py --java-url http://localhost:8080
  python scripts/test_java_integration.py --initialize        # initialize the data first
  python scripts/test_java_integration.py --python-url http://localhost:8001

Output contains statuses, counts and rates only: no names, emails, identifiers or tokens.
"""

import argparse
import asyncio
import re
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.analytics_agent import AnalyticsAgent  # noqa: E402
from app.agents.compliance_agent import ComplianceAgent  # noqa: E402
from app.clients import create_backend_client  # noqa: E402
from app.clients.backend_client import HttpBackendClient  # noqa: E402
from app.clients.identity_client import fetch_user_context  # noqa: E402
from app.core.config import Settings, get_settings  # noqa: E402
from app.core.execution_budget import execution_budget  # noqa: E402
from app.graph.workflow import build_workflow, create_specialists, get_workflow  # noqa: E402
from app.main import create_app  # noqa: E402
from app.schemas.agent import AgentTask, ExecutionPlan, agents_of, execution_mode_for  # noqa: E402
from app.schemas.compliance import SourceReference  # noqa: E402
from app.tools.compliance_tools import source_id  # noqa: E402

# Demo sessions of the business application (its README); they are not credentials.
DEMO = {
    "MANAGER": ("adriana.ramos.01875@example.invalid", "Manager"),
    "EMPLOYEE": ("adriana.esteves.00279@example.invalid", "Employee"),
    "TRAINING": ("pedro.almeida.luar.00030@example.invalid", "Training"),
    "FINANCE": ("pedro.almeida.luar.00030@example.invalid", "Finance"),
}
STATUS = re.compile(
    r"Compliance rate (\S+) for an active headcount of (\d+): (\d+) compliant, (\d+) at risk, "
    r"(\d+) non-compliant, (\d+) unresolved, (\d+) not applicable"
)
COUNTS = ["activeHeadcount", "compliant", "atRisk", "nonCompliant", "unresolved", "notApplicable"]


class FixedPlanner:
    """Stands in for the Master Agent, so that no model is called."""

    def __init__(self, tasks):
        self.tasks = tasks

    async def plan(self, question, user_context):
        return ExecutionPlan(
            request_id="java-integration", intent="fixed plan", status="READY",
            execution_mode=execution_mode_for(self.tasks),
            selected_agents=agents_of(self.tasks), tasks=self.tasks,
        )


def task(agent, scope, *focus, target=None):
    return AgentTask(task_id="t1", agent=agent, objective="o", scope=scope, focus=list(focus),
                     target_employee=target)


class Run:
    def __init__(self, java_url, settings):
        self.java = httpx.AsyncClient(base_url=java_url, timeout=120)
        self.reference = {}
        self.settings = settings
        self.tokens = {}
        self.failures = 0
        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: settings
        self.python = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://python", timeout=120
        )

    def check(self, label, passed, detail=""):
        self.failures += not passed
        print(f"  {'PASS' if passed else 'FAIL'}  {label}{f' — {detail}' if detail else ''}")

    async def login(self, role):
        if role not in self.tokens:
            email, java_role = DEMO[role]
            r = await self.java.post("/api/session", json={"email": email, "role": java_role})
            r.raise_for_status()
            self.tokens[role] = r.json()["token"]
        return self.tokens[role]

    async def get(self, role, path, **params):
        token = await self.login(role)
        return await self.java.get(path, params=params,
                                   headers={"Authorization": f"Bearer {token}"})

    async def context(self, role):
        return await fetch_user_context(self.settings, await self.login(role))

    async def specialist(self, role, agent_task):
        context = await self.context(role)
        client = HttpBackendClient(self.settings)
        kind = ComplianceAgent if agent_task.agent == "COMPLIANCE_AGENT" else AnalyticsAgent
        agent = kind(client)
        with execution_budget(self.settings):
            return await agent.execute(agent_task, context)

    async def execute(self, role, question, tasks):
        workflow = build_workflow(FixedPlanner(tasks),
                                  create_specialists(HttpBackendClient(self.settings)))
        self.app.dependency_overrides[get_workflow] = lambda: workflow
        r = await self.python.post("/api/ai/execute", json={"question": question},
                                   headers={"Authorization": f"Bearer {await self.login(role)}"})
        return r.status_code, r.json()


def parsed_status(explanations):
    for text in explanations:
        if m := STATUS.search(text):
            return m.group(1), [int(x) for x in m.groups()[1:]]
    return None, None


def java_rate(summary):
    rate = summary["complianceRate"]
    return "N/A" if rate is None else f"{rate:.2f}%"


async def scenario_status(run, label, role, scope, question):
    java = (await run.get(role, "/api/agent/compliance/status", scope=scope,
                          referenceDate=run.reference[role])).json()
    expected = [java[k] for k in COUNTS]
    print(f"{label}: Java {java['numerator']}/{java['denominator']} = {java_rate(java)}, "
          f"active headcount {java['activeHeadcount']}")
    result = await run.specialist(role, task("COMPLIANCE_AGENT", scope, "COMPLIANCE_STATUS"))
    rate, counts = parsed_status(f.explanation for f in result.findings)
    run.check("specialist equals Java", (rate, counts) == (java_rate(java), expected),
              f"{result.status}, {rate}")
    code, body = await run.execute(role, question,
                                   [task("COMPLIANCE_AGENT", scope, "COMPLIANCE_STATUS")])
    rate, counts = parsed_status(f["statement"] for f in body.get("consolidated_findings", []))
    run.check("/execute equals Java", code == 200 and (rate, counts) == (java_rate(java), expected)
              and body.get("mock_mode") is False, f"{body.get('overall_status')}, {rate}")
    return java


async def main(args):
    settings = Settings(_env_file=None, mock_backend=False, backend_base_url=args.java_url,
                        app_env="development")
    run = Run(args.java_url, settings)
    print("Setup")
    health = await run.java.get("/api/health")
    run.check("Java health", health.status_code == 200)
    python_health = (await run.python.get("/api/ai/health")).json()
    run.check("Python health, real mode", python_health.get("mock_backend") is False
              and type(create_backend_client(settings)) is HttpBackendClient)
    if args.python_url:
        remote = httpx.get(args.python_url.rstrip("/") + "/api/ai/health", timeout=10).json()
        run.check("running Python instance in real mode", remote.get("mock_backend") is False)
    if args.initialize:
        token = await run.login("TRAINING")
        r = await run.java.post("/api/admin/initialize", timeout=900,
                                headers={"Authorization": f"Bearer {token}"})
        run.check("data initialized", r.status_code == 200)
    for role in DEMO:
        context = await run.context(role)
        run.reference[role] = context.reference_date.isoformat()
        run.check(f"{role} session verified by Java", context.role.value == role,
                  f"reference date {context.reference_date}")

    print("\nA. MANAGER: What is my team's compliance rate?")
    team = await scenario_status(run, "team", "MANAGER", "DIRECT_REPORTS",
                                 "What is my team's compliance rate?")
    dashboard = (await run.get("MANAGER", "/api/compliance/team")).json()
    rate = dashboard["summary"]["employeeRate"]
    run.check("dashboard equals agent API",
              (rate["numerator"], rate["denominator"], len(dashboard["items"]))
              == (team["numerator"], team["denominator"], team["activeHeadcount"]),
              f"{rate['numerator']}/{rate['denominator']}, {len(dashboard['items'])} reports")

    print("\nB. MANAGER: Which employees are at risk?")
    java = (await run.get("MANAGER", "/api/agent/compliance/at-risk-employees",
                          scope="DIRECT_REPORTS")).json()
    expected = {e["employeeId"] for e in java["employees"]}
    result = await run.specialist("MANAGER", task("COMPLIANCE_AGENT", "DIRECT_REPORTS",
                                                  "AT_RISK_EMPLOYEES"))
    found = {f.employee_id for f in result.findings if f.employee_id}
    print(f"Java: {len(expected)} employee(s) at risk")
    run.check("specialist lists the same employees", found == expected,
              f"{result.status}, {len(found)} employee(s)")

    print("\nC. EMPLOYEE: What mandatory training do I still need to complete?")
    java = (await run.get("EMPLOYEE", "/api/agent/compliance/obligations",
                          scope="PERSONAL")).json()
    outstanding = {source_id(SourceReference.model_validate(i["source"])) for i in java["items"]
                   if i["completedOn"] is None
                   and not (i["kind"] == "CERTIFICATION" and i["status"] == "COMPLIANT")}
    statuses = sorted({i["status"] for i in java["items"] if i["completedOn"] is None})
    print(f"Java: {len(java['items'])} obligation(s), {len(outstanding)} outstanding {statuses}")
    result = await run.specialist("EMPLOYEE", task("COMPLIANCE_AGENT", "PERSONAL",
                                                   "OUTSTANDING_OBLIGATIONS"))
    cited = {e for f in result.findings for e in f.evidence_ids}
    own = {f.employee_id for f in result.findings}
    run.check("specialist cites the same records", cited == outstanding,
              f"{result.status}, {len(result.findings)} finding(s)")
    user = (await run.context("EMPLOYEE")).user_id
    run.check("only the employee's own records",
              own <= {user} and all(i["employeeId"] == user for i in java["items"]))

    print("\nD. TRAINING: What is the company-wide employee compliance rate?")
    company = await scenario_status(run, "company", "TRAINING", "COMPANY",
                                    "What is the company-wide employee compliance rate?")
    analytics = task("ANALYTICS_AGENT", "COMPANY", "COMPLIANCE_METRICS")
    result = await run.specialist("TRAINING", analytics)
    metric = next((f for f in result.analytics_findings
                   if f.metric == "EMPLOYEE_COMPLIANCE_RATE" and f.finding_type == "KPI_VALUE"),
                  None)
    run.check("Analytics compliance metric equals Java",
              metric is not None
              and (metric.numerator, metric.denominator)
              == (company["numerator"], company["denominator"]),
              f"{result.status}, {metric.display_value if metric else None}")

    print("\nE. FINANCE: AI access")
    code, body = await run.execute("FINANCE", "What is the company compliance rate?",
                                   [task("COMPLIANCE_AGENT", "COMPANY", "COMPLIANCE_STATUS")])
    run.check("assistant refuses Finance", code == 200 and body["overall_status"] == "FORBIDDEN"
              and body["agent_results"] == [], body.get("overall_status"))
    denied = await run.get("FINANCE", "/api/agent/compliance/status", scope="PERSONAL")
    run.check("Java refuses Finance", denied.status_code == 403, str(denied.status_code))

    print("\nF. MANAGER: an employee outside the team")
    everyone = (await run.get("TRAINING", "/api/agent/compliance/obligations",
                              scope="COMPANY")).json()
    team_ids = {i["employeeId"] for i in (await run.get(
        "MANAGER", "/api/agent/compliance/obligations", scope="DIRECT_REPORTS")).json()["items"]}
    manager_id = (await run.context("MANAGER")).user_id
    outsider = next(i["employeeId"] for i in everyone["items"]
                    if i["employeeId"] not in team_ids | {manager_id})
    denied = await run.get("MANAGER", "/api/agent/compliance/status", scope="DIRECT_REPORTS",
                           employeeId=outsider)
    run.check("Java refuses the outsider", denied.status_code == 403, str(denied.status_code))
    result = await run.specialist("MANAGER", task("COMPLIANCE_AGENT", "DIRECT_REPORTS",
                                                  "COMPLIANCE_STATUS", target=outsider))
    leaked = [f for f in result.findings if f.employee_id == outsider] or result.evidence
    run.check("specialist returns nothing about the outsider", not leaked, result.status)

    await run.java.aclose()
    await run.python.aclose()
    print(f"\n{'ALL CHECKS PASSED' if not run.failures else f'{run.failures} CHECK(S) FAILED'}")
    return 1 if run.failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--java-url", default="http://localhost:8080")
    parser.add_argument("--python-url", help="also check a running AI service instance")
    parser.add_argument("--initialize", action="store_true", help="initialize the data first")
    sys.exit(asyncio.run(main(parser.parse_args())))
