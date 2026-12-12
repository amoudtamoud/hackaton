import time
from collections.abc import Mapping
from functools import lru_cache
from types import MappingProxyType

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError

from app.agents.analytics_agent import AnalyticsAgent
from app.agents.base_agent import SpecialistAgent
from app.agents.compliance_agent import ComplianceAgent
from app.agents.data_quality_agent import DataQualityAgent
from app.agents.learning_agent import LearningAgent
from app.agents.master_agent import MasterAgent, rejected_plan
from app.clients import create_backend_client
from app.clients.backend_client import BackendClient
from app.core.agent_permissions import ROLE_AGENTS, is_plan_authorized
from app.core.config import get_settings
from app.core.execution_budget import ExecutionBudget, current_budget
from app.core.execution_trace import ExecutionTrace
from app.core.llm_errors import LLMInvalidResponseError
from app.graph.orchestrator import Orchestrator, overall_status
from app.graph.state import ExecutionContext, SynthesisState, WorkflowState
from app.schemas.agent import AgentType, ExecutionPlan, PlanStatus, UserContext
from app.schemas.execution import AgentResult, EventType, OverallStatus, TokenUsage
from app.schemas.learning import RankingWeights
from app.services.evidence_aggregator import consolidate
from app.services.llm_service import get_llm_service
from app.services.recommendation_service import Synonyms, load_synonyms
from app.services.response_validator import ResponseValidator
from app.services.synthesis_service import SynthesisService, prepare


