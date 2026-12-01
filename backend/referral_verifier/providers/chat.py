"""OpenAI-compatible Chat Completions adapter with sanitized errors."""

import httpx
from pydantic import ValidationError

from .contracts import (
    Completion,
    CompletionRequest,
    FailureCode,
    ModelConfig,
    OutputMode,
    ProviderError,
    TokenUsage,
)


from .errors import error_for


def _usage(body: dict) -> TokenUsage | None:
    try:
        usage = body["usage"]
        return TokenUsage(
            input_tokens=usage["prompt_tokens"], output_tokens=usage["completion_tokens"]
        )
    except (KeyError, TypeError, ValidationError):
        return None


class ChatProvider:
    name = "openai_compatible_chat"
    is_mock = False

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def complete(self, request: CompletionRequest, config: ModelConfig) -> Completion:
        payload = {
            "model": config.model,
            "messages": request.messages(config.output_mode),
            "max_completion_tokens": config.max_output_tokens,
            "store": False,
        }
        if config.output_mode is OutputMode.STRICT_SCHEMA:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": request.schema_name, "strict": True, "schema": request.schema},
            }
        elif config.output_mode is OutputMode.JSON_OBJECT:
            payload["response_format"] = {"type": "json_object"}
        try:
            response = await self.client.post(
                "chat/completions", json=payload, timeout=config.timeout_seconds
            )
        except httpx.TimeoutException:
            raise ProviderError(FailureCode.TIMEOUT, retryable=True) from None
        except httpx.RequestError:
            raise ProviderError(FailureCode.NETWORK, retryable=True) from None
        if not response.is_success:
            raise error_for(response)

        usage = None
        reported_model = None
        try:
            body = response.json()
            usage = _usage(body)
            model = body.get("model")
            reported_model = model if isinstance(model, str) else None
            choice, *other = body["choices"]
            if other:
                raise ValueError("expected one choice")
            message = choice["message"]
            finish = choice["finish_reason"]
            if finish == "length":
                raise ProviderError(
                    FailureCode.OUTPUT_LIMIT, usage=usage, reported_model=reported_model
                )
            if message.get("refusal") or finish == "content_filter":
                raise ProviderError(FailureCode.REFUSAL, usage=usage, reported_model=reported_model)
            text = message.get("content")
            if finish != "stop" or not isinstance(text, str):
                raise ValueError("missing completed model text")
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ProviderError(
                FailureCode.INVALID_RESPONSE, retryable=True, usage=usage, reported_model=reported_model
            ) from None
        return Completion(text=text, usage=usage, reported_model=reported_model)
