"""Create and verify evidence against the immutable ingested snapshot."""

from pydantic import JsonValue

from ..schemas.documents import DocumentFormat, DocumentTime, IngestedDocument
from ..schemas.evidence import ExtractionMethod, FieldEvidence, JsonLocation, PageLocation
from .json_text import json_value_span


def _resolve(
    document: IngestedDocument, location: PageLocation | JsonLocation
) -> tuple[str, PageLocation | JsonLocation]:
    if isinstance(location, JsonLocation):
        if document.format is not DocumentFormat.JSON:
            raise ValueError("JSON evidence requires a JSON document")
        start, end = json_value_span(document.pages[0].text, location.pointer)
        span = PageLocation(page_number=1, start=start, end=end)
        if location.span is not None and location.span != span:
            raise ValueError("JSON evidence span does not match its pointer")
        location = JsonLocation(pointer=location.pointer, span=span)
    else:
        span = location

    if span.page_number > len(document.pages):
        raise ValueError("evidence page is outside the document")
    text = document.pages[span.page_number - 1].text
    if span.end > len(text):
        raise ValueError("evidence span is outside the page")
    return text[span.start:span.end], location


def make_evidence(
    document: IngestedDocument,
    location: PageLocation | JsonLocation,
    *,
    field_path: str,
    raw_value: JsonValue,
    method: ExtractionMethod,
    normalized_value: JsonValue = None,
    effective_at: DocumentTime | None = None,
    context: str | None = None,
    qualifiers: tuple[str, ...] = (),
) -> FieldEvidence:
    quote, anchored = _resolve(document, location)
    return FieldEvidence(
        field_path=field_path,
        raw_value=raw_value,
        normalized_value=normalized_value,
        document_id=document.document_id,
        document_role=document.role,
        document_type=document.metadata.document_type,
        effective_at=effective_at if effective_at is not None else document.metadata.effective_at,
        location=anchored,
        quote=quote,
        method=method,
        context=context,
        qualifiers=qualifiers,
    )


def verify_evidence(document: IngestedDocument, evidence: FieldEvidence) -> None:
    """Raise ValueError for mismatched provenance, bounds, or quotation."""
    if (
        evidence.document_id != document.document_id
        or evidence.document_role != document.role
        or evidence.document_type != document.metadata.document_type
    ):
        raise ValueError("evidence does not describe this document version")
    quote, _ = _resolve(document, evidence.location)
    if evidence.quote != quote:
        raise ValueError("evidence quote does not match the document snapshot")
