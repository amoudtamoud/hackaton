from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.core.llm_factory import is_llm_configured
from app.schemas.llm import LLMStatus

router = APIRouter(prefix="/llm", tags=["llm"])


@router.get("/status", summary="LLM configuration readiness")
async def llm_status(settings: Annotated[Settings, Depends(get_settings)]) -> LLMStatus:
    """Checks settings only; does not contact the provider."""
    return LLMStatus(
        configured=is_llm_configured(settings),
        provider=settings.llm_provider,
        model=settings.llm_model.strip() or None,
    )
