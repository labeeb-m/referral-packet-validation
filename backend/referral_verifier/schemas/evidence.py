"""Evidence locations and distinct states for observed and unavailable values."""

import re
from enum import StrEnum
from typing import Annotated, Generic, Self, TypeVar

from pydantic import Field, JsonValue, model_validator

from .documents import DocumentRole, DocumentTime, DocumentType, FrozenModel, NonBlank


class ExtractionMethod(StrEnum):
    STRUCTURED = "structured"
    RULE = "rule"
    MODEL = "model"
    MANUAL = "manual"


class PageLocation(FrozenModel):
    page_number: int = Field(ge=1, strict=True)
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.end <= self.start:
            raise ValueError("evidence end must follow start")
        return self


JsonPointer = Annotated[str, Field(pattern=r"^(?:/[^/]*)*$")]


class JsonLocation(FrozenModel):
    pointer: JsonPointer
    span: PageLocation | None = None

    @model_validator(mode="after")
    def validate_location(self) -> Self:
        if re.search(r"~(?![01])", self.pointer):
            raise ValueError("JSON pointer has an invalid escape")
        if self.span is not None and self.span.page_number != 1:
            raise ValueError("JSON has one logical page")
        return self


class FieldEvidence(FrozenModel):
    field_path: NonBlank
    raw_value: JsonValue = Field(repr=False)
    normalized_value: JsonValue = Field(default=None, repr=False)
    document_id: NonBlank
    document_role: DocumentRole
    document_type: DocumentType
    effective_at: DocumentTime | None = None
    location: PageLocation | JsonLocation
    quote: str = Field(min_length=1, repr=False)
    method: ExtractionMethod
    context: str | None = Field(default=None, repr=False)
    qualifiers: tuple[NonBlank, ...] = ()


class ValueState(StrEnum):
    DOCUMENTED = "DOCUMENTED"
    EXPLICIT_ABSENCE = "EXPLICIT_ABSENCE"
    UNKNOWN = "UNKNOWN"
    NOT_DOCUMENTED = "NOT_DOCUMENTED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"


T = TypeVar("T")


class Observation(FrozenModel, Generic[T]):
    state: ValueState
    value: T | None = Field(default=None, repr=False)
    evidence: tuple[FieldEvidence, ...] = ()

    @model_validator(mode="after")
    def validate_state(self) -> Self:
        if self.state is ValueState.DOCUMENTED:
            if self.value is None or not self.evidence:
                raise ValueError("a documented value requires a value and evidence")
        elif self.value is not None:
            raise ValueError("only a documented observation may hold a value")
        if self.state is ValueState.EXPLICIT_ABSENCE and not self.evidence:
            raise ValueError("explicit absence requires evidence")
        return self
