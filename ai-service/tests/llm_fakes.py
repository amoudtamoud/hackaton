"""Fake provider behind the real LangChain/OpenAI client stack."""

import json

import httpx
from pydantic import SecretStr

from app.core.config import Settings
from app.core.llm_factory import create_chat_model
from app.clients.backend_client import HttpBackendClient
from app.services.llm_service import LLMService

API_KEY = "sk-secret-key"
USAGE = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


def make_settings(**overrides) -> Settings:
    values = {
        "llm_provider": "openai_compatible",
        "llm_model": "test-model",
        "llm_api_key": API_KEY,
        "llm_base_url": "http://llm.test/v1",
        "llm_structured_output_method": "json_schema",
        "max_llm_calls": 2,
        "max_tool_calls": 4,
    }
    return Settings(_env_file=None, **(values | overrides))


def completion(content="hi", tool_calls=None, finish_reason="stop", usage=USAGE):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = [
            {"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": a}}
            for i, (n, a) in enumerate(tool_calls)
        ]
    body = {
        "id": "1",
        "object": "chat.completion",
        "created": 1,
        "model": "served-model",
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
    }
    if usage:
        body["usage"] = usage
    return httpx.Response(200, json=body)


def failure(status, message="provider detail", code=None, headers=None):
    error = {"message": f"{message} {API_KEY}", "code": code}
    return httpx.Response(status, json={"error": error}, headers=headers)


def gemini_failure(status, message, details):
    """Gemini's OpenAI-compatible endpoint wraps errors in a list."""
    error = {"code": status, "message": f"{message} {API_KEY}", "details": details}
    return httpx.Response(status, json=[{"error": error}])


class Provider:
    """Replays queued responses; the last one repeats."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request):
        self.requests.append(json.loads(request.content))
        index = min(len(self.requests), len(self.responses)) - 1
        response = self.responses[index]
        if isinstance(response, type):
            raise response("provider failure", request=request)
        return httpx.Response(
            response.status_code, content=response.content, headers=response.headers
        )


def make_service(handler, **overrides) -> LLMService:
    settings = make_settings(**overrides)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LLMService(settings, create_chat_model(settings, client))


USER_TOKEN = "user-session-token"


class SessionClient(HttpBackendClient):
    """The real HTTP client, called as an authenticated user would be.

    In production the token reaches the context only through the backend's identity check; the
    tests give every context the same token.
    """

    async def _request(self, endpoint, url, context, params, response_type):
        if context.backend_token is None:
            context = context.model_copy(update={"backend_token": SecretStr(USER_TOKEN)})
        return await super()._request(endpoint, url, context, params, response_type)
