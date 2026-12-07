"""Reserve local budget before contacting the provider, including failed calls."""

import asyncio
from collections import deque
from dataclasses import asdict, dataclass
from time import time

from ..providers.contracts import Completion, CompletionRequest, FailureCode, ModelConfig, ModelProvider, ProviderError
from ..providers.execution import estimate_input


@dataclass(frozen=True)
class Limits:
    requests: int
    reserved_tokens: int
    requests_per_minute: int
    input_tokens_per_minute: int


class BudgetedProvider:
    manages_timeout = True

    def __init__(
        self, provider: ModelProvider, limits: Limits, *, saved: dict | None = None,
        expected_model: str | None = None, persist=None,
    ) -> None:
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
        self._persist = persist
        self._expected_model = expected_model
        if saved:
            self.requests = saved["requests_sent"]
            self.reserved_tokens = saved["tokens_reserved"]
            self.reported_input = saved["reported_input_tokens"]
            self.reported_output = saved["reported_output_tokens"]
            self.usage_responses = saved["requests_with_usage"]
            self.reported_model = saved["reported_model"]
            self.stopped = saved["stopped"]
            limit_changed = {
                "request_limit": limits.requests > saved["limits"]["requests"],
                "token_limit": limits.reserved_tokens > saved["limits"]["reserved_tokens"],
                "input_tpm_limit": limits.input_tokens_per_minute > saved["limits"]["input_tokens_per_minute"],
            }
            if limit_changed.get(self.stopped):
                self.stopped = None
            self._starts.extend(tuple(item) for item in saved["recent_starts"])

    def _save(self) -> None:
        if self._persist is not None:
            self._persist({**self.report(), "stopped": self.stopped, "recent_starts": list(self._starts)})

    def allows_retry(self, error: ProviderError) -> bool:
        eligible = (
            error.retryable and error.http_status not in (501, 505)
            and error.code in (FailureCode.API_ERROR, FailureCode.NETWORK, FailureCode.TIMEOUT)
        )
        if eligible and self.stop_reason:
            self.stopped = self.stop_reason
            self._save()
            return False
        return eligible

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
                self._save()
                raise ProviderError(FailureCode.EVALUATION_BUDGET)
            await self._pace(incoming)
            self.requests += 1
            self.reserved_tokens += reserve
            self._save()
            try:
                async with asyncio.timeout(config.timeout_seconds):
                    completed = await self.provider.complete(request, config)
            except TimeoutError:
                raise ProviderError(FailureCode.TIMEOUT, retryable=True) from None
            except ProviderError as error:
                self._observe(error.usage, error.reported_model, incoming, config.max_output_tokens)
                if error.http_status == 429 or error.code is FailureCode.RATE_LIMIT:
                    self.stopped = "provider_quota"
                elif error.http_status in (401, 403, 404) or error.code is FailureCode.AUTH:
                    self.stopped = "provider_access"
                elif error.http_status in (400, 422) and error.code is FailureCode.API_ERROR:
                    self.stopped = "provider_request_rejected"
                self._save()
                raise
            self._observe(completed.usage, completed.reported_model, incoming, config.max_output_tokens)
            self._save()
            return completed

    async def _pace(self, incoming: int) -> None:
        while True:
            now = time()
            while self._starts and now - self._starts[0][0] >= 60:
                self._starts.popleft()
            delay = self._starts[-1][0] + 60 / self.limits.requests_per_minute - now if self._starts else 0
            if len(self._starts) >= self.limits.requests_per_minute:
                delay = max(delay, self._starts[-self.limits.requests_per_minute][0] + 60 - now)
            if self._starts and sum(tokens for _, tokens in self._starts) + incoming > self.limits.input_tokens_per_minute:
                delay = max(delay, self._starts[0][0] + 60 - now)
            if delay <= 0:
                self._starts.append((now, incoming))
                return
            await asyncio.sleep(delay)

    def _observe(self, usage, model, reserved_input: int, reserved_output: int) -> None:
        if model:
            expected = self.reported_model or self._expected_model
            if expected and expected != model:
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
