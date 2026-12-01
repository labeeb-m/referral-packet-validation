"""Prepare review-only edits from applicable source observations."""

from ..normalization import text_key
from ..schemas.verification import DocumentationCorrection, FindingStatus
from .comparison import Outcome


def suggest_correction(outcome: Outcome) -> DocumentationCorrection | None:
    selected = outcome.source.selected
    if (
        outcome.status not in (FindingStatus.CONTRADICTED, FindingStatus.MISSING)
        or not outcome.scope_complete or selected is None or outcome.source.ambiguous
        or selected.field != outcome.field.field
    ):
        return None
    observed = selected.observation.evidence[0]
    if observed not in outcome.source.evidence:
        return None
    raw = observed.raw_value
    if selected.attribute in {"context", "subject", "as_needed", "statement", "status"}:
        replacement = observed.quote
    elif selected.attribute == "prescribed_dose":
        if not selected.unit:
            return None
        replacement = f"{raw} {selected.unit}"
    elif isinstance(raw, str) and raw.strip():
        if text_key(raw) not in text_key(observed.quote):
            return None
        replacement = raw
    else:
        replacement = observed.quote
    original = outcome.packet.selected
    original_value = original.observation.evidence[0].raw_value if original else None
    if original and original.attribute == "prescribed_dose" and original.unit:
        original_value = f"{original_value} {original.unit}"
    return DocumentationCorrection(
        original_packet_value=original_value,
        suggested_replacement=replacement,
        source_evidence=outcome.source.evidence,
        explanation=outcome.explanation,
    )
