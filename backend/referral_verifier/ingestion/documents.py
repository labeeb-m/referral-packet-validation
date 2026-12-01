"""In-memory ingestion with bounded inputs and explicit parse failures."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path, PureWindowsPath

import pymupdf
from pydantic import Field, ValidationError

from ..schemas.documents import (
    DocumentFormat,
    DocumentMetadata,
    DocumentRole,
    DocumentTime,
    DocumentType,
    FrozenModel,
    IngestedCase,
    IngestedDocument,
    IngestedMetadata,
    PageText,
)
from .json_text import parse_json


class IngestionCode(StrEnum):
    UNSAFE_FILENAME = "unsafe_filename"
    UNSUPPORTED_FORMAT = "unsupported_format"
    INVALID_DOCUMENT = "invalid_document"
    INVALID_METADATA = "invalid_metadata"
    NO_EXTRACTABLE_TEXT = "no_extractable_text"
    LIMIT_EXCEEDED = "limit_exceeded"
    READ_FAILED = "read_failed"
    INVALID_CASE = "invalid_case"


class IngestionError(ValueError):
    def __init__(self, code: IngestionCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class IngestionLimits(FrozenModel):
    max_file_bytes: int = Field(default=5 * 1024 * 1024, ge=1, strict=True)
    max_documents: int = Field(default=16, ge=2, strict=True)
    max_pdf_pages: int = Field(default=100, ge=1, strict=True)
    max_extracted_chars: int = Field(default=5 * 1024 * 1024, ge=1, strict=True)


DEFAULT_LIMITS = IngestionLimits()
_UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED_FILENAME = re.compile(
    r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9\u00b9\u00b2\u00b3]",
    re.IGNORECASE,
)
_BINARY_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_PDF_DATE = re.compile(
    r"(?:D:)?(\d{4})(\d{2})(\d{2})(?:(\d{2})(\d{2})(\d{2})(Z|[+-]\d{2}'?\d{2}'?)?)?"
)


@dataclass(frozen=True, slots=True)
class DocumentInput:
    filename: str
    content: bytes = field(repr=False)
    metadata: DocumentMetadata = DocumentMetadata()

    @classmethod
    def from_path(
        cls,
        path: Path,
        *,
        metadata: DocumentMetadata = DocumentMetadata(),
        limits: IngestionLimits = DEFAULT_LIMITS,
    ) -> "DocumentInput":
        try:
            with path.open("rb") as stream:
                content = stream.read(limits.max_file_bytes + 1)
        except OSError:
            raise IngestionError(IngestionCode.READ_FAILED, "Could not read the document.") from None
        _check_size(content, limits)
        return cls(filename=path.name, content=content, metadata=metadata)


def _check_size(content: bytes, limits: IngestionLimits) -> None:
    if len(content) > limits.max_file_bytes:
        raise IngestionError(IngestionCode.LIMIT_EXCEEDED, "Document exceeds the file size limit.")
    if not content:
        raise IngestionError(IngestionCode.NO_EXTRACTABLE_TEXT, "Document is empty.")


def _document_format(filename: str) -> DocumentFormat:
    path = PureWindowsPath(filename)
    if (
        not filename
        or filename != filename.strip()
        or filename.endswith(".")
        or len(filename) > 255
        or _UNSAFE_FILENAME.search(filename)
        or _RESERVED_FILENAME.fullmatch(filename.partition(".")[0].rstrip())
    ):
        raise IngestionError(IngestionCode.UNSAFE_FILENAME, "Expected a safe original filename.")
    try:
        return DocumentFormat(path.suffix[1:].lower())
    except ValueError:
        raise IngestionError(
            IngestionCode.UNSUPPORTED_FORMAT, "Supported formats are PDF, TXT, and JSON."
        ) from None


def _pdf_creation_time(value: str) -> DocumentTime | None:
    match = _PDF_DATE.fullmatch(value)
    if match is None:
        return None
    year, month, day, hour, minute, second, zone = match.groups()
    calendar_date = f"{year}-{month}-{day}"
    try:
        if hour is None:
            return date.fromisoformat(calendar_date)
        offset = (zone or "").replace("'", "")
        return datetime.fromisoformat(f"{calendar_date}T{hour}:{minute}:{second}{offset}")
    except ValueError:
        return None


def _read_pdf(
    content: bytes, limits: IngestionLimits
) -> tuple[tuple[PageText, ...], DocumentMetadata]:
    if not content.startswith(b"%PDF-"):
        raise IngestionError(IngestionCode.INVALID_DOCUMENT, "File has no PDF signature.")
    try:
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            if pdf.needs_pass or pdf.is_encrypted:
                raise IngestionError(IngestionCode.UNSUPPORTED_FORMAT, "Encrypted PDF is unsupported.")
            if pdf.page_count > limits.max_pdf_pages:
                raise IngestionError(IngestionCode.LIMIT_EXCEEDED, "PDF exceeds the page limit.")
            pages = []
            char_count = 0
            for number, page in enumerate(pdf, start=1):
                text = page.get_text("text", sort=False)
                char_count += len(text)
                if char_count > limits.max_extracted_chars:
                    raise IngestionError(
                        IngestionCode.LIMIT_EXCEEDED, "PDF exceeds the extracted text limit."
                    )
                pages.append(PageText(number=number, text=text))
            creation_date = (pdf.metadata or {}).get("creationDate", "")
            return tuple(pages), DocumentMetadata(created_at=_pdf_creation_time(creation_date))
    except IngestionError:
        raise
    except (pymupdf.FileDataError, RuntimeError, ValueError):
        raise IngestionError(IngestionCode.INVALID_DOCUMENT, "PDF parsing failed.") from None


def _read_text(
    content: bytes, fmt: DocumentFormat, limits: IngestionLimits
) -> tuple[tuple[PageText, ...], DocumentMetadata]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IngestionError(IngestionCode.INVALID_DOCUMENT, "Expected UTF-8 text.") from None
    if len(text) > limits.max_extracted_chars:
        raise IngestionError(IngestionCode.LIMIT_EXCEEDED, "Document exceeds the text limit.")
    if _BINARY_CONTROLS.search(text) or content.startswith(b"%PDF-"):
        raise IngestionError(IngestionCode.INVALID_DOCUMENT, "File is incompatible with its format.")
    metadata = DocumentMetadata()
    if fmt is DocumentFormat.JSON:
        try:
            value = parse_json(text)
        except (ValueError, ArithmeticError, RecursionError):
            raise IngestionError(IngestionCode.INVALID_DOCUMENT, "JSON parsing failed.") from None
        if isinstance(value, dict) and isinstance(value.get("metadata"), dict):
            recognized = {
                key: item for key, item in value["metadata"].items()
                if key in DocumentMetadata.model_fields
            }
            try:
                metadata = DocumentMetadata.model_validate(recognized)
            except ValidationError:
                raise IngestionError(IngestionCode.INVALID_METADATA, "Invalid JSON metadata.") from None
    return (PageText(number=1, text=text),), metadata


def ingest_document(
    document: DocumentInput,
    role: DocumentRole,
    *,
    limits: IngestionLimits = DEFAULT_LIMITS,
) -> IngestedDocument:
    """Preserve source bytes and exact parser output without modifying any input."""
    if not isinstance(document.content, bytes):
        raise TypeError("DocumentInput.content must be immutable bytes")
    role = DocumentRole(role)
    fmt = _document_format(document.filename)
    _check_size(document.content, limits)
    if fmt is DocumentFormat.PDF:
        pages, detected = _read_pdf(document.content, limits)
    else:
        pages, detected = _read_text(document.content, fmt, limits)
    if not any(page.has_text for page in pages):
        raise IngestionError(
            IngestionCode.NO_EXTRACTABLE_TEXT, "Document has no extractable text. OCR is out of scope."
        )

    supplied_metadata = document.metadata.model_dump(exclude_none=True)
    detected_metadata = detected.model_dump(exclude_none=True)
    if fmt is DocumentFormat.JSON and any(
        key in detected_metadata and detected_metadata[key] != value
        for key, value in supplied_metadata.items()
    ):
        raise IngestionError(IngestionCode.INVALID_METADATA, "Supplied and embedded metadata conflict.")

    default_type = (
        DocumentType.REFERRAL_PACKET if role is DocumentRole.REFERRAL_PACKET else DocumentType.OTHER
    )
    metadata = IngestedMetadata.model_validate(
        {"document_type": default_type} | detected_metadata | supplied_metadata
    )
    if (metadata.document_type is DocumentType.REFERRAL_PACKET) != (
        role is DocumentRole.REFERRAL_PACKET
    ):
        raise IngestionError(IngestionCode.INVALID_METADATA, "Document type conflicts with its role.")

    digest = sha256(document.content).hexdigest()
    identity = json.dumps([role, document.filename, digest, metadata.model_dump(mode="json")])
    return IngestedDocument(
        document_id=sha256(identity.encode("utf-8")).hexdigest(),
        original_filename=document.filename,
        role=role,
        format=fmt,
        metadata=metadata,
        content_hash=digest,
        original_bytes=document.content,
        pages=pages,
    )


def ingest_case(
    case_id: str,
    source_records: Sequence[DocumentInput],
    referral_packet: DocumentInput,
    *,
    limits: IngestionLimits = DEFAULT_LIMITS,
) -> IngestedCase:
    """Ingest at least one record and exactly one packet for a single episode."""
    if not case_id.strip() or not source_records:
        raise IngestionError(IngestionCode.INVALID_CASE, "Case ID and source records are required.")
    if len(source_records) + 1 > limits.max_documents:
        raise IngestionError(IngestionCode.LIMIT_EXCEEDED, "Case exceeds the document count limit.")
    sources = tuple(
        ingest_document(record, DocumentRole.SOURCE_RECORD, limits=limits) for record in source_records
    )
    packet = ingest_document(referral_packet, DocumentRole.REFERRAL_PACKET, limits=limits)
    try:
        return IngestedCase(case_id=case_id, source_records=sources, referral_packet=packet)
    except ValidationError as error:
        message = error.errors(include_input=False)[0]["msg"]
        raise IngestionError(IngestionCode.INVALID_CASE, message) from None
