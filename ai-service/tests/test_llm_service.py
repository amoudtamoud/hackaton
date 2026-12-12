"""Run the real LangChain/OpenAI client stack against a mocked HTTP transport."""

import asyncio
import logging

import httpx
import pytest
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool
from pydantic import BaseModel

from app.core import llm_errors as errors
from app.core.execution_budget import execution_budget
from app.core.logging_config import JsonFormatter, configure_logging
from app.services import llm_service
from app.services.llm_service import LLMService
from tests.llm_fakes import (
    API_KEY,
    Provider,
    completion,
    failure,
    gemini_failure,
    make_service,
    make_settings,
)

MESSAGES = [HumanMessage("hello")]


class Risk(BaseModel):
    employee: str
    overdue: int


@tool
def get_team_compliance(team_id: str) -> str:
    """Get team compliance."""
    raise AssertionError("The service must never execute tools")


@pytest.fixture
def budget():
    with execution_budget(make_settings()) as current:
        yield current


@pytest.fixture(autouse=True)
def delays(monkeypatch):
    """Record retry delays instead of waiting."""
    recorded = []

    async def fake_sleep(delay):
        recorded.append(delay)

    class FakeAsyncio:
        timeout = staticmethod(asyncio.timeout)
        sleep = staticmethod(fake_sleep)

    monkeypatch.setattr(llm_service, "asyncio", FakeAsyncio)
    return recorded


async def test_generate_returns_content_and_usage(budget):
    provider = Provider(completion())
    service = make_service(provider, llm_temperature=0.1, llm_max_output_tokens=800)

    response = await service.generate(MESSAGES)

    assert response.content == "hi"
    assert response.model == "served-model"
    assert response.finish_reason == "stop"
    assert (response.input_tokens, response.output_tokens, response.total_tokens) == (10, 5, 15)
    assert response.latency_ms >= 0
    assert (budget.llm_calls, budget.total_tokens, budget.llm_calls_without_usage) == (1, 15, 0)
    assert provider.requests[0]["temperature"] == 0.1
    assert provider.requests[0]["max_tokens"] == 800


async def test_openai_endpoint_uses_max_completion_tokens(budget):
    provider = Provider(completion())

    await make_service(provider, llm_base_url="https://api.openai.com/v1").generate(MESSAGES)

    assert "max_completion_tokens" in provider.requests[0]
    assert "max_tokens" not in provider.requests[0]


async def test_missing_usage_stays_null(budget):
    response = await make_service(Provider(completion(usage=None))).generate(MESSAGES)

    assert response.input_tokens is response.output_tokens is response.total_tokens is None
    assert budget.llm_calls_without_usage == 1


async def test_structured_output_with_json_schema(budget):
    provider = Provider(completion('{"employee": "Alex", "overdue": 3}'))

    response = await make_service(provider).generate_structured(MESSAGES, Risk)

    assert response.data == Risk(employee="Alex", overdue=3)
    assert response.total_tokens == 15
    sent = provider.requests[0]["response_format"]["json_schema"]
    assert sent["strict"] is True
    assert sent["schema"]["additionalProperties"] is False


async def test_structured_output_with_function_calling(budget):
    provider = Provider(completion(None, [("Risk", '{"employee": "Alex", "overdue": 3}')]))
    service = make_service(provider, llm_structured_output_method="function_calling")

    response = await service.generate_structured(MESSAGES, Risk)

    assert response.data == Risk(employee="Alex", overdue=3)
    assert response.tool_calls == []
    assert provider.requests[0]["tool_choice"]["function"]["name"] == "Risk"


@pytest.mark.parametrize("content", ["not json", '{"employee": "Alex"}', ""])
async def test_invalid_structured_output(budget, content):
    provider = Provider(completion(content))

    with pytest.raises(errors.LLMInvalidResponseError):
        await make_service(provider).generate_structured(MESSAGES, Risk)

    assert len(provider.requests) == 1
    assert budget.total_tokens == 15


