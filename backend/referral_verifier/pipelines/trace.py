"""Opt-in, in-process evaluation hook. API and CLI runs have no observer."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any


_observer: ContextVar[Callable[[str, Any], None] | None] = ContextVar("verification_observer", default=None)


@contextmanager
def observe_verification(observer: Callable[[str, Any], None]):
    token = _observer.set(observer)
    try:
        yield
    finally:
        _observer.reset(token)


_diagnostics: ContextVar[Callable[[str, dict], None] | None] = ContextVar("evaluation_diagnostics", default=None)


@contextmanager
def observe_diagnostics(observer: Callable[[str, dict], None]):
    token = _diagnostics.set(observer)
    try:
        yield
    finally:
        _diagnostics.reset(token)


def report_diagnostic(kind: str, **attributes: Any) -> None:
    observer = _diagnostics.get()
    if observer is not None:
        observer(kind, attributes)


def report_stage(stage: str, material: Any) -> None:
    observer = _observer.get()
    if observer is not None:
        observer(stage, material)
