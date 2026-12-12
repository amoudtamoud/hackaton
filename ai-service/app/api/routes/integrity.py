from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.core.config import Settings, get_settings
from app.core.execution_budget import execution_budget
from app.core.llm_factory import validate_llm_settings
from app.core.user_context import get_user_context
from app.schemas.agent import UserContext, UserRole
from app.schemas.integrity import TriageRequest, TriageResponse
from app.services import integrity_triage
from app.services.llm_service import LLMService, get_llm_service

router = APIRouter(prefix="/integrity", tags=["integrity"])


@router.post("/triage", summary="Triage one person's suspicious activity flags")
async def triage(
    request: TriageRequest,
    user_context: Annotated[UserContext, Depends(get_user_context)],
    settings: Annotated[Settings, Depends(get_settings)],
    llm: Annotated[LLMService, Depends(get_llm_service)],
) -> TriageResponse:
    """For the Training role only. Suggests a review priority; never decides anything."""
    if user_context.role is not UserRole.TRAINING:
        raise HTTPException(status_code=403, detail="Integrity review is for the Training role")
    validate_llm_settings(settings)  # 503 when no model is configured: the backend falls back.
    with execution_budget(settings):
        return await integrity_triage.triage(llm, request)
