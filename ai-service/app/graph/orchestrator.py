"""Runs the tasks of a validated plan as soon as the tasks they depend on have finished.

Independent tasks run concurrently, whatever the combination of specialists. Every result is
checked before it is returned or handed to another task.
"""

import asyncio
import logging
import time
from collections.abc import Mapping

from pydantic import ValidationError

from app.agents.base_agent import SpecialistAgent
from app.agents.registry import AGENT_REGISTRY
from app.core.task_scope import TaskScope, task_scope
from app.graph.state import ExecutionContext
from app.schemas.agent import AgentTask, AgentType, DataScope, UserContext
from app.schemas.consolidation import ConsolidatedResult
from app.schemas.execution import AgentResult, AgentResultStatus, EventType, OverallStatus
from app.services.evidence_aggregator import ANSWERED, upstream_context

logger = logging.getLogger(__name__)

S = AgentResultStatus
_FAILED = frozenset({S.ERROR, S.UNAVAILABLE, S.FORBIDDEN})


class Orchestrator:
    """Stateless: everything about a request is in its ExecutionContext."""

    def __init__(self, specialists: Mapping[AgentType, SpecialistAgent]) -> None:
        self._specialists = specialists

    async def run(self, execution: ExecutionContext) -> None:
        """Execute each task at most once and store the results in `execution`.

        The plan is acyclic, so every round starts, skips or finishes at least one task.
        """
        pending = {task.task_id: task for task in execution.plan.tasks}
        # Every specialist keeps at least one tool call, whatever the others need.
        execution.budget.reserve_tool_calls(
            [task.task_id for task in pending.values() if self._find(task.agent)]
        )
        running: dict[asyncio.Task[AgentResult], AgentTask] = {}
        try:
            while pending or running:
                while ready := [
                    task
                    for task in pending.values()
                    if all(dependency in execution.results for dependency in task.depends_on)
                ]:
                    for task in ready:
                        del pending[task.task_id]
                        if refused := self._refuse(task, execution):
                            self._store(task, refused, execution)
                            continue
                        execution.trace.record(
                            EventType.TASK_SCHEDULED,
                            f"{task.agent} is ready to run",
                            task_id=task.task_id,
                            agent=task.agent,
                        )
                        running[asyncio.create_task(self._execute(task, execution))] = task
                if not running:
                    break
                done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                for finished in [job for job in running if job in done]:
                    self._store(running.pop(finished), finished.result(), execution)
        finally:
            for job in running:
                job.cancel()

    def _find(self, agent: AgentType) -> SpecialistAgent | None:
        info = AGENT_REGISTRY.get(agent)
        return self._specialists.get(agent) if info and info.executable else None

    def _refuse(self, task: AgentTask, execution: ExecutionContext) -> AgentResult | None:
        """A result without execution when the specialist or its input is missing."""
        missing = [
            execution.task(dependency).agent
            for dependency in task.depends_on
            if execution.results[dependency].status not in ANSWERED
        ]
        if self._find(task.agent) is None:
            status, reason = S.UNAVAILABLE, "This specialist cannot be executed yet"
        elif missing:
            names = ", ".join(dict.fromkeys(missing))
            status, reason = S.SKIPPED, f"Not executed: no usable result from {names}"
        else:
            return None
        execution.budget.release_tool_calls(task.task_id)
        execution.trace.record(
            EventType.AGENT_SKIPPED, reason, task_id=task.task_id, agent=task.agent, status=status
        )
        return AgentResult(
            agent_name=task.agent, task_id=task.task_id, status=status, summary=reason
        )

    async def _execute(self, task: AgentTask, execution: ExecutionContext) -> AgentResult:
        context = execution.user_context
        upstream = [
            upstream_context(task, execution.task(d), execution.results[d], context)
            for d in task.depends_on
        ]
        labels = {"task_id": task.task_id, "agent": task.agent}
        execution.trace.record(EventType.AGENT_STARTED, f"{task.agent} started", **labels)
        started = time.perf_counter()
        scope = TaskScope(task.task_id, task.agent, execution.trace, execution.tool_calls)
        with task_scope(scope):
            try:
                result = await self._specialists[task.agent].execute(task, context, upstream)
            except Exception as exc:
                # One specialist must not stop the others. Messages may contain source data.
                logger.error(
                    "Specialist failed",
                    extra={"agent": task.agent, "error_type": type(exc).__name__},
                )
                result = _failure(task, "The specialist failed unexpectedly")
        execution.budget.release_tool_calls(task.task_id)
        result = check_result(result, task, context)
        failed = result.status in _FAILED
        execution.trace.record(
            EventType.AGENT_FAILED if failed else EventType.AGENT_COMPLETED,
            f"{task.agent} {'failed' if failed else 'finished'}",
            status=result.status,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            **labels,
        )
        return result

    @staticmethod
    def _store(task: AgentTask, result: AgentResult, execution: ExecutionContext) -> None:
        execution.results[task.task_id] = result


def check_result(result: AgentResult, task: AgentTask, context: UserContext) -> AgentResult:
    """Replace a result that is inconsistent or about someone else with an error."""
    try:
        # Revalidates the evidence behind each claim.
        checked = AgentResult.model_validate(result.model_dump())
        is_valid = (checked.agent_name, checked.task_id) == (task.agent, task.task_id)
    except ValidationError:
        is_valid = False
    people = {c.employee_id for c in [*result.findings, *result.recommended_actions]}
    for finding in result.analytics_findings:
        people.update(record.employee_id for record in finding.contributing_records)
        # A figure must describe exactly the population that was requested.
        applied = finding.applied_filters
        is_valid = is_valid and applied.employee_id == result.target_employee_id
        is_valid = is_valid and task.scope in (None, applied.scope)
    if result.learning:
        people.add(result.learning.employee_id)
    if result.data_quality:
        people |= result.data_quality.employee_ids()
    if task.scope is DataScope.PERSONAL:
        is_valid = is_valid and people <= {None, context.user_id}
    if task.target_employee is not None:
        # A question about one person never returns anyone else, nor team figures.
        target = result.target_employee_id
        has_findings = bool(
            result.findings
            or result.analytics_findings
            or result.learning
            or result.data_quality
        )
        is_valid = is_valid and people <= {None, target} and not (has_findings and not target)
    if is_valid:
        return checked
    logger.error("Invalid specialist result", extra={"agent": task.agent})
    failure = _failure(task, "The specialist returned an invalid result")
    failure.tools_executed = result.tools_executed
    return failure


def _failure(task: AgentTask, summary: str) -> AgentResult:
    return AgentResult(
        agent_name=task.agent, task_id=task.task_id, status=S.ERROR, summary=summary
    )


def overall_status(
    results: list[AgentResult], consolidated: ConsolidatedResult
) -> OverallStatus:
    """A search that found nothing is an answer; its agent result says NO_DATA."""
    statuses = {result.status for result in results}
    if statuses <= {S.SUCCESS, S.NO_DATA}:
        conflicting = bool(consolidated.detected_conflicts)
        return OverallStatus.PARTIAL if conflicting else OverallStatus.SUCCESS
    if statuses & {S.SUCCESS, S.PARTIAL, S.NO_DATA}:
        return OverallStatus.PARTIAL
    for status in (S.CLARIFICATION_REQUIRED, S.FORBIDDEN):
        if status in statuses:
            return OverallStatus(status)
    return OverallStatus.FAILED if S.ERROR in statuses else OverallStatus.UNAVAILABLE
