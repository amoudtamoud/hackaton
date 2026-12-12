import asyncio
import logging
import time
from collections.abc import Sequence
from functools import lru_cache
from typing import Any, TypeVar

import openai
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_function
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from app.core.config import Settings, get_settings
from app.core.execution_budget import ExecutionBudget, current_budget
from app.core.llm_errors import LLMInvalidResponseError, translate_provider_error
from app.core.llm_factory import create_chat_model, token_limit
from app.schemas.llm import LLMResponse, LLMUsage, StructuredLLMResponse, ToolCall

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

MAX_ATTEMPTS = 2
DEFAULT_RETRY_DELAY_SECONDS = 1.0
# A longer Retry-After is reported to the caller instead of being waited out.
MAX_RETRY_DELAY_SECONDS = 5.0


class LLMService:
    """Async LLM access. Every call must run inside an execution_budget() scope."""

    def __init__(self, settings: Settings, model: ChatOpenAI | None = None) -> None:
        self._settings = settings
        self._model = model

    async def generate(self, messages: Sequence[BaseMessage]) -> LLMResponse:
        return await self._invoke(self._get_model(), messages)

    async def generate_structured(
        self,
        messages: Sequence[BaseMessage],
        response_schema: type[T],
        *,
        retry: bool = True,
        max_output_tokens: int | None = None,
    ) -> StructuredLLMResponse[T]:
        """With retry=False, a transient failure is raised after a single LLM call.

        `max_output_tokens` replaces the configured limit for this call only.
        """
        model = self._get_model()
        use_tool = self._settings.llm_structured_output_method == "function_calling"
        limit = token_limit(self._settings, max_output_tokens) if max_output_tokens else {}

        if use_tool:
            name = convert_to_openai_function(response_schema)["name"]
            runnable = model.bind_tools([response_schema], tool_choice=name, **limit)
        else:
            function = convert_to_openai_function(response_schema, strict=True)
            json_schema = {
                "name": function["name"],
                "schema": function["parameters"],
                "strict": True,
            }
            runnable = model.bind(
                response_format={"type": "json_schema", "json_schema": json_schema}, **limit
            )

        response = await self._invoke(runnable, messages, MAX_ATTEMPTS if retry else 1)
        try:
            if use_tool:
                args = response.tool_calls[0].args if response.tool_calls else None
                data = response_schema.model_validate(args)
            else:
                data = response_schema.model_validate_json(response.content)
        except ValidationError:
            raise LLMInvalidResponseError(
                "The LLM response does not match the expected structure"
            ) from None

        fields = response.model_dump()
        if use_tool:
            fields["tool_calls"] = []  # Transport detail, not a tool to execute.
        return StructuredLLMResponse[response_schema](**fields, data=data)

    async def generate_with_tools(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[BaseTool],
        tool_choice: str | None = None,
    ) -> LLMResponse:
        """Return the model's tool requests without executing them."""
        runnable = self._get_model().bind_tools(tools, tool_choice=tool_choice)
        return await self._invoke(runnable, messages)

    def _get_model(self) -> ChatOpenAI:
        if self._model is None:
            self._model = create_chat_model(self._settings)
        return self._model

    async def _invoke(
        self,
        runnable: Runnable[Any, AIMessage],
        messages: Sequence[BaseMessage],
        max_attempts: int = MAX_ATTEMPTS,
    ) -> LLMResponse:
        budget = current_budget()
        started = time.perf_counter()
        attempt = 1
        while True:
            budget.consume_llm_call()
            try:
                # The client timeout is per network operation; this bounds the whole attempt.
                async with asyncio.timeout(self._settings.llm_timeout_seconds):
                    message = await runnable.ainvoke(list(messages))
                break
            except Exception as exc:
                error = translate_provider_error(exc)
                if error is None:
                    raise
                _record_truncated_usage(exc, budget)
                delay = error.retry_after
                if delay is None:
                    delay = DEFAULT_RETRY_DELAY_SECONDS
                will_retry = (
                    error.transient
                    and attempt < max_attempts
                    and delay <= MAX_RETRY_DELAY_SECONDS
                    and budget.can_call_llm
                )
                # Provider messages are not logged: they can echo prompts or credentials.
                logger.warning(
                    "LLM call failed",
                    extra={
                        "error_code": error.code,
                        "error_type": type(exc).__name__,
                        "provider_status": getattr(exc, "status_code", None),
                        "attempt": attempt,
                        "will_retry": will_retry,
                    },
                )
                if not will_retry:
                    raise error from None
            await asyncio.sleep(delay)
            attempt += 1

        usage = _usage(message.response_metadata.get("token_usage"))
        budget.record_usage(usage)
        if message.invalid_tool_calls:
            raise LLMInvalidResponseError("The LLM returned malformed tool arguments")

        response = LLMResponse(
            **usage.model_dump(),
            content=message.text,
            model=message.response_metadata.get("model_name") or self._settings.llm_model,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            tool_calls=[
                ToolCall(id=call["id"], name=call["name"], args=call["args"])
                for call in message.tool_calls
            ],
            finish_reason=message.response_metadata.get("finish_reason"),
        )
        response._assistant_message = message
        logger.info(
            "LLM call completed",
            extra={
                "model": response.model,
                "latency_ms": response.latency_ms,
                "attempts": attempt,
                "finish_reason": response.finish_reason,
                **usage.model_dump(),
            },
        )
        return response


def _usage(raw: dict[str, Any] | None) -> LLMUsage:
    # Read the raw counts: LangChain's usage_metadata replaces missing values with zero.
    raw = raw or {}
    return LLMUsage(
        input_tokens=raw.get("prompt_tokens"),
        output_tokens=raw.get("completion_tokens"),
        total_tokens=raw.get("total_tokens"),
    )


def _record_truncated_usage(exc: Exception, budget: ExecutionBudget) -> None:
    """Structured output cut off by the token limit raises, but was still billed."""
    if isinstance(exc, openai.LengthFinishReasonError) and exc.completion.usage:
        budget.record_usage(_usage(exc.completion.usage.model_dump()))


@lru_cache
def get_llm_service() -> LLMService:
    """Shared service, so agents reuse one model client."""
    return LLMService(get_settings())
