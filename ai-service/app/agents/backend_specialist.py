import asyncio
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from app.clients.backend_client import (
    BackendClient,
    BackendError,
    BackendFilterError,
    BackendForbiddenError,
    BackendUnavailableError,
)
from app.core.agent_permissions import effective_scope, is_access_authorized
from app.core.execution_budget import current_budget
from app.core.llm_errors import LLMBudgetExceededError
from app.core.task_scope import current_task_scope
from app.schemas.agent import AgentTask, AgentType, DataScope, UserContext
from app.schemas.compliance import EmployeeMatch
from app.schemas.consolidation import UpstreamContext
from app.schemas.execution import (
    AgentResult,
    AgentResultStatus,
    EmployeeCandidate,
    EventType,
    ToolUsage,
)
from app.tools.compliance_tools import resolve_employee

logger = logging.getLogger(__name__)

# Beyond this, listing candidates would disclose a team rather than help to choose.
MAX_CANDIDATES = 5

ToolCalls = Mapping[str, Callable[[], Awaitable[Any]]]


@dataclass
class ToolRun:
    """Outcome of a group of tools. `results` holds only the successful ones, by name."""

    results: dict[str, Any] = field(default_factory=dict)
    usages: list[ToolUsage] = field(default_factory=list)
    failures: list[BackendError] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    @property
    def is_complete(self) -> bool:
        return not self.limitations

    def failure_status(self) -> AgentResultStatus:
        if any(isinstance(failure, BackendForbiddenError) for failure in self.failures):
            return AgentResultStatus.FORBIDDEN
        if any(isinstance(failure, BackendUnavailableError) for failure in self.failures):
            return AgentResultStatus.UNAVAILABLE
        if any(isinstance(failure, BackendFilterError) for failure in self.failures):
            return AgentResultStatus.NO_DATA
        return AgentResultStatus.ERROR


def _call_key(name: str, call: Callable[[], Awaitable[Any]]) -> str | None:
    """Same tool, same arguments, or None when the arguments are unknown.

    The client is left out, and so is the agent that looks up an employee: its own access was
    already checked before any tool, and the answer does not depend on it.
    """
    if not isinstance(call, partial):
        return None
    arguments = [a for a in call.args if not isinstance(a, AgentType) and not hasattr(a, "is_mock")]
    return f"{name}{arguments!r}"


