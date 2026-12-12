"""Compliance Agent diagnostics on synthetic data.

Default: run the specialist directly, without any LLM call.
--live: run two end-to-end questions, with one real LLM planning call each.
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.compliance_agent import ComplianceAgent  # noqa: E402
from app.agents.master_agent import MasterAgent  # noqa: E402
from app.clients.mock_backend_client import MockBackendClient  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.execution_budget import execution_budget  # noqa: E402
from app.core.llm_errors import LLMError  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.core.user_context import synthetic_user_context  # noqa: E402
from app.graph.workflow import build_workflow, run_execution  # noqa: E402
from app.schemas.agent import AgentTask, AgentType, ComplianceFocus, UserRole  # noqa: E402
from app.schemas.execution import AgentResult, AgentResultStatus  # noqa: E402
from app.services.llm_service import get_llm_service  # noqa: E402


def check_at_risk(result: AgentResult) -> bool:
    at_risk = {f.employee_id for f in result.findings if f.status == "AT_RISK"}
    return at_risk == {"synthetic-employee", "synthetic-002"}


def check_next_training(result: AgentResult) -> bool:
    items = [finding for finding in result.findings if finding.title]
    return (
        bool(items)
        and all(finding.employee_id == "synthetic-employee" for finding in items)
        and items[0].title == "Information Security Essentials"
        and items[0].due_date == date(2026, 12, 10)
    )


CASES = [
    (
        "A",
        UserRole.MANAGER,
        "Which employees in my team are at risk and why?",
        ComplianceFocus.AT_RISK_EMPLOYEES,
        check_at_risk,
    ),
    (
        "B",
        UserRole.EMPLOYEE,
        "What mandatory training should I complete next?",
        ComplianceFocus.OUTSTANDING_OBLIGATIONS,
        check_next_training,
    ),
]


async def main(live: bool) -> int:
    configure_logging("WARNING")
    settings = get_settings()
    # Always synthetic data, whatever MOCK_BACKEND says.
    agent = ComplianceAgent(MockBackendClient())
    failures = 0
    for name, role, question, focus, check in CASES:
        context = synthetic_user_context(role)
        report = {"question": question}
        started = time.perf_counter()
        with execution_budget(settings) as budget:
            if live:
                workflow = build_workflow(MasterAgent(get_llm_service()), {agent.name: agent})
                try:
                    plan, results = await run_execution(workflow, question, context)
                except LLMError as exc:
                    # Stop: the next call would probably fail too, and still use quota.
                    print(f"TEST {name} FAILED - {exc.code}: {exc.message}")
                    return 1
                report["plan"] = plan.model_dump(mode="json")
            else:
                task = AgentTask(
                    task_id="t1", agent=AgentType.COMPLIANCE, objective=question, focus=[focus]
                )
                results = [await agent.execute(task, context)]
        report |= {
            "results": [result.model_dump(mode="json") for result in results],
            "llm_calls": budget.llm_calls,
            "usage": budget.usage().model_dump(),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }
        print(json.dumps(report, indent=2))
        passed = (
            len(results) == 1
            and results[0].status is AgentResultStatus.SUCCESS
            and bool(results[0].evidence and results[0].recommended_actions)
            and check(results[0])
        )
        failures += not passed
        print(f"TEST {name} {'PASSED' if passed else 'FAILED'} ({'live' if live else 'direct'})\n")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--live", action="store_true", help="make two real LLM calls")
    sys.exit(asyncio.run(main(parser.parse_args().live)))
