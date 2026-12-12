from pydantic import BaseModel, Field

from app.schemas.agent import AgentType, ExecutionMode, ExecutionPlan
from app.schemas.consolidation import ConsolidatedAction, ConsolidatedFinding, DetectedConflict
from app.schemas.execution import (
    AgentResult,
    Evidence,
    OverallStatus,
    TokenUsage,
    ToolUsage,
    TraceEvent,
)


class ExecutionResponse(BaseModel):
    """Check `overall_status` first, then the status of each agent result."""

    request_id: str
    overall_status: OverallStatus
    execution_mode: ExecutionMode | None = Field(description="Null when nothing was planned")
    execution_plan: ExecutionPlan
    agents_executed: list[AgentType] = Field(description="In the order in which they started")
    agent_results: list[AgentResult] = Field(
        description="In plan order. Empty when the plan status is not READY"
    )
    consolidated_findings: list[ConsolidatedFinding]
    evidence_references: list[str]
    evidence: list[Evidence] = Field(description="The records behind them, each one once")
    recommended_actions: list[ConsolidatedAction]
    limitations: list[str]
    detected_conflicts: list[DetectedConflict]
    execution_trace: list[TraceEvent]
    tools_executed: list[ToolUsage]
    tool_calls: int
    token_usage: TokenUsage
    execution_duration_ms: float
    mock_mode: bool = Field(description="True when all business data is synthetic")