def _planned(plan: ExecutionPlan, started: float) -> dict[str, object]:
    """Start the trace with the plan, whatever its status."""
    trace = ExecutionTrace(plan.request_id)
    trace.record(
        EventType.PLAN_CREATED,
        f"{len(plan.tasks)} task(s) planned",
        status=plan.status,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return {"plan": plan, "trace": trace}


def _validate_context(state: WorkflowState) -> dict[str, object]:
    """Stop before any LLM call when the role has no specialist."""
    if not ROLE_AGENTS[state["user_context"].role]:
        plan = rejected_plan(PlanStatus.FORBIDDEN, "No assistant access for this role")
        return _planned(plan, time.perf_counter())
    return {}


def _validate_plan(state: WorkflowState) -> dict[str, ExecutionPlan]:
    """Last gate before execution, whatever produced the plan.

    Unknown specialists, missing or circular dependencies, repeated identifiers and more than
    five tasks are refused. One unauthorized task denies the whole plan.
    """
    try:
        plan = ExecutionPlan.model_validate(state["plan"].model_dump())
    except ValidationError:
        raise LLMInvalidResponseError("The plan is invalid") from None
    if not is_plan_authorized(state["user_context"].role, plan):
        denied = rejected_plan(PlanStatus.FORBIDDEN, plan.intent)
        return {"plan": denied.model_copy(update={"request_id": plan.request_id})}
    return {}


def _finish(state: WorkflowState) -> str:
    """The chat answers every request, also a refused or unclear one."""
    return "synthesis" if state.get("answer") else END


def _after_context(state: WorkflowState) -> str:
    return _finish(state) if "plan" in state else "master_planner"


def _after_planner(state: WorkflowState) -> str:
    return "validate_plan" if state["plan"].status is PlanStatus.READY else _finish(state)


def _after_validation(state: WorkflowState) -> str:
    is_ready = state["plan"].status is PlanStatus.READY
    return "orchestrator" if state["execute"] and is_ready else _finish(state)


def _consolidate(state: WorkflowState) -> dict[str, object]:
    execution = state["execution"]
    results = execution.agent_results
    execution.consolidated = consolidate(
        list(zip(execution.plan.tasks, results, strict=True)), execution.user_context
    )
    found = execution.consolidated
    execution.trace.record(
        EventType.EVIDENCE_CONSOLIDATED,
        f"{len(found.consolidated_findings)} finding(s), {len(found.evidence)} source record(s), "
        f"{len(found.detected_conflicts)} conflict(s)",
    )
    execution.finish(overall_status(results, found))
    execution.trace.record(
        EventType.EXECUTION_COMPLETED,
        f"{len(results)} task(s) handled",
        status=execution.overall_status,
        duration_ms=execution.total_duration_ms,
    )
    return {"execution": execution}


def _execution_of(state: WorkflowState) -> ExecutionContext:
    """The execution, or an empty one when nothing was executed."""
    if "execution" in state:
        return state["execution"]
    execution = ExecutionContext(
        state["plan"], state["user_context"], current_budget(), state["trace"]
    )
    execution.finish(OverallStatus(state["plan"].status))
    return execution


def _validate_response(state: WorkflowState) -> dict[str, object]:
    synthesis = state["synthesis"]
    synthesis.answer = ResponseValidator().finish(
        synthesis.briefing, synthesis.draft, synthesis.fallback_reason
    )
    synthesis.duration_ms = round((time.perf_counter() - synthesis.started) * 1000, 1)
    state["execution"].trace.record(
        EventType.ANSWER_VALIDATED,
        f"{synthesis.answer.validation.checked_parts} part(s) checked",
        status=synthesis.answer.validation.outcome,
        duration_ms=synthesis.duration_ms,
    )
    return {"synthesis": synthesis}


def build_workflow(
    master: MasterAgent,
    specialists: Mapping[AgentType, SpecialistAgent] = MappingProxyType({}),
    synthesizer: SynthesisService | None = None,
) -> CompiledStateGraph:
    """Planning, execution by the given specialists, then consolidation of their evidence.

    The chat continues with the final answer, which needs a synthesizer.
    """
    orchestrator = Orchestrator(specialists)

    async def master_planner(state: WorkflowState) -> dict[str, object]:
        started = time.perf_counter()
        return _planned(await master.plan(state["question"], state["user_context"]), started)

    async def orchestrate(state: WorkflowState) -> dict[str, object]:
        execution = ExecutionContext(
            plan=state["plan"],
            user_context=state["user_context"],
            budget=current_budget(),
            trace=state["trace"],
        )
        await orchestrator.run(execution)
        return {"execution": execution}

    async def synthesis(state: WorkflowState) -> dict[str, object]:
        started = time.perf_counter()
        execution, budget = _execution_of(state), current_budget()
        # Specialists make no LLM calls, so everything before this point is planning.
        before = TokenUsage(llm_calls=budget.llm_calls, **budget.usage().model_dump())
        briefing = prepare(execution, state["question"])
        draft, reason = await synthesizer.draft(briefing)
        execution.trace.record(
            EventType.ANSWER_DRAFTED,
            "Draft written by the model" if draft else "Written without the model",
            status=reason,
        )
        return {
            "execution": execution,
            "synthesis": SynthesisState(
                briefing=briefing,
                draft=draft,
                fallback_reason=reason,
                planning_usage=before,
                usage=_usage_since(before, budget),
                started=started,
            ),
        }

    graph = StateGraph(WorkflowState)
    graph.add_node("validate_context", _validate_context)
    graph.add_node("master_planner", master_planner)
    graph.add_node("validate_plan", _validate_plan)
    graph.add_node("orchestrator", orchestrate)
    graph.add_node("evidence_aggregator", _consolidate)
    graph.add_node("synthesis", synthesis)
    graph.add_node("response_validation", _validate_response)

    graph.add_edge(START, "validate_context")
    graph.add_conditional_edges(
        "validate_context", _after_context, ["master_planner", "synthesis", END]
    )
    graph.add_conditional_edges(
        "master_planner", _after_planner, ["validate_plan", "synthesis", END]
    )
    graph.add_conditional_edges(
        "validate_plan", _after_validation, ["orchestrator", "synthesis", END]
    )
    graph.add_edge("orchestrator", "evidence_aggregator")
    graph.add_conditional_edges("evidence_aggregator", _finish, ["synthesis", END])
    graph.add_edge("synthesis", "response_validation")
    graph.add_edge("response_validation", END)
    return graph.compile()


def _usage_since(before: TokenUsage, budget: ExecutionBudget) -> TokenUsage:
    """What was used after `before`. Null when a provider did not report all of it."""
    calls, after = budget.llm_calls - before.llm_calls, budget.usage()
    names = ("input_tokens", "output_tokens", "total_tokens")
    if not calls:
        return TokenUsage(llm_calls=0, **dict.fromkeys(names, 0))
    counts = {name: (getattr(before, name), getattr(after, name)) for name in names}
    return TokenUsage(
        llm_calls=calls,
        **{n: None if a is None or b is None else a - b for n, (b, a) in counts.items()},
    )


def create_specialists(
    client: BackendClient, weights: RankingWeights | None = None, synonyms: Synonyms = ()
) -> dict[AgentType, SpecialistAgent]:
    agents = (
        ComplianceAgent(client),
        AnalyticsAgent(client),
        LearningAgent(client, weights, synonyms),
        DataQualityAgent(client),
    )
    return {agent.name: agent for agent in agents}


@lru_cache
def get_workflow() -> CompiledStateGraph:
    settings = get_settings()
    specialists = create_specialists(
        create_backend_client(settings),
        settings.recommendation_weights,
        load_synonyms(settings.learning_synonyms_file),
    )
    llm_service = get_llm_service()
    return build_workflow(
        MasterAgent(llm_service),
        specialists,
        SynthesisService(llm_service, settings.synthesis_max_output_tokens),
    )


async def run_planning(
    workflow: CompiledStateGraph, question: str, user_context: UserContext
) -> ExecutionPlan:
    state = await workflow.ainvoke(
        {"question": question, "user_context": user_context, "execute": False}
    )
    return state["plan"]


async def run_request(
    workflow: CompiledStateGraph, question: str, user_context: UserContext
) -> ExecutionContext:
    """Plan and execute. Nothing is executed when the plan is not READY."""
    state = await workflow.ainvoke(
        {"question": question, "user_context": user_context, "execute": True}
    )
    return _execution_of(state)


async def run_chat(
    workflow: CompiledStateGraph, question: str, user_context: UserContext
) -> tuple[ExecutionContext, SynthesisState]:
    """Plan, execute and answer, with at most one LLM call for the plan and one for the answer.

    An LLM failure while planning is raised: without a plan there is nothing to answer from.
    """
    state = await workflow.ainvoke(
        {"question": question, "user_context": user_context, "execute": True, "answer": True}
    )
    return state["execution"], state["synthesis"]


async def run_execution(
    workflow: CompiledStateGraph, question: str, user_context: UserContext
) -> tuple[ExecutionPlan, list[AgentResult]]:
    """Results are in plan order, and empty when the plan is not READY."""
    execution = await run_request(workflow, question, user_context)
    return execution.plan, execution.agent_results
