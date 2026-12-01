"""Choose direct or model extraction from per-document category coverage."""

from collections.abc import Mapping

from ..providers.execution import ModelExecution
from ..schemas.documents import DocumentFormat, IngestedDocument
from ..schemas.evidence import JsonLocation, ValueState
from .facts import DocumentFacts
from .model import extract_with_model
from .structured import extract_structured
from .text_rules import FIELD_ALIASES, extract_text


def _overlap(first, second) -> bool:
    left = first.location.span if isinstance(first.location, JsonLocation) else first.location
    right = second.location.span if isinstance(second.location, JsonLocation) else second.location
    return bool(
        left and right and first.document_id == second.document_id
        and left.page_number == right.page_number and max(left.start, right.start) < min(left.end, right.end)
    )


async def extract_hybrid(
    document: IngestedDocument, execution: ModelExecution | None, *,
    aliases: Mapping[str, tuple[str, ...]] = FIELD_ALIASES,
    use_model: bool = True,
) -> DocumentFacts:
    rules = extract_structured(document) if document.format is DocumentFormat.JSON else extract_text(document, aliases)
    outstanding = rules.scope - rules.assessed
    if not outstanding or not use_model:
        return rules
    if execution is None:
        return DocumentFacts(
            document, rules.facts, rules.assessed, rules.methods,
            (*rules.warnings, "llm_extraction_unavailable"), rules.scope, rules.method_categories,
        )
    fallback = await extract_with_model(document, outstanding, execution)
    # A later model may recover a failed parse. Retain all actual documented values
    # from both methods, even when their normalized representations disagree.
    recovered = tuple(fact for fact in fallback.facts if fact.observation.state is ValueState.DOCUMENTED)
    known_rules = tuple(
        fact for fact in rules.facts if fact.observation.state is not ValueState.EXTRACTION_FAILED or not any(
            fact.field == updated.field and any(
                _overlap(earlier, later)
                for earlier in fact.observation.evidence for later in updated.observation.evidence
            )
            for updated in recovered
        )
    )
    return DocumentFacts(
        document, known_rules + fallback.facts, rules.assessed | fallback.assessed,
        rules.methods | fallback.methods, (*rules.warnings, *fallback.warnings), rules.scope,
        rules.method_categories + fallback.method_categories,
    )
