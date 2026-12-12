"""Analytics Agent diagnostics on synthetic data.

Default: run the specialist directly, without any LLM call.
--live: run two end-to-end questions, with one real LLM planning call each.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.analytics_agent import AnalyticsAgent  # noqa: E402
from app.agents.master_agent import MasterAgent  # noqa: E402
from app.clients.mock_analytics_client import MockAnalyticsClient  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.execution_budget import execution_budget  # noqa: E402
from app.core.llm_errors import LLMError  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.core.user_context import synthetic_user_context  # noqa: E402
from app.graph.workflow import build_workflow, run_execution  # noqa: E402
from app.schemas.agent import AgentTask, AgentType, AnalyticsFocus, UserRole  # noqa: E402
from app.schemas.analytics import AnalyticalFinding  # noqa: E402
from app.schemas.execution import AgentResult, AgentResultStatus  # noqa: E402
from app.services.llm_service import get_llm_service  # noqa: E402


def finding_of(result: AgentResult, kind: str) -> AnalyticalFinding | None:
    return next((f for f in result.analytics_findings if f.finding_type == kind), None)


def check_implementation(result: AgentResult) -> bool:
    gap = finding_of(result, "LOW_IMPLEMENTATION")
    return (
        gap is not None
        and (gap.display_value, gap.numerator, gap.denominator) == ("50.00%", 20, 40)
        and len(gap.contributing_records) == 20
    )


def check_business_units(result: AgentResult) -> bool:
    rates = {
        f.subject: (f.numerator, f.denominator)
        for f in result.analytics_findings
        if f.finding_type == "BUSINESS_UNIT_DIFFERENCE"
    }
    risk = finding_of(result, "COMPLIANCE_RISK")
    return (
        rates
        == {
            "Synthetic Unit A": (8, 10),
            "Synthetic Unit B": (1, 2),
            "Synthetic Unit C": (3, 4),
            "Synthetic Unit D": (3, 3),
            "Unknown": (0, 0),
        }
        and risk is not None
        and risk.subject == "Synthetic Unit B"
        and bool(risk.evidence_references and risk.recommended_actions)
    )


CASES = [
    (
        "A",
        "What is our training implementation rate and how many approved requests have no "
        "recorded activity?",
        AnalyticsFocus.IMPLEMENTATION_RATE,
        check_implementation,
    ),
    (
        "B",
        "Compare compliance across business units and identify the business unit requiring the "
        "most attention.",
        AnalyticsFocus.COMPLIANCE_BY_BUSINESS_UNIT,
        check_business_units,
    ),
]


async def main(live: bool, only: str | None) -> int:
    # INFO shows which check asked for a clarification; it never logs the question.
    configure_logging("INFO")
    settings = get_settings()
    # Always synthetic data, whatever MOCK_BACKEND says.
    agent = AnalyticsAgent(MockAnalyticsClient())
    context = synthetic_user_context(UserRole.TRAINING)
    failures = 0
    for name, question, focus, check in CASES:
        if only not in (None, name):
            continue
        report = {"question": question}
        planned_well = True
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
                planned_well = (
                    plan.execution_mode == "SINGLE"
                    and plan.selected_agents == [AgentType.ANALYTICS]
                    and plan.tasks[0].scope == "COMPANY"
                    and plan.tasks[0].target_employee is None
                )
            else:
                task = AgentTask(
                    task_id="t1", agent=AgentType.ANALYTICS, objective=question, focus=[focus]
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
            planned_well
            and len(results) == 1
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
    parser.add_argument("--only", choices=["A", "B"], help="run a single test")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.live, args.only)))
