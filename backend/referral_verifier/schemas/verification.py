"""Shared findings and run outcomes for future verification variants."""

from enum import StrEnum
from typing import Self

from pydantic import model_validator

from .documents import DocumentRole, FrozenModel, NonBlank
from .evidence import FieldEvidence


class FindingStatus(StrEnum):
    MATCHED = "MATCHED"
    CONTRADICTED = "CONTRADICTED"
    MISSING = "MISSING"
    UNSUPPORTED = "UNSUPPORTED"
    UNCERTAIN = "UNCERTAIN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class RunStatus(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


class VerificationMethod(StrEnum):
    DETERMINISTIC = "deterministic"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"
    MANUAL = "manual"


class ReviewStatus(StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    EDITED = "EDITED"


class VerificationFinding(FrozenModel):
    finding_id: NonBlank
    case_id: NonBlank
    field_path: NonBlank | None = None
    claim_id: NonBlank | None = None
    status: FindingStatus
    reason_code: NonBlank
    explanation: NonBlank
    source_evidence: tuple[FieldEvidence, ...] = ()
    packet_evidence: tuple[FieldEvidence, ...] = ()
    suggested_correction: NonBlank | None = None
    method: VerificationMethod
    review_status: ReviewStatus = ReviewStatus.PENDING

    @model_validator(mode="after")
    def validate_finding(self) -> Self:
        if not (self.field_path or self.claim_id):
            raise ValueError("a finding requires a field path or claim ID")
        if any(e.document_role is not DocumentRole.SOURCE_RECORD for e in self.source_evidence):
            raise ValueError("source evidence must refer to source records")
        if any(e.document_role is not DocumentRole.REFERRAL_PACKET for e in self.packet_evidence):
            raise ValueError("packet evidence must refer to the referral packet")
        if self.suggested_correction is not None and not self.source_evidence:
            raise ValueError("a suggested correction requires source evidence")
        return self
