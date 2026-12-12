"""Structured events of one request, in the order in which they really happened.

Descriptions are fixed texts with agent or tool names: no question, source data, model text or
credentials. Identifiers are sequential, so a future event stream can resume after any of them.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from app.schemas.agent import AgentType
from app.schemas.execution import EventType, TraceEvent


class ExecutionTrace:
    def __init__(
        self, request_id: str, listener: Callable[[TraceEvent], None] | None = None
    ) -> None:
        self.request_id = request_id
        self.events: list[TraceEvent] = []
        # Extension point for streaming the events while they happen.
        self._listener = listener

    def record(
        self,
        event_type: EventType,
        description: str,
        *,
        task_id: str | None = None,
        agent: AgentType | None = None,
        status: str | None = None,
        duration_ms: float | None = None,
    ) -> None:
        event = TraceEvent(
            event_id=f"{self.request_id}:{len(self.events) + 1}",
            request_id=self.request_id,
            task_id=task_id,
            agent_name=agent,
            event_type=event_type,
            timestamp=datetime.now(UTC),
            duration_ms=duration_ms,
            status=status,
            sanitized_description=description,
        )
        self.events.append(event)
        if self._listener:
            self._listener(event)
