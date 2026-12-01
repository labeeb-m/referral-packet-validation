"""Build role-isolated extraction and comparison requests."""

from dataclasses import dataclass
from hashlib import sha256

from ..providers.contracts import CompletionRequest, compact_json
from ..providers.execution import request_for, wire_schema
from ..schemas.completeness import CompletenessProfile
from ..schemas.documents import DocumentRole, IngestedDocument
from .baseline_contracts import ExtractedObservations, FindingsDraft
from .baseline_prompts import COMPARISON, EXTRACTION


@dataclass(frozen=True, slots=True)
class InputDocument:
    alias: str
    document: IngestedDocument

    def metadata_payload(self) -> dict:
        return {
            "alias": self.alias,
            "role": self.document.role,
            "format": self.document.format,
            "metadata": self.document.metadata.model_dump(mode="json"),
            "unavailable_pages": self.document.pages_without_text,
        }

    def original_payload(self) -> dict:
        return self.metadata_payload() | {
            "pages": [page.model_dump(mode="json") for page in self.document.pages if page.has_text]
        }


@dataclass(frozen=True, slots=True)
class Extraction:
    documents: tuple[InputDocument, ...]
    response: ExtractedObservations


def extraction_request(
    documents: tuple[InputDocument, ...], profile: CompletenessProfile
) -> CompletionRequest:
    return request_for("extract_" + documents[0].document.role.value, EXTRACTION, {
        "role": documents[0].document.role,
        "completeness_profile": profile.model_dump(mode="json"),
        "documents": [item.original_payload() for item in documents],
    }, ExtractedObservations)


def comparison_request(
    all_documents: tuple[InputDocument, ...],
    extractions: tuple[Extraction, ...],
    profile: CompletenessProfile,
    *,
    complete: bool,
    include_originals: bool,
    include_observations: bool,
) -> CompletionRequest:
    covered = {item.alias for unit in extractions for item in unit.documents}
    body = {
        "completeness_profile": profile.model_dump(mode="json"),
        "coverage_complete": complete,
        "unprocessed_document_aliases": [item.alias for item in all_documents if item.alias not in covered],
        "documents": {
            role: [
                item.original_payload() if include_originals else item.metadata_payload()
                for item in all_documents if item.alias in covered and item.document.role is role
            ]
            for role in DocumentRole
        },
        "observations": {
            role: [
                observation.model_dump(mode="json")
                for unit in extractions if unit.documents[0].document.role is role
                for observation in unit.response.observations
            ] if include_observations else None
            for role in DocumentRole
        },
    }
    return request_for("compare", COMPARISON, body, FindingsDraft)


def prompt_fingerprint() -> str:
    artifacts = [
        EXTRACTION, COMPARISON, wire_schema(ExtractedObservations), wire_schema(FindingsDraft)
    ]
    return sha256(compact_json(artifacts).encode("utf-8")).hexdigest()
