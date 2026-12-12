from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", summary="Service liveness")
async def health(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    """Does not depend on the LLM provider or the Java backend."""
    return HealthResponse(
        service=settings.app_name,
        environment=settings.app_env,
        mock_backend=settings.mock_backend,
    )