async def test_truncated_structured_output_still_records_usage(budget):
    provider = Provider(completion('{"employee": "Al', finish_reason="length"))

    with pytest.raises(errors.LLMInvalidResponseError):
        await make_service(provider).generate_structured(MESSAGES, Risk)

    assert budget.total_tokens == 15


async def test_tool_requests_are_returned_not_executed(budget):
    provider = Provider(
        completion(None, [("get_team_compliance", '{"team_id": "T1"}')], "tool_calls")
    )

    response = await make_service(provider).generate_with_tools(MESSAGES, [get_team_compliance])

    assert response.content == ""
    assert response.finish_reason == "tool_calls"
    assert [(c.id, c.name, c.args) for c in response.tool_calls] == [
        ("call_0", "get_team_compliance", {"team_id": "T1"})
    ]
    assert provider.requests[0]["tools"][0]["function"]["name"] == "get_team_compliance"
    assert budget.tool_calls == 0


async def test_malformed_tool_arguments(budget):
    provider = Provider(completion(None, [("get_team_compliance", "{broken")]))

    with pytest.raises(errors.LLMInvalidResponseError):
        await make_service(provider).generate_with_tools(MESSAGES, [get_team_compliance])


@pytest.mark.parametrize(
    "overrides",
    [
        {"llm_api_key": ""},
        {"llm_model": " "},
        {"llm_base_url": ""},
        {"llm_base_url": "llm.internal"},
        {"llm_provider": "other"},
    ],
)
async def test_invalid_configuration_fails_before_inference(budget, overrides):
    with pytest.raises(errors.LLMConfigurationError):
        await LLMService(make_settings(**overrides)).generate(MESSAGES)

    assert budget.llm_calls == 0


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (failure(401), errors.LLMCredentialsError),
        (failure(403), errors.LLMCredentialsError),
        (failure(402), errors.LLMQuotaExhaustedError),
        (failure(429, code="insufficient_quota"), errors.LLMQuotaExhaustedError),
        (failure(429, "Limit reached: requests per day (RPD)"), errors.LLMQuotaExhaustedError),
        (
            gemini_failure(400, "Please pass a valid API key", []),
            errors.LLMCredentialsError,
        ),
        (
            gemini_failure(
                429,
                "You exceeded your current quota, please check your plan and billing details.",
                [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel"}]}],
            ),
            errors.LLMQuotaExhaustedError,
        ),
        (failure(404), errors.LLMConfigurationError),
        (failure(400, "Bad parameter"), errors.LLMRequestRejectedError),
        (
            failure(400, "response_format json_schema is not supported"),
            errors.LLMUnsupportedCapabilityError,
        ),
        (
            failure(404, "No endpoints found that support tool use"),
            errors.LLMUnsupportedCapabilityError,
        ),
        (httpx.Response(200, html="<p>proxy page</p>"), errors.LLMInvalidResponseError),
    ],
)
async def test_permanent_errors_are_sanitized_and_not_retried(
    budget, caplog, response, expected
):
    configure_logging("DEBUG")
    logging.getLogger().addHandler(caplog.handler)
    provider = Provider(response)

    with pytest.raises(expected) as caught:
        await make_service(provider).generate(MESSAGES)

    logs = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert len(provider.requests) == 1
    assert API_KEY not in str(caught.value)
    assert "LLM call failed" in logs
    assert API_KEY not in logs
    assert "llm.test" not in logs


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (failure(429), errors.LLMRateLimitError),
        (failure(503), errors.LLMUnavailableError),
        (httpx.ConnectError, errors.LLMUnavailableError),
        (httpx.ReadTimeout, errors.LLMTimeoutError),
    ],
)
async def test_transient_errors_are_retried_once(delays, response, expected):
    provider = Provider(response)

    with execution_budget(make_settings(max_llm_calls=5)) as budget:
        with pytest.raises(expected):
            await make_service(provider).generate(MESSAGES)

    assert len(provider.requests) == 2
    assert budget.llm_calls == 2
    assert delays == [1.0]


