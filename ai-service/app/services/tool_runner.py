import asyncio
import json
import logging
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from pydantic import ValidationError

from app.core.execution_budget import current_budget
from app.core.llm_errors import LLMBudgetExceededError, LLMInvalidResponseError
from app.prompts.tool_use import TOOL_RESULT_RULES
from app.schemas.llm import ToolAnswer, ToolCall, ToolExecution
from app.services.llm_service import LLMService

logger = logging.getLogger(__name__)

TOOL_TIMEOUT_SECONDS = 10.0

_REJECTIONS = {
    "unknown_tool": "This tool does not exist",
    "invalid_arguments": "The tool arguments are invalid",
}


async def answer_with_tools(
    service: LLMService, messages: Sequence[BaseMessage], tools: Sequence[BaseTool]
) -> ToolAnswer:
    """Run one cycle: tool requests, execution, final answer.

    `tools` is the allowlist. There is a single round of tools: the final call forbids
    further requests, so neither the model nor a tool result can start a loop.
    """
    conversation = _with_tool_rules(messages)
    response = await service.generate_with_tools(conversation, tools)
    if not response.tool_calls:
        return ToolAnswer(answer=response, executions=[])

    executions = await _execute(response.tool_calls, tools)
    conversation.append(response.assistant_message)
    conversation.extend(
        ToolMessage(content=e.content, tool_call_id=e.tool_call_id) for e in executions
    )

    answer = await service.generate_with_tools(conversation, tools, tool_choice="none")
    if answer.tool_calls or not answer.content.strip():
        raise LLMInvalidResponseError("The LLM did not produce a final answer")
    return ToolAnswer(answer=answer, executions=executions)


def _with_tool_rules(messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    if messages and isinstance(messages[0], SystemMessage):
        return [SystemMessage(f"{messages[0].text}\n\n{TOOL_RESULT_RULES}"), *messages[1:]]
    return [SystemMessage(TOOL_RESULT_RULES), *messages]


async def _execute(calls: Sequence[ToolCall], tools: Sequence[BaseTool]) -> list[ToolExecution]:
    if not all(call.id for call in calls):
        raise LLMInvalidResponseError("The LLM returned a tool request without an identifier")

    allowed = {tool.name: tool for tool in tools}
    rejections = [_rejection(call, allowed.get(call.name)) for call in calls]

    # Check both limits first, so no tool runs when the cycle cannot be completed.
    budget = current_budget()
    if not budget.can_call_llm:
        raise LLMBudgetExceededError("The LLM call limit for this request was reached")
    budget.consume_tool_calls(rejections.count(None))

    return await asyncio.gather(
        *(
            _run_tool(call, allowed[call.name]) if rejection is None else _reject(call, rejection)
            for call, rejection in zip(calls, rejections)
        )
    )


def _rejection(call: ToolCall, tool: BaseTool | None) -> str | None:
    if tool is None:
        return "unknown_tool"
    if call.args.keys() - tool.args.keys():
        return "invalid_arguments"
    try:
        tool.get_input_schema().model_validate(call.args)
    except ValidationError:
        return "invalid_arguments"
    return None


async def _reject(call: ToolCall, status: str) -> ToolExecution:
    # The requested name is model output, so it is not logged.
    logger.warning("Tool request rejected", extra={"status": status})
    return _execution(call, status, {"error": _REJECTIONS[status]})


async def _run_tool(call: ToolCall, tool: BaseTool) -> ToolExecution:
    try:
        async with asyncio.timeout(TOOL_TIMEOUT_SECONDS):
            result = await tool.ainvoke(call.args)
        execution = _execution(call, "success", {"result": result})
    except Exception as exc:
        # Only the type is logged: messages may contain internal URLs or personal data.
        logger.error("Tool failed", extra={"tool": tool.name, "error_type": type(exc).__name__})
        return _execution(call, "failed", {"error": "The tool failed"})
    logger.info("Tool executed", extra={"tool": tool.name})
    return execution


def _execution(call: ToolCall, status: str, content: dict[str, Any]) -> ToolExecution:
    return ToolExecution(
        tool_call_id=call.id,
        name=call.name,
        status=status,
        content=json.dumps(content, ensure_ascii=False, default=str),
    )
