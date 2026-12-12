import time
from typing import Annotated

from fastapi import APIRouter, Depends
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings, get_settings
from app.core.execution_budget import ExecutionBudget, execution_budget
from app.core.user_context import get_user_context
from app.graph.state import ExecutionContext, SynthesisState
from app.graph.workflow import get_workflow, run_chat
from app.schemas.agent import UserContext
from app.schemas.chat import AgentRun, ChatLatency, ChatMetadata, ChatResponse, ChatTokenUsage
from app.schemas.execution import EventType, TokenUsage
from app.schemas.plan import PlanRequest

router = APIRouter(tags=["chat"])


@router.post("/chat", summary="Answer a question from verified evidence")
async def chat(
    request: PlanRequest,
    user_context: Annotated[UserContext, Depends(get_user_context)],
    workflow: Annotated[CompiledStateGraph, Depends(get_workflow)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ChatResponse:
    """Every finding and suggestion cites its evidence. Suggestions are never executed."""
    started = time.perf_counter()
    with execution_budget(settings) as budget:
        execution, synthesis = await run_chat(workflow, request.question, user_context)
    total_ms = round((time.perf_counter() - started) * 1000, 1)
    return build_response(
        execution, synthesis, budget, total_ms=total_ms, mock_backend=settings.mock_backend
    )


def build_response(
    execution: ExecutionContext,
    synthesis: SynthesisState,
    budget: ExecutionBudget,
    *,
    total_ms: float,
    mock_backend: bool,
) -> ChatResponse:
    answer, events = synthesis.answer, execution.trace.events
    # The evidence itself says whether it is synthetic; the setting only counts without any.
    modes = {evidence.mock_mode for evidence in execution.evidence}
    mock_mode = any(modes) if modes else mock_backend
    planned = next((e for e in events if e.event_type is EventType.PLAN_CREATED), None)
    content = answer.model_dump(
        exclude={"language", "generation_mode", "fallback_reason", "validation"}
    )
    cited = set(answer.evidence_references)
    runs = [
        AgentRun(
            task_id=result.task_id,
            agent=result.agent_name,
            status=result.status,
            depends_on=execution.task(result.task_id).depends_on,
            duration_ms=result.duration_ms,
            tools=result.tools_executed,
            evidence_count=len(result.evidence),
        )
        for result in execution.agent_results
    ]
    return ChatResponse(
        **content,
        evidence=[e for e in execution.evidence if e.evidence_id in cited],
        agent_runs=runs,
        routing_corrections=[c.value for c in execution.plan.routing_corrections],
        request_id=execution.request_id,
        agents_executed=list(
            dict.fromkeys(e.agent_name for e in events if e.event_type is EventType.AGENT_STARTED)
        ),
        execution_mode=execution.plan.execution_mode,
        overall_status=execution.overall_status,
        reference_date=execution.reference_date,
        mock_mode=mock_mode,
        token_usage=ChatTokenUsage(
            planning=synthesis.planning_usage,
            synthesis=synthesis.usage,
            total=TokenUsage(llm_calls=budget.llm_calls, **budget.usage().model_dump()),
        ),
        execution_duration_ms=total_ms,
        metadata=ChatMetadata(
            language=answer.language,
            generation_mode=answer.generation_mode,
            fallback_reason=answer.fallback_reason,
            evidence_mode="MOCK" if mock_mode else "REAL",
            llm_calls=budget.llm_calls,
            tool_calls=budget.tool_calls,
            latency=ChatLatency(
                planning_ms=(planned.duration_ms if planned else None) or 0,
                orchestration_ms=execution.total_duration_ms,
                synthesis_ms=synthesis.duration_ms,
                total_ms=total_ms,
            ),
            validation=answer.validation,
        ),
    )
