"""The authenticated user, as the business backend knows them (real mode only).

The bearer token of the incoming request is a session the backend issued. It is never decoded
or trusted here: the backend verifies it and answers with the identity, role and reference date.
The same token then authorizes every business call, so the backend checks each record.
"""

import logging
from datetime import date

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from pydantic.alias_generators import to_camel

from app.core.config import Settings
from app.core.exceptions import ServiceError
from app.schemas.agent import UserContext, UserRole

logger = logging.getLogger(__name__)

# Role names of the backend's sessions. Upper-case names are accepted as well.
BACKEND_ROLES = {
    "Employee": UserRole.EMPLOYEE,
    "Manager": UserRole.MANAGER,
    "Training": UserRole.TRAINING,
    "Finance": UserRole.FINANCE,
}


class AuthenticationRequiredError(ServiceError):
    status_code = 401
    code = "authentication_required"
    message = "A valid application session is required"


class IdentityUnavailableError(ServiceError):
    status_code = 503
    code = "identity_unavailable"
    message = "No trusted user identity is available"


class BackendContext(BaseModel):
    """Response of the backend's context endpoint."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    user_id: str = Field(min_length=1)
    role: UserRole
    reference_date: date
    business_filters: dict[str, str] = {}

    @field_validator("role", mode="before")
    @classmethod
    def _role(cls, value: object) -> object:
        return BACKEND_ROLES.get(value, value) if isinstance(value, str) else value


def bearer_token(authorization: str | None) -> str | None:
    """The token of an `Authorization: Bearer ...` header, or None."""
    if not authorization:
        return None
    scheme, _, token = authorization.strip().partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and token else None


async def fetch_user_context(
    settings: Settings, token: str, transport: httpx.AsyncBaseTransport | None = None
) -> UserContext:
    """Ask the backend who the session belongs to. Fails explicitly; never guesses."""
    url = settings.backend_base_url.rstrip("/") + settings.backend_context_path
    try:
        async with httpx.AsyncClient(
            timeout=settings.backend_timeout_seconds, transport=transport
        ) as client:
            response = await client.get(url, headers={"Authorization": f"Bearer {token}"})
    except (httpx.HTTPError, httpx.InvalidURL):
        logger.warning("Identity request failed", extra={"reason": "unreachable"})
        raise IdentityUnavailableError from None

    if response.status_code in (401, 403):
        raise AuthenticationRequiredError
    if response.status_code != 200:
        logger.warning("Identity request failed", extra={"backend_status": response.status_code})
        raise IdentityUnavailableError
    try:
        context = BackendContext.model_validate_json(response.content)
    except ValidationError:
        logger.error("Invalid identity response")
        raise IdentityUnavailableError from None
    return UserContext(
        user_id=context.user_id,
        role=context.role,
        reference_date=context.reference_date,
        business_filters=context.business_filters,
        backend_token=SecretStr(token),
    )
