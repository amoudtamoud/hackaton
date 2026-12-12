from datetime import date
from typing import Annotated

from fastapi import Depends, Header

from app.clients.identity_client import (
    AuthenticationRequiredError,
    IdentityUnavailableError,
    bearer_token,
    fetch_user_context,
)
from app.core.config import Settings, get_settings
from app.schemas.agent import UserContext, UserRole

# Synthetic data is dated, so development answers stay reproducible.
SYNTHETIC_REFERENCE_DATE = date(2026, 12, 10)


def synthetic_user_context(role: UserRole) -> UserContext:
    return UserContext(
        user_id=f"synthetic-{role.lower()}", role=role, reference_date=SYNTHETIC_REFERENCE_DATE
    )


async def get_user_context(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> UserContext:
    """The user on whose behalf the request runs. Never taken from the question.

    Mock mode: a synthetic identity chosen by server configuration, in development only.
    Real mode: the bearer token must be a session of the business backend, which verifies it and
    returns the identity; any other identity header is ignored.
    """
    if settings.mock_backend:
        if settings.app_env != "development":
            raise IdentityUnavailableError
        return synthetic_user_context(settings.dev_user_role)
    token = bearer_token(authorization)
    if token is None:
        raise AuthenticationRequiredError
    return await fetch_user_context(settings, token)


__all__ = [
    "SYNTHETIC_REFERENCE_DATE",
    "AuthenticationRequiredError",
    "IdentityUnavailableError",
    "get_user_context",
    "synthetic_user_context",
]
