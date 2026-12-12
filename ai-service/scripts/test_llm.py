"""Manual LLM diagnostics. Makes real requests, using synthetic data only."""

import argparse
import asyncio
import json
import re
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from pydantic import BaseModel, ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.core.execution_budget import current_budget, execution_budget  # noqa: E402
from app.core.llm_errors import LLMError  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.schemas.llm import LLMResponse  # noqa: E402
from app.services.llm_service import LLMService, get_llm_service  # noqa: E402
from app.services.tool_runner import answer_with_tools  # noqa: E402
from app.tools.synthetic import get_team_compliance as synthetic_compliance  # noqa: E402


class TrainingRisk(BaseModel):
    """Training compliance risk of one employee."""

    employee: str
    overdue_trainings: int
    risk_level: Literal["low", "medium", "high"]


@tool
def get_team_compliance(team_id: str) -> str:
    """Get the training compliance rate of a team from its identifier."""
    raise NotImplementedError("Diagnostics only check the request; the tool is never run")


def show(response: LLMResponse) -> None:
    print(json.dumps(response.model_dump(mode="json"), indent=2))


async def check_basic(service: LLMService) -> str | None:
    response = await service.generate([HumanMessage("Reply with the single word: ready")])
    show(response)
    return None if response.content.strip() else "the response is empty"


async def check_structured(service: LLMService) -> str | None:
    prompt = (
        "Extract the training risk as JSON. Synthetic record: employee Alex Example has "
        "3 overdue mandatory trainings and a high risk level."
    )
    response = await service.generate_structured([HumanMessage(prompt)], TrainingRisk)
    show(response)
    expected = TrainingRisk(employee="Alex Example", overdue_trainings=3, risk_level="high")
    return None if response.data == expected else "the extracted values are wrong"


async def check_tools(service: LLMService) -> str | None:
    prompt = "Use the available tool to look up the training compliance of team TEAM-42."
    response = await service.generate_with_tools([HumanMessage(prompt)], [get_team_compliance])
    show(response)
    if [call.name for call in response.tool_calls] != [get_team_compliance.name]:
        return "expected exactly one get_team_compliance request"
    try:
        args = get_team_compliance.args_schema.model_validate(response.tool_calls[0].args)
    except ValidationError:
        return "the tool arguments are invalid"
    return None if args.team_id == "TEAM-42" else "team_id is wrong"


def _mentions_two(text: str, label: str) -> bool:
    two = r"\b(?:2|two)\b"
    return bool(re.search(rf"{two}[^.\n]{{0,60}}{label}|{label}[^.\n]{{0,40}}{two}", text, re.I))


async def check_roundtrip(service: LLMService) -> str | None:
    messages = [
        SystemMessage("Answer briefly. Report at-risk and non-compliant employees separately."),
        HumanMessage(
            "What is my team's compliance rate and how many employees need immediate attention?"
        ),
    ]
    started = time.perf_counter()
    result = await answer_with_tools(service, messages, [synthetic_compliance])
    latency_ms = round((time.perf_counter() - started) * 1000, 1)

    budget = current_budget()
    report = {
        "executions": [execution.model_dump() for execution in result.executions],
        "answer": result.answer.content,
        "model": result.answer.model,
        "llm_calls": budget.llm_calls,
        "tool_calls": budget.tool_calls,
        "input_tokens": budget.input_tokens,
        "output_tokens": budget.output_tokens,
        "total_tokens": budget.total_tokens,
        "latency_ms": latency_ms,
    }
    print(json.dumps(report, indent=2))

    if [(e.name, e.status) for e in result.executions] != [(synthetic_compliance.name, "success")]:
        return "expected exactly one successful get_team_compliance execution"
    text = result.answer.content.replace("*", "")
    if not re.search(r"\b80(?:\.0)?\s?(?:%|percent)", text):
        return "the answer does not report 80% compliance"
    if not _mentions_two(text, r"non[- ]?compliant"):
        return "the answer does not report 2 non-compliant employees"
    if not _mentions_two(text, r"at[- ]risk"):
        return "the answer does not report 2 at-risk employees"
    return None


async def run(check: Callable[[LLMService], Awaitable[str | None]]) -> int:
    """Run one check, which returns None on success or a description of the problem."""
    # Hard limits for diagnostics, whatever .env allows.
    settings = get_settings().model_copy(update={"max_llm_calls": 2, "max_tool_calls": 1})
    configure_logging("WARNING")
    try:
        with execution_budget(settings):
            problem = await check(get_llm_service())
    except LLMError as exc:
        problem = f"{exc.code}: {exc.message}"
    print(f"FAILED - {problem}" if problem else "PASSED")
    return 1 if problem else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name, check in (
        ("--basic", check_basic),
        ("--structured", check_structured),
        ("--tools", check_tools),
        ("--roundtrip", check_roundtrip),
    ):
        mode.add_argument(name, dest="check", action="store_const", const=check)
    return asyncio.run(run(parser.parse_args().check))


if __name__ == "__main__":
    sys.exit(main())
