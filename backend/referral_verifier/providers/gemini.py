"""Gemini generateContent with typed JSON output and provider usage."""

import re

import httpx
from pydantic import ValidationError

from ..pipelines.trace import report_diagnostic
from .contracts import Completion, CompletionRequest, FailureCode, ModelConfig, OutputMode, ProviderError, TokenUsage
from .errors import error_for


_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_BLOCKED = {
    "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MODEL_ARMOR",
}
# Local Pydantic validation still enforces constraints outside Gemini's schema subset.
_IGNORED_KEYWORDS = {"title", "default", "examples", "minLength", "maxLength", "pattern"}


def gemini_schema(schema: dict) -> dict:
    adapted = {}
    for name, value in schema.items():
        if name in _IGNORED_KEYWORDS:
            continue
        if name in {"properties", "$defs"}:
            value = {key: gemini_schema(child) for key, child in value.items()}
        elif name in {"items", "additionalProperties"} and isinstance(value, dict):
            value = gemini_schema(value)
        elif name in {"anyOf", "oneOf", "prefixItems"}:
            value = [gemini_schema(child) for child in value]
        elif name == "const":
            name, value = "enum", [value]
        adapted[name] = value
    return adapted


def _usage(body: dict) -> TokenUsage | None:
    try:
        usage = body["usageMetadata"]
        thought = usage.get("thoughtsTokenCount", 0)
        output = usage.get("candidatesTokenCount", 0)
        if type(thought) is not int or type(output) is not int or min(thought, output) < 0:
            return None
        return TokenUsage(input_tokens=usage["promptTokenCount"], output_tokens=output + thought)
    except (KeyError, TypeError, AttributeError, ValidationError):
        return None


class GeminiProvider:
    name = "google_gemini"
    is_mock = False

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def complete(self, request: CompletionRequest, config: ModelConfig) -> Completion:
        if not _MODEL_ID.fullmatch(config.model):
            raise ProviderError(FailureCode.API_ERROR, action="Use a bare Gemini model ID from Google AI Studio.")
        system, user = request.messages(config.output_mode)
        generation = {"maxOutputTokens": config.max_output_tokens}
        if config.output_mode is not OutputMode.TEXT:
            generation["responseMimeType"] = "application/json"
        if config.output_mode is OutputMode.STRICT_SCHEMA:
            generation["responseJsonSchema"] = gemini_schema(request.schema)
        payload = {
            "systemInstruction": {"parts": [{"text": system["content"]}]},
            "contents": [{"role": "user", "parts": [{"text": user["content"]}]}],
            "generationConfig": generation,
        }
        try:
            response = await self.client.post(
                f"models/{config.model}:generateContent", json=payload, timeout=config.timeout_seconds,
            )
        except httpx.TimeoutException:
            raise ProviderError(FailureCode.TIMEOUT, retryable=True) from None
        except httpx.RequestError:
            raise ProviderError(FailureCode.NETWORK, retryable=True) from None
        if not response.is_success:
            raise error_for(response)

        usage = None
        model = None
        try:
            body = response.json()
            usage = _usage(body)
            version = body.get("modelVersion")
            model = version if isinstance(version, str) and _MODEL_ID.fullmatch(version) else None
            feedback = body.get("promptFeedback") or {}
            if feedback.get("blockReason"):
                raise ProviderError(FailureCode.REFUSAL, usage=usage, reported_model=model)
            choice, = body["candidates"]
            finish = choice.get("finishReason")
            if finish == "MAX_TOKENS":
                content = choice.get("content")
                if isinstance(content, dict) and isinstance(parts := content.get("parts"), list):
                    text = "".join(
                        part["text"] for part in parts if isinstance(part, dict)
                        and not part.get("thought") and isinstance(part.get("text"), str)
                    )
                    if text:
                        report_diagnostic("raw_model_response", purpose=request.purpose, schema=request.schema_name,
                                          text=text, model=model, finish_reason=finish)
                raise ProviderError(FailureCode.OUTPUT_LIMIT, usage=usage, reported_model=model)
            if finish in _BLOCKED:
                raise ProviderError(FailureCode.REFUSAL, usage=usage, reported_model=model)
            text = "".join(
                part.get("text", "") for part in choice["content"]["parts"] if not part.get("thought")
            )
            if finish != "STOP" or not text:
                raise ValueError("missing completed Gemini output")
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderError(
                FailureCode.INVALID_RESPONSE, retryable=True, usage=usage, reported_model=model,
            ) from None
        return Completion(text=text, usage=usage, reported_model=model)
