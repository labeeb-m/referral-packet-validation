"""Resolve model or rule citations to exact immutable document spans."""

from pydantic import Field

from ..ingestion.evidence import make_evidence, verify_evidence
from ..schemas.documents import FrozenModel, IngestedDocument, NonBlank
from ..schemas.evidence import ExtractionMethod, FieldEvidence, JsonLocation, PageLocation


class EvidenceCitation(FrozenModel):
    document: NonBlank
    page: int = Field(ge=1, strict=True)
    quote: str = Field(min_length=1, repr=False)
    start: int | None = Field(ge=0, strict=True)
    json_pointer: str | None
    raw_value: str | None = Field(repr=False)
    normalized_value: str | None = Field(repr=False)
    qualifiers: tuple[NonBlank, ...]


def _locate_on_page(document: IngestedDocument, citation: EvidenceCitation) -> PageLocation:
    if citation.page > len(document.pages):
        raise ValueError("citation page is outside the document")
    text = document.pages[citation.page - 1].text
    start = citation.start
    if start is None or not text.startswith(citation.quote, start):
        # Recover only when the exact quote is unique within the cited page.
        start = text.find(citation.quote)
        if start < 0 or text.find(citation.quote, start + 1) >= 0:
            raise ValueError("citation quote is missing or ambiguous on the cited page")
    return PageLocation(page_number=citation.page, start=start, end=start + len(citation.quote))


def anchor_citation(
    document: IngestedDocument,
    citation: EvidenceCitation,
    *,
    field_path: str,
    method: ExtractionMethod,
) -> FieldEvidence:
    if not citation.quote.strip():
        raise ValueError("citation quote must contain text")
    if citation.json_pointer is not None:
        if citation.page != 1:
            raise ValueError("JSON pointer must identify logical page 1")
        location = JsonLocation(pointer=citation.json_pointer)
    else:
        location = _locate_on_page(document, citation)

    reference = make_evidence(
        document,
        location,
        field_path=field_path,
        raw_value=citation.raw_value,
        normalized_value=citation.normalized_value,
        method=method,
        qualifiers=citation.qualifiers,
    )
    verify_evidence(document, reference.model_copy(update={"quote": citation.quote}))
    return reference
