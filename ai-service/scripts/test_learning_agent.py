"""Learning Agent diagnostics on synthetic data.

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

from app.agents.learning_agent import LearningAgent  # noqa: E402
from app.agents.master_agent import MasterAgent  # noqa: E402
from app.clients.mock_learning_client import MockLearningClient  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.execution_budget import execution_budget  # noqa: E402
from app.core.llm_errors import LLMError  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.core.user_context import synthetic_user_context  # noqa: E402
from app.graph.workflow import build_workflow, run_execution  # noqa: E402
from app.schemas.agent import (  # noqa: E402
    AgentTask,
    AgentType,
    LearningConstraints,
    LearningFocus,
    UserRole,
)
from app.schemas.execution import AgentResult, AgentResultStatus  # noqa: E402
from app.services.llm_service import get_llm_service  # noqa: E402
from app.services.recommendation_service import load_synonyms  # noqa: E402

# Active and free courses of the fixture about artificial intelligence.
ELIGIBLE = {"CRS-002", "CRS-003", "CRS-004", "CRS-016"}


def check_plan(result: AgentResult) -> bool:
    plan = result.learning and result.learning.learning_plan
    if not plan:
        return False
    courses = plan.ordered_course_recommendations
    return (
        {c.course_id for c in courses} <= ELIGIBLE
        and plan.total_cost_eur == 0
        and plan.total_duration_hours <= 6
        and all(c.recommendation_reason and c.evidence_references for c in courses)
    )


def check_path(result: AgentResult) -> bool:
    paths = result.learning.learning_paths if result.learning else []
    return (
        len(paths) == 1
        and (paths[0].completed_mandatory_modules, paths[0].total_mandatory_modules) == (3, 5)
        and paths[0].display_progress == "60.00%"
        and [m.title for m in paths[0].remaining_mandatory_modules]
        == ["Responsible Artificial Intelligence", "Statistics Refresher"]
        and all(m.evidence_references for m in paths[0].remaining_mandatory_modules)
    )


CASES = [
    (
        "A",
        "I am a Java developer and want to learn artificial intelligence. Recommend free courses "
        "I can complete within six hours in total.",
        LearningFocus.RECOMMENDATIONS,
        LearningConstraints(
            learning_goal="artificial intelligence", max_duration_hours=6, free_only=True
        ),
        check_plan,
    ),
    (
        "B",
        "What is my learning path progress and which mandatory modules should I complete next?",
        LearningFocus.LEARNING_PATH,
        None,
        check_path,
    ),
]


async def main(live: bool, only: str | None) -> int:
    # INFO shows which check asked for a clarification; it never logs the question.
    configure_logging("INFO")
    settings = get_settings()
    # Always synthetic data, whatever MOCK_BACKEND says.
    agent = LearningAgent(
        MockLearningClient(),
        settings.recommendation_weights,
        load_synonyms(settings.learning_synonyms_file),
    )
    context = synthetic_user_context(UserRole.EMPLOYEE)
    failures = 0
    for name, question, focus, constraints, check in CASES:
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
                    and plan.selected_agents == [AgentType.LEARNING]
                )
            else:
                task = AgentTask(
                    task_id="t1",
                    agent=AgentType.LEARNING,
                    objective=question,
                    scope="PERSONAL",
                    focus=[focus],
                    learning=constraints,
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
