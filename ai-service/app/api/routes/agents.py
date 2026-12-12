from fastapi import APIRouter

from app.agents.registry import AGENT_REGISTRY
from app.schemas.agent import AgentInfo

router = APIRouter(tags=["agents"])


@router.get("/agents", summary="List registered specialists")
async def list_agents() -> list[AgentInfo]:
    """`executable` tells whether a specialist can already run or only be planned."""
    return list(AGENT_REGISTRY.values())
