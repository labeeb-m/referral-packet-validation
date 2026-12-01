"""Deterministic scripted provider for offline tests."""

from collections.abc import Awaitable, Callable, Iterable
from typing import TypeAlias

from .contracts import Completion, CompletionRequest, ModelConfig, ProviderError

ScriptStep: TypeAlias = Completion | ProviderError | Callable[
    [CompletionRequest, ModelConfig], Awaitable[Completion]
]


class MockProvider:
    name = "mock"
    is_mock = True

    def __init__(self, steps: Iterable[ScriptStep]) -> None:
        self._steps = iter(steps)
        self.requests: list[CompletionRequest] = []

    async def complete(self, request: CompletionRequest, config: ModelConfig) -> Completion:
        self.requests.append(request)
        try:
            step = next(self._steps)
        except StopIteration:
            raise AssertionError("unexpected mock completion request") from None
        if isinstance(step, ProviderError):
            # Avoid retaining a traceback across calls if test steps share an error.
            raise ProviderError(
                step.code,
                retryable=step.retryable,
                usage=step.usage,
                reported_model=step.reported_model,
                http_status=step.http_status,
                provider_error_code=step.provider_error_code,
                action=step.action,
            )
        if isinstance(step, Completion):
            return step
        return await step(request, config)