async def test_retry_respects_retry_after(budget, delays):
    provider = Provider(failure(429, headers={"Retry-After": "3"}), completion())

    response = await make_service(provider).generate(MESSAGES)

    assert response.content == "hi"
    assert delays == [3.0]
    assert budget.llm_calls_without_usage == 1


async def test_long_retry_after_is_reported_instead_of_waited(budget, delays):
    provider = Provider(failure(429, headers={"Retry-After": "60"}))

    with pytest.raises(errors.LLMRateLimitError) as caught:
        await make_service(provider).generate(MESSAGES)

    assert caught.value.headers == {"Retry-After": "60"}
    assert len(provider.requests) == 1
    assert delays == []


async def test_gemini_per_minute_limit_uses_delay_from_body(budget, delays):
    limited = gemini_failure(
        429,
        "You exceeded your current quota, please check your plan and billing details.",
        [
            {"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}]},
            {"retryDelay": "2s"},
        ],
    )

    response = await make_service(Provider(limited, completion())).generate(MESSAGES)

    assert response.content == "hi"
    assert delays == [2.0]


async def test_slow_provider_is_cut_off():
    async def hang(request):
        await asyncio.sleep(10)

    with execution_budget(make_settings(max_llm_calls=1)):
        with pytest.raises(errors.LLMTimeoutError):
            await make_service(hang, llm_timeout_seconds=0.05).generate(MESSAGES)


async def test_llm_budget_is_enforced(budget):
    provider = Provider(completion())
    service = make_service(provider)
    await service.generate(MESSAGES)
    await service.generate(MESSAGES)

    with pytest.raises(errors.LLMBudgetExceededError):
        await service.generate(MESSAGES)

    assert len(provider.requests) == 2
    assert budget.total_tokens == 30


async def test_retry_does_not_exceed_budget():
    provider = Provider(failure(503))

    with execution_budget(make_settings(max_llm_calls=1)):
        with pytest.raises(errors.LLMUnavailableError):
            await make_service(provider).generate(MESSAGES)

    assert len(provider.requests) == 1


def test_tool_budget_is_enforced(budget):
    budget.consume_tool_calls(3)

    with pytest.raises(errors.LLMBudgetExceededError):
        budget.consume_tool_calls(2)

    assert budget.tool_calls == 3


async def test_call_outside_budget_scope_is_refused():
    with pytest.raises(RuntimeError):
        await make_service(Provider(completion())).generate(MESSAGES)


async def test_concurrent_requests_have_isolated_budgets():
    service = make_service(Provider(completion()))
    all_open = asyncio.Barrier(3)

    async def user_query(calls):
        with execution_budget(make_settings()) as budget:
            await all_open.wait()
            for _ in range(calls):
                await service.generate(MESSAGES)
            await all_open.wait()
            return budget.llm_calls, budget.total_tokens

    results = await asyncio.gather(user_query(1), user_query(2), user_query(2))

    assert results == [(1, 15), (2, 30), (2, 30)]


async def test_parallel_agents_share_one_budget():
    service = make_service(Provider(completion()))

    async def agent(budget):
        with execution_budget(make_settings()) as nested:
            assert nested is budget
            await service.generate(MESSAGES)

    with execution_budget(make_settings()) as budget:
        results = await asyncio.gather(*(agent(budget) for _ in range(3)), return_exceptions=True)

    assert budget.llm_calls == 2
    assert [type(r) for r in results if r] == [errors.LLMBudgetExceededError]


async def test_llm_errors_use_the_api_error_format(app, client):
    @app.get("/limited")
    async def limited():
        raise errors.LLMRateLimitError(retry_after=7.2)

    response = await client.get("/limited")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "8"
    assert response.json()["error"]["code"] == "llm_rate_limited"
