from typing import Annotated

from fastapi import APIRouter, Depends
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings, get_settings
from app.core.execution_budget import execution_budget
from app.core.user_context import get_user_context
from app.graph.workflow import get_workflow, run_planning
from app.schemas.agent import ExecutionPlan, UserContext
from app.schemas.plan import PlanRequest

router = APIRouter(tags=["planning"])


@router.post("/plan", summary="Plan which specialists should answer a question")
async def create_plan(
    request: PlanRequest,
    user_context: Annotated[UserContext, Depends(get_user_context)],
    workflow: Annotated[CompiledStateGraph, Depends(get_workflow)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ExecutionPlan:
    """Planning only: no specialist is executed. Check `status` for refusals."""
    with execution_budget(settings):
        return await run_planning(workflow, request.question, user_context)
