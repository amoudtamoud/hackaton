"""Data Quality Agent diagnostics on synthetic data.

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

from app.agents.data_quality_agent import DataQualityAgent  # noqa: E402
from app.agents.master_agent import MasterAgent  # noqa: E402
from app.clients.mock_data_quality_client import MockDataQualityClient  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.execution_budget import execution_budget  # noqa: E402
from app.core.llm_errors import LLMError  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.core.user_context import synthetic_user_context  # noqa: E402
from app.graph.workflow import build_workflow, run_execution  # noqa: E402
from app.schemas.agent import (  # noqa: E402
    AgentTask,
    AgentType,
    RecordReference,
    UserRole,
)
from app.schemas.data_quality import IssueType  # noqa: E402
from app.schemas.execution import AgentResult, AgentResultStatus  # noqa: E402
from app.services.llm_service import get_llm_service  # noqa: E402

def check_synchronization(result: AgentResult) -> bool:
    report = result.data_quality
    if not report or not report.synchronization:
        return False
    cited = {evidence.evidence_id for evidence in result.evidence}
    exceptions = [finding for finding in report.findings if finding.severity != "INFO"]
    return (
        {change.movement_id for change in report.findings if change.changed_fields}
        == {f"M00{number}" for number in range(8)}
        and {finding.issue_type for finding in exceptions} >= {
            IssueType.UNRESOLVED_IDENTITY,
            IssueType.MISSING_INFORMATION,
            IssueType.MANAGER_REFERENCE_ERROR,
            IssueType.UNSUPPORTED_BUSINESS_UNIT,
        }
        and report.evidence_references() <= cited
    )


def check_internalization(result: AgentResult) -> bool:
    movements = result.data_quality.movements if result.data_quality else []
    return (
        len(movements) == 1
        and (movements[0].movement_id, movements[0].movement_type) == ("M002", "INTERNALIZATION")
        and movements[0].external_id_preserved is True
        and {evidence.evidence_type for evidence in result.evidence}
        == {"EMPLOYEE_MOVEMENT", "DIRECTORY_RECORD", "CONTRACT_HISTORY"}
    )


CASES = [
    (
        "A",
        "What changed during the latest directory synchronization and which exceptions require "
        "attention?",
        None,
        check_synchronization,
    ),
    (
        "B",
        "Investigate movement M002 and explain whether the employee's historical learning "
        "identity was preserved.",
        RecordReference(movement_id="M002"),
        check_internalization,
    ),
]


async def main(live: bool, only: str | None) -> int:
    # INFO shows which check asked for a clarification; it never logs the question.
    configure_logging("INFO")
    settings = get_settings()
    # Always synthetic data, whatever MOCK_BACKEND says.
    agent = DataQualityAgent(MockDataQualityClient())
    context = synthetic_user_context(UserRole.TRAINING)
    failures = 0
    for name, question, record, check in CASES:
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
                    and plan.selected_agents == [AgentType.DATA_QUALITY]
                )
            else:
                task = AgentTask(
                    task_id="t1",
                    agent=AgentType.DATA_QUALITY,
                    objective=question,
                    scope="COMPANY",
                    record=record,
                )
                results = [await agent.execute(task, context)]
        report |= {
            "results": [result.model_dump(mode="json") for result in results],
            "llm_calls": budget.llm_calls,
            "tool_calls": budget.tool_calls,
            "usage": budget.usage().model_dump(),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }
        print(json.dumps(report, indent=2))
        passed = (
            planned_well
            and len(results) == 1
            and results[0].status is AgentResultStatus.SUCCESS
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
