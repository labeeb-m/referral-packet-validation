"""Map transport errors to public diagnostics without retaining provider text."""

import httpx

from .contracts import FailureCode, ProviderError


_KNOWN_CODES = frozenset({
    "INVALID_ARGUMENT", "FAILED_PRECONDITION", "PERMISSION_DENIED", "UNAUTHENTICATED",
    "NOT_FOUND", "RESOURCE_EXHAUSTED", "INTERNAL", "UNAVAILABLE", "DEADLINE_EXCEEDED",
    "CANCELLED", "API_KEY_INVALID", "API_KEY_SERVICE_BLOCKED", "API_KEY_EXPIRED",
    "API_KEY_HTTP_REFERRER_BLOCKED", "API_KEY_IP_ADDRESS_BLOCKED", "SERVICE_DISABLED",
    "context_length_exceeded", "context_window_exceeded", "model_context_window_exceeded",
    "model_not_found", "invalid_api_key", "insufficient_quota", "rate_limit_exceeded",
    "invalid_json_schema", "invalid_request_error", "unsupported_parameter", "server_error",
})
_CONTEXT = {"context_length_exceeded", "context_window_exceeded", "model_context_window_exceeded"}


def _provider_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, list):
        body = next((item for item in body if isinstance(item, dict) and "error" in item), None)
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None
    details = error.get("details")
    reasons = (
        [detail.get("reason") for detail in details if isinstance(detail, dict)]
        if isinstance(details, list) else []
    )
    return next((
        code for code in [*reasons, error.get("code"), error.get("status"), error.get("type")]
        if isinstance(code, str) and code in _KNOWN_CODES
    ), None)


def error_for(response: httpx.Response) -> ProviderError:
    status = response.status_code
    code = _provider_code(response)
    failure, retry = FailureCode.API_ERROR, False
    if status in (401, 403) or code in {
        "invalid_api_key", "API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED",
        "API_KEY_HTTP_REFERRER_BLOCKED", "API_KEY_IP_ADDRESS_BLOCKED", "SERVICE_DISABLED",
    }:
        failure = FailureCode.AUTH
        message = "Check the backend API key and the project's permission to use this model."
    elif code == "insufficient_quota":
        failure = FailureCode.RATE_LIMIT
        message = "The provider reported insufficient quota. Check the project's available credits and limits."
    elif status == 429:
        failure, retry = FailureCode.RATE_LIMIT, True
        message = "The provider rejected the request for quota or rate limits. Check project quota before retrying."
    elif status in (408, 504):
        failure, retry = FailureCode.TIMEOUT, True
        message = "The provider timed out. Try a smaller synthetic packet or check provider availability."
    elif status >= 500:
        retry = True
        message = "The provider is unavailable. Try again after checking its service status."
    elif status == 413 or code in _CONTEXT:
        failure = FailureCode.CONTEXT
        message = "The request exceeded the model input capacity. Check the configured context limit."
    elif status == 404 or code in {"NOT_FOUND", "model_not_found"}:
        message = "Check the model ID, provider URL, and model availability for this project."
    elif code == "FAILED_PRECONDITION":
        message = "The provider rejected project eligibility. Check model access, project tier, and region."
    elif status in (400, 422):
        message = "The provider rejected the request. Check model support for the configured structured output."
    else:
        message = "Check the provider configuration and HTTP status before retrying."
    return ProviderError(
        failure, retryable=retry, http_status=status, provider_error_code=code, action=message,
    )
