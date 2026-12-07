"""Resolve model or rule citations to exact immutable document spans."""

from decimal import Decimal

from pydantic import Field

from ..ingestion.evidence import make_evidence
from ..ingestion.json_text import parse_json_value
from ..pipelines.trace import report_diagnostic
from ..schemas.documents import DocumentFormat, FrozenModel, IngestedDocument, NonBlank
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


class CitationRejected(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _locate_on_page(document: IngestedDocument, citation: EvidenceCitation) -> PageLocation:
    if citation.page > len(document.pages):
        raise CitationRejected("page_out_of_range", "citation page is outside the document")
    text = document.pages[citation.page - 1].text
    start = citation.start
    if start is None or not text.startswith(citation.quote, start):
        # Recover only when the exact quote is unique within the cited page.
        start = text.find(citation.quote)
        if start < 0:
            raise CitationRejected("quote_not_found", "citation quote is missing on the cited page")
        if text.find(citation.quote, start + 1) >= 0:
            raise CitationRejected("ambiguous_quote", "citation quote is ambiguous on the cited page")
    return PageLocation(page_number=citation.page, start=start, end=start + len(citation.quote))


def anchor_citation(
    document: IngestedDocument,
    citation: EvidenceCitation,
    *,
    field_path: str,
    method: ExtractionMethod,
) -> FieldEvidence:
    try:
        reference, recovery = _anchor(document, citation, field_path, method)
    except (ValueError, ArithmeticError, RecursionError) as error:
        if method is ExtractionMethod.MODEL:
            report_diagnostic(
                "citation_rejected", reason=str(error), rejection_code=getattr(error, "code", "invalid_location"),
                field_path=field_path,
                document_id=document.document_id, citation=citation.model_dump(mode="json"),
            )
        raise
    if recovery and method is ExtractionMethod.MODEL:
        report_diagnostic(
            "citation_recovered", recovery=recovery, field_path=field_path,
            document_id=document.document_id, location=reference.location.model_dump(mode="json"),
            citation=citation.model_dump(mode="json"),
        )
    return reference


def _same_json_value(left, right) -> bool:
    if type(left) is not type(right):
        return type(left) in (int, Decimal) and type(right) in (int, Decimal) and left == right
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_json_value(value, right[key]) for key, value in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_json_value(a, b) for a, b in zip(left, right))
    return left == right


def _equivalent_token(original: str, quote: str) -> bool:
    value = parse_json_value(original)
    if isinstance(value, str) and quote == value:
        return True
    try:
        return _same_json_value(value, parse_json_value(quote))
    except (ValueError, ArithmeticError, RecursionError):
        return False


def _anchor(
    document: IngestedDocument, citation: EvidenceCitation, field_path: str, method: ExtractionMethod,
) -> tuple[FieldEvidence, str | None]:
    if not citation.quote.strip():
        raise CitationRejected("empty_quote", "citation quote must contain text")

    def at(location: PageLocation | JsonLocation) -> FieldEvidence:
        return make_evidence(
            document, location, field_path=field_path, raw_value=citation.raw_value,
            normalized_value=citation.normalized_value, method=method, qualifiers=citation.qualifiers,
        )

    if citation.json_pointer is None:
        location = _locate_on_page(document, citation)
        recovery = "exact_quote_offset" if citation.start is not None and location.start != citation.start else None
        return at(location), recovery
    if citation.page != 1 or document.format is not DocumentFormat.JSON:
        raise CitationRejected("pointer_requires_json_page", "JSON pointer must identify logical page 1 of a JSON document")

    try:
        reference = at(JsonLocation(pointer=citation.json_pointer))
    except (ValueError, IndexError):
        # With no valid pointer, require two agreeing signals: an exact quote and its stated offset.
        if method is ExtractionMethod.MODEL and citation.start is not None:
            page = document.pages[0].text
            if page.find(citation.quote) == citation.start and page.find(citation.quote, citation.start + 1) < 0:
                return at(PageLocation(page_number=1, start=citation.start,
                                       end=citation.start + len(citation.quote))), "invalid_pointer_verified_offset"
        raise CitationRejected("invalid_json_pointer", "JSON pointer does not identify a value in the original document") from None

    span = reference.location.span
    page = document.pages[0].text
    exact_offset = citation.start is not None and page.startswith(citation.quote, citation.start)
    if reference.quote == citation.quote or (
        method is ExtractionMethod.MODEL and _equivalent_token(reference.quote, citation.quote)
    ):
        if method is ExtractionMethod.MODEL and exact_offset and not (
            span.start <= citation.start and citation.start + len(citation.quote) <= span.end
        ):
            raise CitationRejected("conflicting_citation_location", "the quoted offset and JSON pointer select different locations")
        if reference.quote == citation.quote:
            recovery = "exact_json_pointer_offset" if citation.start not in (None, span.start) else None
            return reference, recovery
        return reference, "equivalent_json_token"
    if method is not ExtractionMethod.MODEL:
        raise CitationRejected("pointer_quote_mismatch", "evidence quote does not match the document snapshot")

    # A verbatim excerpt can be within the token, or quote its single object member.
    # An arbitrary wider excerpt could include other entities or competing values.
    member = False
    if citation.json_pointer:
        key = citation.json_pointer.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")
        try:
            candidate = parse_json_value("{" + citation.quote + "}")
            if list(candidate) == [key] and _same_json_value(candidate[key], parse_json_value(reference.quote)):
                member = citation.quote.rstrip().endswith(reference.quote)
        except (ValueError, ArithmeticError, RecursionError):
            pass
    matches = []
    window_start = max(0, span.end - len(citation.quote)) if member else span.start
    window_start = min(window_start, span.start)
    window_end = span.end + len(citation.quote) - len(citation.quote.rstrip()) if member else span.end
    start = page.find(citation.quote, window_start, window_end)
    while start >= 0:
        end = start + len(citation.quote)
        if (span.start <= start and end <= span.end) or (
            member and start < span.start and start + len(citation.quote.rstrip()) == span.end
        ):
            matches.append(start)
            if len(matches) > 1:
                raise CitationRejected("ambiguous_pointer_quote", "multiple quotes fit within the cited JSON value")
        start = page.find(citation.quote, start + 1, window_end)
    if matches:
        start, = matches
        if exact_offset and citation.start != start:
            raise CitationRejected("conflicting_citation_location", "the quoted offset and JSON pointer select different locations")
        location = PageLocation(page_number=1, start=start, end=start + len(citation.quote))
        return at(location), "verbatim_quote_context_at_pointer"
    raise CitationRejected("pointer_quote_mismatch", "evidence quote does not match the value or context at its JSON pointer")