class BackendSpecialist(ABC):
    """Specialist reading backend data: authorization, employee lookup, budget and errors."""

    name: AgentType
    label: str  # For messages, such as "compliance".

    def __init__(self, client: BackendClient) -> None:
        self._client = client

    @abstractmethod
    async def _retrieve(
        self,
        task: AgentTask,
        context: UserContext,
        scope: DataScope,
        employee: EmployeeMatch | None,
        upstream: Sequence[UpstreamContext],
    ) -> AgentResult:
        """Answer for the scope, or only for `employee` when there is one.

        Only a specialist that consumes facts in the registry receives any.
        """

    async def execute(
        self,
        task: AgentTask,
        user_context: UserContext,
        upstream: Sequence[UpstreamContext] = (),
    ) -> AgentResult:
        started = time.perf_counter()
        if is_access_authorized(user_context.role, self.name, task.scope):
            result = await self._answer(task, user_context, upstream)
        else:
            result = self._result(
                task, AgentResultStatus.FORBIDDEN, "This data is outside the authorized scope"
            )
        result.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        logger.info(
            "Specialist finished",
            extra={
                "agent": self.name,
                "status": result.status,
                "findings": len(result.findings)
                + len(result.analytics_findings)
                + (len(result.data_quality.findings) if result.data_quality else 0),
                "duration_ms": result.duration_ms,
            },
        )
        return result

    async def _answer(
        self, task: AgentTask, context: UserContext, upstream: Sequence[UpstreamContext]
    ) -> AgentResult:
        scope = effective_scope(context.role, task.scope)
        query = task.target_employee
        if query is None:
            return await self._retrieve(task, context, scope, None, upstream)

        # A named employee must resolve to exactly one identifier before any data is read.
        name = resolve_employee.__name__
        run = await self._run_tools(
            {name: partial(resolve_employee, self._client, context, scope, query, self.name)}
        )
        if name not in run.results:
            return self._unresolved(task, run.failure_status(), run.limitations, run.usages)

        matches = {match.employee_id: match for match in run.results[name].matches}
        if not matches:
            # Do not reveal whether the person exists outside the authorized scope.
            note = "No matching employee was found within the authorized scope"
            return self._unresolved(task, AgentResultStatus.NO_DATA, [note], run.usages)
        if len(matches) > 1:
            return self._ambiguous(task, list(matches.values()), run.usages)

        (employee,) = matches.values()
        result = await self._retrieve(task, context, scope, employee, upstream)
        result.tools_executed = run.usages + result.tools_executed
        return result

    async def _run_tools(self, calls: ToolCalls) -> ToolRun:
        """Run as many tools as the budget allows. Failures are collected, not raised.

        A call that another task of the request already made is shared instead of repeated.
        """
        run = ToolRun()
        scope = current_task_scope()
        shared = scope.tool_calls if scope else {}
        running: dict[str, asyncio.Future[Any]] = {}
        reused = set()
        for name, call in calls.items():
            key = _call_key(name, call)
            if key is not None and key in shared:
                running[name] = shared[key]
                reused.add(name)
                continue
            try:
                current_budget().consume_tool_calls(task=scope.task_id if scope else None)
            except LLMBudgetExceededError:
                run.limitations.append(f"{name} was skipped: tool call limit reached")
                continue
            running[name] = asyncio.ensure_future(self._run(name, call))
            if key is not None:
                shared[key] = running[name]

        outcomes = await asyncio.gather(*running.values())
        for name, outcome in zip(running, outcomes):
            failed = isinstance(outcome, BackendError)
            if name not in reused:
                run.usages.append(ToolUsage(name=name, succeeded=not failed))
            if failed:
                run.failures.append(outcome)
            else:
                run.results[name] = outcome
        run.limitations.extend(dict.fromkeys(str(failure) for failure in run.failures))
        return run

    async def _run(self, name: str, call: Callable[[], Awaitable[Any]]) -> Any:
        scope = current_task_scope()
        if scope is None:
            return await self._call(name, call)
        labels = {"task_id": scope.task_id, "agent": scope.agent}
        scope.trace.record(EventType.TOOL_STARTED, f"{name} started", **labels)
        started = time.perf_counter()
        outcome = await self._call(name, call)
        failed = isinstance(outcome, BackendError)
        scope.trace.record(
            EventType.TOOL_COMPLETED,
            f"{name} {'failed' if failed else 'finished'}",
            status="FAILED" if failed else "SUCCESS",
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            **labels,
        )
        return outcome

    async def _call(self, name: str, call: Callable[[], Awaitable[Any]]) -> Any:
        try:
            return await call()
        except Exception as exc:
            # Only types are logged: messages may contain employee data.
            logger.warning(
                "Specialist tool failed", extra={"tool": name, "error_type": type(exc).__name__}
            )
            if isinstance(exc, BackendError):
                return exc
            return BackendError(f"A {self.label} tool failed")

    def _unresolved(
        self,
        task: AgentTask,
        status: AgentResultStatus,
        limitations: list[str],
        usages: list[ToolUsage],
    ) -> AgentResult:
        summary = "The requested employee could not be identified, so no data was retrieved"
        return self._result(task, status, summary, limitations=limitations, tools_executed=usages)

    def _ambiguous(
        self, task: AgentTask, matches: list[EmployeeMatch], usages: list[ToolUsage]
    ) -> AgentResult:
        if len(matches) > MAX_CANDIDATES:
            matches = []
            question = "Many employees match. What is the employee's full name or identifier?"
        else:
            question = "Several employees match. Which employee identifier do you mean?"
        return self._result(
            task,
            AgentResultStatus.CLARIFICATION_REQUIRED,
            "The requested employee is ambiguous, so no data was retrieved",
            tools_executed=usages,
            clarification_question=question,
            candidates=[
                EmployeeCandidate(employee_id=m.employee_id, employee_name=m.employee_name)
                for m in matches
            ],
        )

    def _result(
        self, task: AgentTask, status: AgentResultStatus, summary: str, **fields: Any
    ) -> AgentResult:
        return AgentResult(
            agent_name=self.name,
            task_id=task.task_id,
            status=status,
            summary=f"MOCK DATA - {summary}" if self._client.is_mock else summary,
            **fields,
        )
