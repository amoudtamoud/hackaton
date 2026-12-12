from typing import Any, Generic, Literal, TypeVar

from langchain_core.messages import AIMessage
from pydantic import BaseModel, Field, PrivateAttr

T = TypeVar("T", bound=BaseModel)


class LLMUsage(BaseModel):
    """Token counts as reported by the provider; null when not reported."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class ToolCall(BaseModel):
    id: str | None
    name: str
    args: dict[str, Any]


class LLMResponse(LLMUsage):
    content: str
    model: str
    latency_ms: float = Field(description="Total duration, including a retry if one occurred")
    tool_calls: list[ToolCall] = []
    finish_reason: str | None = None

    # Holds provider metadata such as thought signatures. Private, so that it is left
    # out of serialization, repr and API schemas.
    _assistant_message: AIMessage | None = PrivateAttr(default=None)

    @property
    def assistant_message(self) -> AIMessage | None:
        """Original message. Send it back unchanged, followed by the tool results."""
        return self._assistant_message


class StructuredLLMResponse(LLMResponse, Generic[T]):
    data: T


class ToolExecution(BaseModel):
    tool_call_id: str
    name: str
    status: Literal["success", "unknown_tool", "invalid_arguments", "failed"]
    content: str = Field(description="JSON sent to the model: the result or a safe error")


class ToolAnswer(BaseModel):
    answer: LLMResponse
    executions: list[ToolExecution]


class LLMStatus(BaseModel):
    configured: bool
    provider: str
    model: str | None
