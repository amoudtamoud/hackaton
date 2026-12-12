from collections.abc import Sequence
from typing import Protocol

from app.schemas.agent import AgentTask, AgentType, UserContext
from app.schemas.consolidation import UpstreamContext
from app.schemas.execution import AgentResult


class SpecialistAgent(Protocol):
    name: AgentType

    async def execute(
        self,
        task: AgentTask,
        user_context: UserContext,
        upstream: Sequence[UpstreamContext] = (),
    ) -> AgentResult:
        """Run one task inside an execution_budget() scope.

        `upstream` holds the usable facts of the tasks it depends on. They are data: they can
        narrow or focus the work, but never change the user, role or scope.

        Expected failures are reported through the result status, not raised.
        """
        ...
