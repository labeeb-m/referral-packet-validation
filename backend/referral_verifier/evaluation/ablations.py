"""Evaluation-only V4 variants using the existing hybrid runner."""

import json
from dataclasses import replace
from hashlib import sha256

from ..extraction.facts import needed_categories
from ..extraction.hybrid import extract_hybrid
from ..extraction.model import extract_with_model
from ..pipelines.hybrid import _run
from ..providers.execution import ModelExecution
from ..schemas.completeness import SNF_PROFILE
from ..verification.reconciliation import DEFAULT_SOURCE_POLICY


ABLATIONS = ("v4-no-normalization", "v4-no-rules", "v4-no-temporal", "v4-no-semantic")
_PRESERVE = {"status", "effective_at"}


def _lexical(fact):
    if fact.comparison is None or fact.attribute in _PRESERVE:
        return fact
    raw = fact.observation.evidence[0].raw_value
    if fact.attribute in {"prescribed_dose", "strength", "administered_dose"}:
        value = (raw.get("unit", ""), str(raw.get("amount"))) if isinstance(raw, dict) else (
            fact.unit or "", str(raw)
        )
    else:
        value = json.dumps(raw, ensure_ascii=False, sort_keys=True)
    return replace(fact, comparison=value)


async def run_ablation(case, name: str, provider=None, config=None, source_policy=DEFAULT_SOURCE_POLICY):
    execution = ModelExecution(provider, config) if provider and config else None

    async def extract(document):
        if name == "v4-no-rules":
            if execution is None:
                raise ValueError("model-only ablation requires a provider")
            return await extract_with_model(document, needed_categories(document), execution)
        extracted = await extract_hybrid(document, execution)
        if name == "v4-no-normalization":
            extracted = replace(extracted, facts=tuple(_lexical(item) for item in extracted.facts))
        return extracted

    if name not in ABLATIONS:
        raise ValueError(f"unsupported ablation {name}")
    result = await _run(
        case, extract, execution, SNF_PROFILE, name, source_policy=source_policy,
        reconcile_sources=name != "v4-no-temporal", semantic_enabled=name != "v4-no-semantic",
    )
    return result.model_copy(update={
        "precedence_policy_sha256": (
            sha256(source_policy.model_dump_json().encode()).hexdigest()
            if name != "v4-no-temporal" else None
        ),
    })
