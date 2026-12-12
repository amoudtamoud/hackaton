"""What the tools of a running task share with the rest of its request.

The scope travels in a context variable: concurrent tasks each have their own, and concurrent
requests never see each other's trace or results.
"""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from app.core.execution_trace import ExecutionTrace
from app.schemas.agent import AgentType


@dataclass(frozen=True)
class TaskScope:
    task_id: str
    agent: AgentType
    trace: ExecutionTrace
    # Tool calls of the request by name and arguments. All of them are for the same user.
    tool_calls: dict[str, asyncio.Future[Any]]


_current: ContextVar[TaskScope | None] = ContextVar("task_scope", default=None)


@contextmanager
def task_scope(scope: TaskScope) -> Iterator[None]:
    token = _current.set(scope)
    try:
        yield
    finally:
        _current.reset(token)


def current_task_scope() -> TaskScope | None:
    """None when a specialist runs outside the orchestrator."""
    return _current.get()
