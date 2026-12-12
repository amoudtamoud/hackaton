"""Multi-agent orchestration diagnostics on synthetic data.

Default: run two fixed plans, without any LLM call.
--live: let the Master Agent plan both questions, with one real LLM call each.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.master_agent import MasterAgent  # noqa: E402
from app.clients.mock_data_quality_client import MockDataQualityClient  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.execution_budget import execution_budget  # noqa: E402
from app.core.llm_errors import LLMError  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.core.user_context import SYNTHETIC_REFERENCE_DATE, synthetic_user_context  # noqa: E402
from app.graph.state import ExecutionContext  # noqa: E402
from app.graph.workflow import build_workflow, create_specialists, run_request  # noqa: E402
from app.schemas.agent import (  # noqa: E402
    AgentTask,
    ExecutionPlan,
    UserContext,
    UserRole,
    agents_of,
    execution_mode_for,
)
from app.schemas.execution import EventType  # noqa: E402
from app.services.llm_service import get_llm_service  # noqa: E402
from app.services.recommendation_service import load_synonyms  # noqa: E402


class FixedPlanner:
    """Stands in for the Master Agent: the plan is injected, and validated like any other."""

    def __init__(self, tasks: list[AgentTask]) -> None:
        self._tasks = tasks

    async def plan(self, question: str, user_context: UserContext) -> ExecutionPlan:
        return ExecutionPlan(
            request_id="offline",
            intent="injected plan",
            status="READY",
            execution_mode=execution_mode_for(self._tasks),
            selected_agents=agents_of(self._tasks),
            tasks=self._tasks,
        )


def check_parallel(execution: ExecutionContext) -> bool:
    analytics, quality = execution.agent_results
    units = {f.subject for f in analytics.analytics_findings if f.subject}
    events = [e.event_type for e in execution.trace.events]
    both_started = events.index(EventType.AGENT_COMPLETED) > max(
        position for position, event in enumerate(events) if event is EventType.AGENT_STARTED
    )
    return (
        both_started
        and len(units) >= 2
        and quality.data_quality is not None
        and any(f.severity != "INFO" for f in quality.data_quality.findings)
    )


def check_sequential(execution: ExecutionContext) -> bool:
    compliance, learning = execution.agent_results
    overdue = {f.title for f in compliance.findings}
    report = learning.learning
    if not report or not report.learning_plan:
        return False
    courses = report.learning_plan.ordered_course_recommendations
    advised = {course.course_id for course in courses}
    gaps = report.addressed_gaps
    return (
        {gap.title for gap in gaps} == overdue
        and {ref for gap in gaps for ref in gap.evidence_references}
        <= {evidence.evidence_id for evidence in compliance.evidence}
        and advised == {"CRS-021", "CRS-022"}
        # The alternative course never counts as the mandatory one.
        and any("no business rule" in note for c in courses for note in c.limitations)
    )


CASES = [
    (
        "A",
        "Compare compliance across business units and investigate the latest directory "
        "synchronization exceptions.",
        synthetic_user_context(UserRole.TRAINING),
        "PARALLEL",
        [
            AgentTask(
                task_id="t1",
                agent="ANALYTICS_AGENT",
                objective="Compare business units",
                scope="COMPANY",
                focus=["COMPLIANCE_BY_BUSINESS_UNIT"],
            ),
            AgentTask(
                task_id="t2",
                agent="DATA_QUALITY_AGENT",
                objective="Investigate exceptions",
                scope="COMPANY",
            ),
        ],
        check_parallel,
    ),
    (
        "B",
        "Identify my overdue mandatory training and recommend relevant available courses based "
        "on those gaps.",
        UserContext(
            user_id="synthetic-003", role="EMPLOYEE", reference_date=SYNTHETIC_REFERENCE_DATE
        ),
        "SEQUENTIAL",
        [
            AgentTask(
                task_id="t1",
                agent="COMPLIANCE_AGENT",
                objective="Find overdue training",
                scope="PERSONAL",
                focus=["OVERDUE_TRAINING"],
            ),
            AgentTask(
                task_id="t2",
                agent="LEARNING_AGENT",
                objective="Recommend courses",
                scope="PERSONAL",
                focus=["RECOMMENDATIONS"],
                depends_on=["t1"],
            ),
        ],
        check_sequential,
    ),
]


async def main(live: bool, only: str | None) -> int:
    configure_logging("INFO")
    settings = get_settings()
    # Always synthetic data, whatever MOCK_BACKEND says.
    specialists = create_specialists(
        MockDataQualityClient(),
        settings.recommendation_weights,
        load_synonyms(settings.learning_synonyms_file),
    )
    failures = 0
    for name, question, context, mode, tasks, check in CASES:
        if only not in (None, name):
            continue
        planner = MasterAgent(get_llm_service()) if live else FixedPlanner(tasks)
        started = time.perf_counter()
        with execution_budget(settings) as budget:
            try:
                execution = await run_request(
                    build_workflow(planner, specialists), question, context
                )
            except LLMError as exc:
                # Stop: the next call would probably fail too, and still use quota.
                print(f"TEST {name} FAILED - {exc.code}: {exc.message}")
                return 1
        total = round((time.perf_counter() - started) * 1000, 1)
        found = execution.consolidated
        planned = [(t.agent.value, t.depends_on, t.focus) for t in execution.plan.tasks]
        report = {
            "question": question,
            "execution_mode": execution.plan.execution_mode,
            "plan": planned,
            "overall_status": execution.overall_status,
            "trace": [
                f"{e.event_type} {e.agent_name or ''} {e.sanitized_description} "
                f"[{e.status or '-'}, {e.duration_ms or 0} ms]"
                for e in execution.trace.events
            ],
            "results": [
                {"agent": r.agent_name, "status": r.status, "summary": r.summary}
                for r in execution.agent_results
            ],
            "findings": [
                f"{f.finding_id} {f.finding_type} {f.category or ''} {f.subject or ''}: "
                f"{f.statement}"
                for f in found.consolidated_findings
            ],
            "actions": [a.action for a in found.recommended_actions],
            "evidence_count": len(found.evidence),
            "conflicts": [c.description for c in found.detected_conflicts],
            "limitations": found.limitations,
            "llm_calls": budget.llm_calls,
            "tool_calls": budget.tool_calls,
            "usage": budget.usage().model_dump(),
            "orchestration_ms": execution.total_duration_ms,
            "total_ms": total,
        }
        print(json.dumps(report, indent=2))
        expected = [task.agent for task in tasks]
        passed = (
            execution.plan.execution_mode == mode
            and sorted(execution.plan.selected_agents) == sorted(expected)
            and len(execution.completed_tasks) == 2
            and execution.overall_status == "SUCCESS"
            and {r for f in found.consolidated_findings for r in f.evidence_references}
            <= {e.evidence_id for e in found.evidence}
            and check(_in_order(execution, expected))
        )
        failures += not passed
        print(f"TEST {name} {'PASSED' if passed else 'FAILED'} ({'live' if live else 'offline'})\n")
    return 1 if failures else 0


def _in_order(execution: ExecutionContext, agents: list[str]) -> ExecutionContext:
    """Independent tasks can be planned in any order; the checks expect a fixed one."""
    execution.plan.tasks.sort(key=lambda task: agents.index(task.agent))
    return execution


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--live", action="store_true", help="make two real LLM calls")
    parser.add_argument("--only", choices=["A", "B"], help="run a single test")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.live, args.only)))
