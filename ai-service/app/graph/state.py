import asyncio
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, NotRequired, TypedDict

from app.core.execution_budget import ExecutionBudget
from app.core.execution_trace import ExecutionTrace
from app.schemas.agent import AgentTask, ExecutionPlan, TaskFilters, UserContext
from app.schemas.chat import ChatAnswer
from app.schemas.consolidation import ConsolidatedResult
from app.schemas.execution import (
    AgentResult,
    AgentResultStatus,
    Evidence,
    OverallStatus,
    TokenUsage,
)


@dataclass
class ExecutionContext:
    """Everything about the execution of one request. It is created and dropped with it."""

    plan: ExecutionPlan
    user_context: UserContext
    budget: ExecutionBudget
    trace: ExecutionTrace
    # By task identifier.
    results: dict[str, AgentResult] = field(default_factory=dict)
    # Tool calls shared by the tasks, by name and arguments.
    tool_calls: dict[str, asyncio.Future[Any]] = field(default_factory=dict)
    consolidated: ConsolidatedResult = field(default_factory=ConsolidatedResult)
    overall_status: OverallStatus | None = None
    total_duration_ms: float = 0
    _started: float = field(default_factory=time.perf_counter)

    @property
    def request_id(self) -> str:
        return self.plan.request_id

    @property
    def reference_date(self) -> date:
        return self.user_context.reference_date

    @property
    def applied_filters(self) -> dict[str, TaskFilters]:
        """By task, in addition to the trusted business filters of the user."""
        return {task.task_id: task.filters for task in self.plan.tasks}

    @property
    def evidence(self) -> list[Evidence]:
        return self.consolidated.evidence

    @property
    def agent_results(self) -> list[AgentResult]:
        """In plan order, whatever finished first."""
        return [self.results[t.task_id] for t in self.plan.tasks if t.task_id in self.results]

    @property
    def completed_tasks(self) -> list[str]:
        return self._tasks_with(set(AgentResultStatus) - _FAILED - _SKIPPED)

    @property
    def failed_tasks(self) -> list[str]:
        return self._tasks_with(_FAILED)

    @property
    def skipped_tasks(self) -> list[str]:
        return self._tasks_with(_SKIPPED)

    def task(self, task_id: str) -> AgentTask:
        return next(task for task in self.plan.tasks if task.task_id == task_id)

    def finish(self, status: OverallStatus) -> None:
        self.overall_status = status
        self.total_duration_ms = round((time.perf_counter() - self._started) * 1000, 1)

    def _tasks_with(self, statuses: set[AgentResultStatus]) -> list[str]:
        return [result.task_id for result in self.agent_results if result.status in statuses]


_FAILED = {AgentResultStatus.ERROR, AgentResultStatus.UNAVAILABLE, AgentResultStatus.FORBIDDEN}
_SKIPPED = {AgentResultStatus.SKIPPED}


@dataclass
class SynthesisState:
    """Only for the chat: the unchecked draft, then the validated answer, and their cost."""

    briefing: Any
    draft: Any
    fallback_reason: Any
    planning_usage: TokenUsage
    usage: TokenUsage
    started: float
    answer: ChatAnswer | None = None
    duration_ms: float = 0


class WorkflowState(TypedDict):
    question: str
    # Trusted input: nodes read it but never replace it.
    user_context: UserContext
    # False stops after planning.
    execute: bool
    # True also writes the final answer, whatever the plan and the results are.
    answer: NotRequired[bool]
    plan: NotRequired[ExecutionPlan]
    trace: NotRequired[ExecutionTrace]
    execution: NotRequired[ExecutionContext]
    synthesis: NotRequired["SynthesisState"]
