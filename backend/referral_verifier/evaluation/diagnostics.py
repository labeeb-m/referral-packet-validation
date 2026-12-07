"""Record redacted provider output and citation diagnostics for synthetic pilots."""

import os
import re

from ..pipelines.trace import observe_diagnostics
from .runner import _time


_KEY_PATTERN = re.compile(r"(?<![\w-])(?:sk-[\w-]{15,}|AIza[\w-]{20,}|AQ\.[\w-]{20,})")


def artifact_redactor():
    """Keep configured secrets and recognized key formats out of synthetic artifacts."""
    keys = sorted({
        token for name in ("REFERRAL_LLM_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY")
        if (token := os.environ.get(name, "").strip())
    }, key=len, reverse=True)

    def redact(value):
        if isinstance(value, str):
            for token in keys:
                value = value.replace(token, "[REDACTED]")
            return _KEY_PATTERN.sub("[REDACTED]", value)
        if isinstance(value, dict):
            return {redact(key): redact(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [redact(item) for item in value]
        return value

    return redact


def capture(checkpoint, **scope):
    redact = artifact_redactor()

    def record(kind, data):
        checkpoint.add_diagnostic(redact({"event": kind, "timestamp_utc": _time(), **scope, **data}))

    return observe_diagnostics(record)
