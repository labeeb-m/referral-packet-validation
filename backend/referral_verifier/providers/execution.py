"""Bound requests and record usage for every attempted completion."""

import asyncio
import json
from functools import lru_cache
from time import perf_counter
from typing import TypeVar

from pydantic import ValidationError

from ..pipelines.trace import report_diagnostic
from ..schemas.documents import FrozenModel
from ..schemas.run import ModelAttempt
from .contracts import (
    CompletionRequest,
    FailureCode,
    ModelConfig,
    ModelProvider,
    OutputMode,
    ProviderError,
    compact_json,
)

Output = TypeVar("Output", bound=FrozenModel)


@lru_cache(maxsize=8)
def wire_schema(response_type: type[FrozenModel]) -> dict:
    return response_type.model_json_schema()


def request_for(
    purpose: str, system: str, user_data: dict, response_type: type[FrozenModel]
) -> CompletionRequest:
    return CompletionRequest(
        purpose=purpose, system=system, user=compact_json(user_data),
        schema=wire_schema(response_type), schema_name=response_type.__name__,
    )


def _measure(tokenizer: str, text: str) -> int:
    if tokenizer == "utf8_bytes":
        return len(text.encode("utf-8"))
    import tiktoken
    return len(tiktoken.get_encoding(tokenizer).encode_ordinary(text))


def estimate_input(request: CompletionRequest, config: ModelConfig) -> int:
    payload = {"messages": request.messages(config.output_mode)}
    if config.output_mode is OutputMode.STRICT_SCHEMA:
        payload["response_schema"] = {"name": request.schema_name, "schema": request.schema}
    return _measure(config.tokenizer, compact_json(payload))


class ModelExecution:
    def __init__(self, provider: ModelProvider, config: ModelConfig) -> None:
        self.provider = provider
        self.config = config
        self.attempts: list[ModelAttempt] = []

    def fits(self, request: CompletionRequest) -> bool:
        return self._fits(estimate_input(request, self.config))

    def _fits(self, estimate: int) -> bool:
        return (
            estimate + self.config.max_output_tokens + self.config.context_reserve_tokens
            <= self.config.context_tokens
        )

    async def parse(
        self, request: CompletionRequest, output_type: type[Output], *, reserve_attempts: int = 0
    ) -> Output:
        input_tokens = estimate_input(request, self.config)
        if not self._fits(input_tokens):
            raise ProviderError(FailureCode.CONTEXT)
        attempt_limit = self.config.max_attempts_per_run - reserve_attempts
        error = ProviderError(FailureCode.ATTEMPT_LIMIT)
        allows_retry = getattr(self.provider, "allows_retry", lambda failure: failure.retryable)
        timeout = None if getattr(self.provider, "manages_timeout", False) else self.config.timeout_seconds
        for retry in range(self.config.max_retries + 1):
            if len(self.attempts) >= attempt_limit:
                break
            started = perf_counter()
            response = None
            try:
                async with asyncio.timeout(timeout):
                    response = await self.provider.complete(request, self.config)
                report_diagnostic(
                    "raw_model_response", purpose=request.purpose, schema=request.schema_name,
                    attempt=len(self.attempts) + 1, text=response.text, model=response.reported_model,
                )
                try:
                    result = output_type.model_validate_json(response.text)
                except ValidationError as validation:
                    first_error = validation.errors(include_input=False)[0]["type"]
                    code = (
                        FailureCode.INVALID_JSON if first_error == "json_invalid"
                        else FailureCode.INVALID_SCHEMA
                    )
                    raise ProviderError(
                        code, retryable=True, usage=response.usage,
                        reported_model=response.reported_model,
                    ) from None
                self.attempts.append(ModelAttempt(
                    purpose=request.purpose, outcome="ok",
                    request_elapsed_ms=(perf_counter() - started) * 1000,
                    estimated_input_tokens=input_tokens, usage=response.usage,
                    reported_model=response.reported_model,
                ))
                return result
            except TimeoutError:
                error = ProviderError(FailureCode.TIMEOUT, retryable=True)
            except ProviderError as failure:
                error = failure
            self.attempts.append(ModelAttempt(
                purpose=request.purpose, outcome=error.code,
                request_elapsed_ms=(perf_counter() - started) * 1000,
                estimated_input_tokens=input_tokens, usage=error.usage,
                reported_model=error.reported_model,
                http_status=error.http_status,
                provider_error_code=error.provider_error_code,
                action=error.action,
            ))
            report_diagnostic(
                "provider_attempt_failed", purpose=request.purpose, attempt=len(self.attempts),
                outcome=error.code.value, http_status=error.http_status, provider_error_code=error.provider_error_code,
            )
            if retry >= self.config.max_retries or len(self.attempts) >= attempt_limit or not allows_retry(error):
                break
            await asyncio.sleep(0.2 * (2 ** retry))
        raise error from None
