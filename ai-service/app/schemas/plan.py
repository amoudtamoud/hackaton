from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints


class PlanRequest(BaseModel):
    # Unknown fields are rejected, so a caller cannot believe it overrode the identity.
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
