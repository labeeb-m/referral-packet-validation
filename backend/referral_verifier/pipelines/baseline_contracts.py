"""Wire schemas for model output before local evidence and provenance assembly."""

from pydantic import Field

from ..schemas.documents import FrozenModel, NonBlank
from ..schemas.verification import FindingStatus
from ..verification.evidence import EvidenceCitation


class ExtractedObservation(FrozenModel):
    field_path: NonBlank
    statement: NonBlank = Field(repr=False)
    evidence: tuple[EvidenceCitation, ...] = Field(min_length=1)


class ExtractedObservations(FrozenModel):
    complete: bool = Field(strict=True)
    observations: tuple[ExtractedObservation, ...]


class FindingDraft(FrozenModel):
    field_path: NonBlank | None
    claim_id: NonBlank | None
    status: FindingStatus
    reason_code: NonBlank
    explanation: NonBlank = Field(repr=False)
    source_evidence: tuple[EvidenceCitation, ...]
    packet_evidence: tuple[EvidenceCitation, ...]
    suggested_correction: NonBlank | None = Field(repr=False)


class FindingsDraft(FrozenModel):
    complete: bool = Field(strict=True)
    findings: tuple[FindingDraft, ...]
