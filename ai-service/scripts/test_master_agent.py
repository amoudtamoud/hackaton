"""Manual Master Agent validation. Makes three real LLM calls; no specialist is executed."""

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.core.execution_budget import execution_budget  # noqa: E402
from app.core.llm_errors import LLMError  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.core.user_context import synthetic_user_context  # noqa: E402
from app.graph.workflow import get_workflow, run_planning  # noqa: E402
from app.schemas.agent import AgentType, ExecutionMode, UserRole  # noqa: E402

CASES = [
    (
        "A",
        UserRole.MANAGER,
        "Which of my direct reports are at risk?",
        {AgentType.COMPLIANCE},
        ExecutionMode.SINGLE,
    ),
    (
        "B",
        UserRole.TRAINING,
        "Compare compliance across business units and identify directory synchronization "
        "exceptions.",
        {AgentType.ANALYTICS, AgentType.DATA_QUALITY},
        ExecutionMode.PARALLEL,
    ),
    (
        "C",
        UserRole.MANAGER,
        "Identify overdue training in my team and recommend relevant courses based on the "
        "identified gaps.",
        {AgentType.COMPLIANCE, AgentType.LEARNING},
        ExecutionMode.SEQUENTIAL,
    ),
]


async def main() -> int:
    configure_logging("WARNING")
    settings = get_settings()
    failures = 0
    for name, role, question, agents, mode in CASES:
        started = time.perf_counter()
        try:
            with execution_budget(settings) as budget:
                plan = await run_planning(get_workflow(), question, synthetic_user_context(role))
        except LLMError as exc:
            # Stop: the next calls would probably fail too, and still use quota.
            print(f"TEST {name} FAILED - {exc.code}: {exc.message}")
            return 1
        report = {
            "plan": plan.model_dump(mode="json"),
            "llm_calls": budget.llm_calls,
            "input_tokens": budget.input_tokens,
            "output_tokens": budget.output_tokens,
            "total_tokens": budget.total_tokens,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }
        print(json.dumps(report, indent=2))
        passed = set(plan.selected_agents) == agents and plan.execution_mode is mode
        failures += not passed
        print(f"TEST {name} {'PASSED' if passed else 'FAILED - unexpected routing'}\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
