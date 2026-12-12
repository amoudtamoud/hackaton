from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.core.config import Settings
from app.core.llm_errors import LLMBudgetExceededError
from app.schemas.llm import LLMUsage


class ExecutionBudget:
    """LLM and tool call limits, plus cumulative usage, for one user query.

    Concurrent tasks share it. Each check is made in the same step as its update, without any
    await in between, so tasks of one event loop can never exceed a limit together.
    """

    def __init__(self, max_llm_calls: int, max_tool_calls: int) -> None:
        self.max_llm_calls = max_llm_calls
        self.max_tool_calls = max_tool_calls
        self.llm_calls = 0
        self.tool_calls = 0
        # Sums of the counts providers reported; see llm_calls_without_usage.
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self._llm_calls_with_usage = 0
        # Tasks that have not made their first tool call yet.
        self._reserved: set[str] = set()

    @property
    def can_call_llm(self) -> bool:
        return self.llm_calls < self.max_llm_calls

    @property
    def llm_calls_without_usage(self) -> int:
        """Attempts with no reported total: if not zero, the token sums are lower bounds."""
        return self.llm_calls - self._llm_calls_with_usage

    def usage(self) -> LLMUsage:
        """Cumulative usage; null when a provider did not report all of it."""
        if self.llm_calls_without_usage:
            return LLMUsage()
        return LLMUsage(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            total_tokens=self.total_tokens,
        )

    def consume_llm_call(self) -> None:
        if not self.can_call_llm:
            raise LLMBudgetExceededError("The LLM call limit for this request was reached")
        self.llm_calls += 1

    def reserve_tool_calls(self, tasks: Iterable[str]) -> None:
        """Keep one call for each task, in order, as far as the limit allows."""
        available = self.max_tool_calls - self.tool_calls - len(self._reserved)
        self._reserved.update(list(tasks)[: max(available, 0)])

    def release_tool_calls(self, task: str) -> None:
        self._reserved.discard(task)

    def consume_tool_calls(self, count: int = 1, task: str | None = None) -> None:
        """Take tool executions. Takes none if the limit, or a reservation, would be broken."""
        if count < 0:
            raise ValueError("count must not be negative")
        kept_for_others = len(self._reserved - {task})
        if self.tool_calls + count + kept_for_others > self.max_tool_calls:
            raise LLMBudgetExceededError("The tool call limit for this request was reached")
        self.tool_calls += count
        self._reserved.discard(task)

    def record_usage(self, usage: LLMUsage) -> None:
        self.input_tokens += usage.input_tokens or 0
        self.output_tokens += usage.output_tokens or 0
        self.total_tokens += usage.total_tokens or 0
        if usage.total_tokens is not None:
            self._llm_calls_with_usage += 1


_current: ContextVar[ExecutionBudget | None] = ContextVar("execution_budget", default=None)


@contextmanager
def execution_budget(settings: Settings) -> Iterator[ExecutionBudget]:
    """Open the budget for one user query. Nested scopes share the outer budget."""
    existing = _current.get()
    if existing is not None:
        yield existing
        return
    budget = ExecutionBudget(settings.max_llm_calls, settings.max_tool_calls)
    token = _current.set(budget)
    try:
        yield budget
    finally:
        _current.reset(token)


def current_budget() -> ExecutionBudget:
    budget = _current.get()
    if budget is None:
        raise RuntimeError("LLM calls must run inside an execution_budget() scope")
    return budget
