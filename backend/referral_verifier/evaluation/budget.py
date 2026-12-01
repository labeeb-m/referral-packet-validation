"""Reserve local budget before contacting the provider, including failed calls."""

import asyncio
from collections import deque
from dataclasses import asdict, dataclass
from time import monotonic

from ..providers.contracts import Completion, CompletionRequest, FailureCode, ModelConfig, ModelProvider, ProviderError
from ..providers.execution import estimate_input


@dataclass(frozen=True)
class Limits:
    requests: int
    reserved_tokens: int
    requests_per_minute: int
    input_tokens_per_minute: int


class BudgetedProvider:
    def __init__(self, provider: ModelProvider, limits: Limits) -> None:
        self.provider = provider
        self.name = provider.name
        self.is_mock = provider.is_mock
        self.limits = limits
        self.requests = 0
        self.reserved_tokens = 0
        self.reported_input = 0
        self.reported_output = 0
        self.usage_responses = 0
        self.reported_model: str | None = None
        self.stopped: str | None = None
        self._starts: deque[tuple[float, int]] = deque()
        self._lock = asyncio.Lock()
        self._next_request = 0.0

    @property
    def stop_reason(self) -> str | None:
        if self.stopped:
            return self.stopped
        if self.requests >= self.limits.requests:
            return "request_limit"
        if self.reserved_tokens >= self.limits.reserved_tokens:
            return "token_limit"
        return None

    async def complete(self, request: CompletionRequest, config: ModelConfig) -> Completion:
        # The bounded CLI uses UTF-8 bytes for a conservative text-token estimate.
        incoming = estimate_input(request, config) + config.context_reserve_tokens
        reserve = incoming + config.max_output_tokens
        async with self._lock:
            self.stopped = self.stop_reason
            if not self.stopped and self.reserved_tokens + reserve > self.limits.reserved_tokens:
                self.stopped = "token_limit"
            if not self.stopped and incoming > self.limits.input_tokens_per_minute:
                self.stopped = "input_tpm_limit"
            if self.stopped:
                raise ProviderError(FailureCode.EVALUATION_BUDGET)
            await self._pace(incoming)
            self.requests += 1
            self.reserved_tokens += reserve
            try:
                completed = await self.provider.complete(request, config)
            except ProviderError as error:
                self._observe(error.usage, error.reported_model, incoming, config.max_output_tokens)
                if error.http_status == 429 or error.code is FailureCode.RATE_LIMIT:
                    self.stopped = "provider_quota"
                elif error.http_status in (401, 403, 404) or error.code is FailureCode.AUTH:
                    self.stopped = "provider_access"
                elif error.http_status in (400, 422) and error.code is FailureCode.API_ERROR:
                    self.stopped = "provider_request_rejected"
                raise
            self._observe(completed.usage, completed.reported_model, incoming, config.max_output_tokens)
            return completed

    async def _pace(self, incoming: int) -> None:
        while True:
            now = monotonic()
            while self._starts and now - self._starts[0][0] >= 60:
                self._starts.popleft()
            delay = self._next_request - now
            if self._starts and sum(tokens for _, tokens in self._starts) + incoming > self.limits.input_tokens_per_minute:
                delay = max(delay, self._starts[0][0] + 60 - now)
            if delay <= 0:
                self._starts.append((now, incoming))
                self._next_request = now + 60 / self.limits.requests_per_minute
                return
            await asyncio.sleep(delay)

    def _observe(self, usage, model, reserved_input: int, reserved_output: int) -> None:
        if model:
            if self.reported_model and self.reported_model != model:
                self.stopped = "provider_model_changed"
            self.reported_model = model
        if usage is not None:
            self.usage_responses += 1
            self.reported_input += usage.input_tokens
            self.reported_output += usage.output_tokens
            if usage.input_tokens > reserved_input or usage.output_tokens > reserved_output:
                self.stopped = "provider_usage_exceeded_reservation"

    def report(self) -> dict:
        return {
            "limits": asdict(self.limits), "requests_sent": self.requests,
            "tokens_reserved": self.reserved_tokens, "reported_input_tokens": self.reported_input,
            "reported_output_tokens": self.reported_output, "requests_with_usage": self.usage_responses,
            "reported_model": self.reported_model, "stop_reason": self.stop_reason,
        }
