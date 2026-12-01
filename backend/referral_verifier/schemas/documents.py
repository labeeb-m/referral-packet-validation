"""Immutable original documents and their text snapshots."""

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _preserve_time_precision(value: Any) -> date | datetime:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError("document time requires an ISO date or timestamp")
    if len(value) > 10 and value[10] in "Tt ":
        return datetime.fromisoformat(value)
    return date.fromisoformat(value)


DocumentTime = Annotated[date | datetime, BeforeValidator(_preserve_time_precision)]


class DocumentRole(StrEnum):
    SOURCE_RECORD = "source_record"
    REFERRAL_PACKET = "referral_packet"


class DocumentFormat(StrEnum):
    PDF = "pdf"
    TEXT = "txt"
    JSON = "json"


class DocumentType(StrEnum):
    ADMISSION_HISTORY = "admission_history"
    MEDICATION_ORDERS = "medication_orders"
    PROGRESS_NOTE = "progress_note"
    PT_ASSESSMENT = "pt_assessment"
    ALLERGY_RECORD = "allergy_record"
    DISCHARGE_PLANNING = "discharge_planning"
    REFERRAL_PACKET = "referral_packet"
    OTHER = "other"


class DocumentMetadata(FrozenModel):
    document_type: DocumentType | None = None
    patient_id: NonBlank | None = None
    encounter_id: NonBlank | None = None
    created_at: DocumentTime | None = None
    effective_at: DocumentTime | None = None
    finalized: bool | None = Field(default=None, strict=True)


class IngestedMetadata(DocumentMetadata):
    document_type: DocumentType


class PageText(FrozenModel):
    number: int = Field(ge=1)
    text: str = Field(repr=False)

    @property
    def has_text(self) -> bool:
        return bool(self.text.strip())


class IngestedDocument(FrozenModel):
    document_id: NonBlank
    original_filename: NonBlank
    role: DocumentRole
    format: DocumentFormat
    metadata: IngestedMetadata
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    pages: tuple[PageText, ...] = Field(min_length=1)
    original_bytes: bytes = Field(repr=False, exclude=True)
    review_draft: bool = False

    @model_validator(mode="after")
    def validate_snapshot(self) -> Self:
        if any(number != page.number for number, page in enumerate(self.pages, start=1)):
            raise ValueError("document pages must be numbered consecutively from one")
        if not any(page.has_text for page in self.pages):
            raise ValueError("document snapshot requires extractable text")
        if (self.metadata.document_type is DocumentType.REFERRAL_PACKET) != (
            self.role is DocumentRole.REFERRAL_PACKET
        ):
            raise ValueError("document type conflicts with its role")
        return self

    @property
    def pages_without_text(self) -> tuple[int, ...]:
        return tuple(page.number for page in self.pages if not page.has_text)


class IngestedCase(FrozenModel):
    case_id: NonBlank
    source_records: tuple[IngestedDocument, ...] = Field(min_length=1)
    referral_packet: IngestedDocument

    @model_validator(mode="after")
    def validate_documents(self) -> Self:
        if self.referral_packet.role is not DocumentRole.REFERRAL_PACKET or any(
            doc.role is not DocumentRole.SOURCE_RECORD for doc in self.source_records
        ):
            raise ValueError("case document roles must match their input positions")
        documents = (*self.source_records, self.referral_packet)
        if len({document.document_id for document in documents}) != len(documents):
            raise ValueError("case contains duplicate documents")
        for field in ("patient_id", "encounter_id"):
            identifiers = {getattr(document.metadata, field) for document in documents} - {None}
            if len(identifiers) > 1:
                raise ValueError(f"case documents disagree on {field}")
        return self
