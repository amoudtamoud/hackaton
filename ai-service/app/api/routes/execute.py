import time
from typing import Annotated

from fastapi import APIRouter, Depends
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings, get_settings
from app.core.execution_budget import execution_budget
from app.core.user_context import get_user_context
from app.graph.workflow import get_workflow, run_request
from app.schemas.agent import UserContext
from app.schemas.execution import EventType, TokenUsage
from app.schemas.execution_response import ExecutionResponse
from app.schemas.plan import PlanRequest

router = APIRouter(tags=["execution"])


@router.post("/execute", summary="Plan a question and run its specialists")
async def execute(
    request: PlanRequest,
    user_context: Annotated[UserContext, Depends(get_user_context)],
    workflow: Annotated[CompiledStateGraph, Depends(get_workflow)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ExecutionResponse:
    """Check `overall_status` first, then the status of each agent result."""
    started = time.perf_counter()
    with execution_budget(settings) as budget:
        execution = await run_request(workflow, request.question, user_context)
    results, found = execution.agent_results, execution.consolidated
    events = execution.trace.events
    return ExecutionResponse(
        request_id=execution.request_id,
        overall_status=execution.overall_status,
        execution_mode=execution.plan.execution_mode,
        execution_plan=execution.plan,
        agents_executed=list(
            dict.fromkeys(e.agent_name for e in events if e.event_type is EventType.AGENT_STARTED)
        ),
        agent_results=results,
        **{name: getattr(found, name) for name in type(found).model_fields},
        execution_trace=events,
        tool_calls=budget.tool_calls,
        tools_executed=[tool for result in results for tool in result.tools_executed],
        execution_duration_ms=round((time.perf_counter() - started) * 1000, 1),
        token_usage=TokenUsage(llm_calls=budget.llm_calls, **budget.usage().model_dump()),
        mock_mode=settings.mock_backend,
    )
