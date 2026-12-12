import math
import re
import time
from email.utils import parsedate_to_datetime

import openai

from app.core.exceptions import ServiceError


class LLMError(ServiceError):
    transient = False
    retry_after: float | None = None


class LLMConfigurationError(LLMError):
    status_code = 503
    code = "llm_not_configured"
    message = "The LLM is not configured correctly"


class LLMCredentialsError(LLMError):
    status_code = 502
    code = "llm_invalid_credentials"
    message = "The LLM provider rejected the configured credentials"


class LLMRateLimitError(LLMError):
    status_code = 429
    code = "llm_rate_limited"
    message = "The LLM provider rate limit was reached"
    transient = True

    def __init__(self, retry_after: float | None = None) -> None:
        self.retry_after = retry_after
        headers = None if retry_after is None else {"Retry-After": str(math.ceil(retry_after))}
        super().__init__(headers=headers)


class LLMQuotaExhaustedError(LLMError):
    status_code = 503
    code = "llm_quota_exhausted"
    message = "The LLM provider quota is exhausted"


class LLMTimeoutError(LLMError):
    status_code = 504
    code = "llm_timeout"
    message = "The LLM provider did not respond in time"
    transient = True


class LLMUnavailableError(LLMError):
    status_code = 503
    code = "llm_unavailable"
    message = "The LLM provider is unavailable"
    transient = True

    def __init__(self, retry_after: float | None = None) -> None:
        self.retry_after = retry_after
        super().__init__()


class LLMInvalidResponseError(LLMError):
    status_code = 502
    code = "llm_invalid_response"
    message = "The LLM returned an invalid response"


class LLMUnsupportedCapabilityError(LLMError):
    status_code = 501
    code = "llm_unsupported_capability"
    message = "The configured model does not support the requested capability"


class LLMRequestRejectedError(LLMError):
    status_code = 502
    code = "llm_request_rejected"
    message = "The LLM provider rejected the request"


class LLMBudgetExceededError(LLMError):
    status_code = 503
    code = "llm_budget_exceeded"
    message = "The execution budget for this request is exhausted"


# Deliberately narrow: some providers mention "quota" in ordinary per-minute limits.
_QUOTA_EXHAUSTED = re.compile(
    r"insufficient_quota|insufficient (?:credits?|balance)|per[ _-]?day|daily|\b[RT]PD\b", re.I
)
# Gemini reports an invalid key as HTTP 400 and its retry delay in the error body.
_INVALID_KEY = re.compile(r"api_key_invalid|api key (?:not valid|expired)|valid api key", re.I)
_RETRY_DELAY = re.compile(r"retryDelay\W+(\d+(?:\.\d+)?)s")
_UNSUPPORTED = re.compile(r"not support|unsupported|support tool use", re.I)
_CAPABILITY = re.compile(r"tool|function|response_format|json_schema|structured|json mode", re.I)
_INVALID_OUTPUT_CODES = {"json_validate_failed", "tool_use_failed"}


def _retry_after(exc: openai.APIStatusError) -> float | None:
    """Read Retry-After (seconds or an HTTP date), or the delay given in the body."""
    value = exc.response.headers.get("retry-after")
    if not value:
        match = _RETRY_DELAY.search(str(exc.body))
        return float(match[1]) if match else None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except ValueError:
            return None
    return max(seconds, 0.0) if math.isfinite(seconds) else None


def _translate_status_error(exc: openai.APIStatusError) -> LLMError:
    status = exc.status_code
    detail = f"{exc.message} {exc.body}"

    if status in (401, 403) or _INVALID_KEY.search(detail):
        return LLMCredentialsError()
    if status == 402 or (status == 429 and _QUOTA_EXHAUSTED.search(detail)):
        return LLMQuotaExhaustedError()
    if status == 429:
        return LLMRateLimitError(_retry_after(exc))
    if exc.code in _INVALID_OUTPUT_CODES:
        return LLMInvalidResponseError()
    if _UNSUPPORTED.search(detail) and _CAPABILITY.search(detail):
        return LLMUnsupportedCapabilityError()
    if status in (408, 504):
        return LLMTimeoutError()
    if status >= 500:
        return LLMUnavailableError(_retry_after(exc))
    if status == 404:
        return LLMConfigurationError("The configured LLM model or endpoint was not found")
    return LLMRequestRejectedError()


def translate_provider_error(exc: Exception) -> LLMError | None:
    """Map a provider failure to a sanitized error, or None if it is not one."""
    if isinstance(exc, (TimeoutError, openai.APITimeoutError)):
        return LLMTimeoutError()
    if isinstance(exc, openai.APIConnectionError):
        return LLMUnavailableError()
    if isinstance(exc, openai.APIStatusError):
        return _translate_status_error(exc)
    # LangChain and the SDK raise built-in errors for malformed provider payloads.
    if isinstance(exc, (openai.OpenAIError, ValueError, LookupError, TypeError)):
        return LLMInvalidResponseError()
    return None
