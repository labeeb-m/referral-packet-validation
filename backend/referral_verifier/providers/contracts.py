"""Provider-independent model settings and completion types."""

import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Protocol, Self

from pydantic import Field, model_validator

from ..schemas.documents import FrozenModel, NonBlank


def compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class OutputMode(StrEnum):
    STRICT_SCHEMA = "strict_schema"
    JSON_OBJECT = "json_object"
    TEXT = "text"


class TokenPricing(FrozenModel):
    model: NonBlank
    as_of: date
    input_usd_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    output_usd_per_million: Decimal = Field(ge=0, allow_inf_nan=False)

    def estimate(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (
            self.input_usd_per_million * input_tokens + self.output_usd_per_million * output_tokens
        ) / 1_000_000


class ModelConfig(FrozenModel):
    model: NonBlank
    model_version: NonBlank | None = None
    context_tokens: int = Field(gt=0)
    max_output_tokens: int = Field(default=8192, gt=0)
    tokenizer: NonBlank = "utf8_bytes"
    context_reserve_tokens: int = Field(default=256, ge=0)
    output_mode: OutputMode = OutputMode.STRICT_SCHEMA
    timeout_seconds: float = Field(default=60, gt=0, le=600)
    max_retries: int = Field(default=1, ge=0, le=3)
    max_attempts_per_run: int = Field(default=36, ge=3, le=100)
    pricing: TokenPricing | None = None

    @model_validator(mode="after")
    def validate_budget(self) -> Self:
        if self.max_output_tokens + self.context_reserve_tokens >= self.context_tokens:
            raise ValueError("context must leave room for input")
        if self.pricing and self.pricing.model != self.model:
            raise ValueError("pricing must match the configured model")
        return self


class TokenUsage(FrozenModel):
    input_tokens: int = Field(ge=0, strict=True)
    output_tokens: int = Field(ge=0, strict=True)


@dataclass(frozen=True, slots=True)
class CompletionRequest:
    purpose: str
    system: str = field(repr=False)
    user: str = field(repr=False)
    schema: dict = field(repr=False)
    schema_name: str

    def messages(self, mode: OutputMode) -> list[dict[str, str]]:
        system = self.system
        if mode is not OutputMode.STRICT_SCHEMA:
            system += "\nRequired JSON schema:\n" + compact_json(self.schema)
        return [{"role": "system", "content": system}, {"role": "user", "content": self.user}]


@dataclass(frozen=True, slots=True)
class Completion:
    text: str = field(repr=False)
    usage: TokenUsage | None = None
    reported_model: str | None = None


class FailureCode(StrEnum):
    TIMEOUT = "timeout"
    NETWORK = "network_error"
    RATE_LIMIT = "rate_limit"
    API_ERROR = "api_error"
    AUTH = "authentication_error"
    CONTEXT = "context_limit"
    OUTPUT_LIMIT = "output_limit"
    REFUSAL = "provider_refusal"
    INVALID_RESPONSE = "invalid_provider_response"
    INVALID_JSON = "invalid_json"
    INVALID_SCHEMA = "invalid_schema"
    ATTEMPT_LIMIT = "attempt_limit"
    EVALUATION_BUDGET = "evaluation_budget"


_ACTIONS = {
    FailureCode.NETWORK: "Check the backend's connection to the model provider.",
    FailureCode.TIMEOUT: "Check provider availability or reduce the synthetic input size.",
    FailureCode.OUTPUT_LIMIT: "The model response exceeded the output token limit.",
    FailureCode.INVALID_RESPONSE: "Check that the model and endpoint support this request format.",
    FailureCode.INVALID_SCHEMA: "The returned JSON did not match the verification schema.",
    FailureCode.INVALID_JSON: "The provider did not return valid JSON.",
    FailureCode.EVALUATION_BUDGET: "The configured evaluation budget stopped further requests.",
}


class ProviderError(Exception):
    def __init__(
        self,
        code: FailureCode,
        *,
        retryable: bool = False,
        usage: TokenUsage | None = None,
        reported_model: str | None = None,
        http_status: int | None = None,
        provider_error_code: str | None = None,
        action: str | None = None,
    ) -> None:
        super().__init__(code.value)
        self.code = code
        self.retryable = retryable
        self.usage = usage
        self.reported_model = reported_model
        self.http_status = http_status
        self.provider_error_code = provider_error_code
        self.action = action or _ACTIONS.get(code)


class ModelProvider(Protocol):
    name: str
    is_mock: bool

    async def complete(self, request: CompletionRequest, config: ModelConfig) -> Completion: ...
