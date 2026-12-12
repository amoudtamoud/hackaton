from typing import Any
from urllib.parse import urlsplit

import httpx
from langchain_core.outputs import ChatResult
from langchain_openai import ChatOpenAI

from app.core.config import Settings
from app.core.llm_errors import LLMConfigurationError

SUPPORTED_PROVIDER = "openai_compatible"
_EXTRA_CONTENT = "tool_call_extra_content"


class CompatibleChatOpenAI(ChatOpenAI):
    """ChatOpenAI that keeps the provider's `extra_content` on tool calls.

    Gemini puts thought signatures there and expects them back with the tool result,
    but ChatOpenAI drops the field both when parsing and when sending messages.
    """

    def _create_chat_result(
        self, response: Any, generation_info: dict[str, Any] | None = None
    ) -> ChatResult:
        result = super()._create_chat_result(response, generation_info)
        body = response if isinstance(response, dict) else response.model_dump(warnings=False)
        for generation, choice in zip(result.generations, body["choices"]):
            extras = {
                call["id"]: call["extra_content"]
                for call in choice["message"].get("tool_calls") or []
                if call.get("id") and call.get("extra_content")
            }
            if extras:
                generation.message.additional_kwargs[_EXTRA_CONTENT] = extras
        return result

    def _get_request_payload(
        self, input_: Any, *, stop: list[str] | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        for message, sent in zip(self._convert_input(input_).to_messages(), payload["messages"]):
            extras = message.additional_kwargs.get(_EXTRA_CONTENT, {})
            for call in sent.get("tool_calls") or []:
                if call["id"] in extras:
                    call["extra_content"] = extras[call["id"]]
        return payload


def validate_llm_settings(settings: Settings) -> None:
    """Raise LLMConfigurationError, naming variables but never their values."""
    if settings.llm_provider != SUPPORTED_PROVIDER:
        raise LLMConfigurationError(f"LLM_PROVIDER must be {SUPPORTED_PROVIDER}")

    required = {
        "LLM_MODEL": settings.llm_model,
        "LLM_API_KEY": settings.llm_api_key.get_secret_value(),
        "LLM_BASE_URL": settings.llm_base_url,
    }
    missing = [name for name, value in required.items() if not value.strip()]
    if missing:
        raise LLMConfigurationError(f"Missing LLM configuration: {', '.join(missing)}")

    if not _is_http_url(settings.llm_base_url):
        raise LLMConfigurationError("LLM_BASE_URL must be an http(s) URL")


def _is_http_url(value: str) -> bool:
    try:
        url = urlsplit(value.strip())
        return url.scheme in ("http", "https") and bool(url.hostname)
    except ValueError:
        return False


def is_llm_configured(settings: Settings) -> bool:
    try:
        validate_llm_settings(settings)
    except LLMConfigurationError:
        return False
    return True


def token_limit(settings: Settings, tokens: int) -> dict[str, object]:
    """Model arguments that limit the output.

    OpenAI expects max_completion_tokens; other compatible servers may ignore it and only
    honour max_tokens.
    """
    if urlsplit(settings.llm_base_url.strip()).hostname == "api.openai.com":
        return {"max_completion_tokens": tokens}
    return {"extra_body": {"max_tokens": tokens}}


def create_chat_model(
    settings: Settings, http_async_client: httpx.AsyncClient | None = None
) -> ChatOpenAI:
    """Build a chat model. Retries are disabled here because LLMService owns them."""
    validate_llm_settings(settings)
    base_url = settings.llm_base_url.strip()

    return CompatibleChatOpenAI(
        model=settings.llm_model.strip(),
        api_key=settings.llm_api_key.get_secret_value().strip(),
        base_url=base_url,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout_seconds,
        max_retries=0,
        use_responses_api=False,
        http_async_client=http_async_client,
        **token_limit(settings, settings.llm_max_output_tokens),
    )
