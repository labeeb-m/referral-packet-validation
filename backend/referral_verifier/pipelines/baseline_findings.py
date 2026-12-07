"""Validate the anchors and assemble shared findings from model decisions."""

from ..schemas.documents import DocumentRole
from ..schemas.evidence import ExtractionMethod, FieldEvidence
from ..schemas.verification import FindingStatus, VerificationFinding, VerificationMethod
from ..verification.evidence import EvidenceCitation, anchor_citation
from .baseline_contracts import ExtractedObservations, FindingsDraft
from .baseline_fields import FieldResolver
from .baseline_input import InputDocument
from .trace import report_diagnostic


def _resolve(
    citations: tuple[EvidenceCitation, ...],
    documents: dict[str, InputDocument],
    field: str,
) -> tuple[tuple[FieldEvidence, ...], bool]:
    references = []
    valid = True
    for citation in citations:
        try:
            item = documents[citation.document]
            reference = anchor_citation(
                item.document, citation, field_path=field, method=ExtractionMethod.MODEL
            )
        except KeyError:
            valid = False
            report_diagnostic(
                "citation_rejected", reason="unknown_or_wrong_role_document_alias",
                field_path=field, citation=citation.model_dump(mode="json"),
            )
        except (ValueError, ArithmeticError, RecursionError):
            valid = False
        else:
            references.append(reference)
    return tuple(references), valid


def validate_extraction(
    response: ExtractedObservations, documents: tuple[InputDocument, ...]
) -> tuple[ExtractedObservations, bool]:
    indexed = {item.alias: item for item in documents}
    resolver = FieldResolver(tuple(item.document for item in documents))
    accepted = []
    for observation in response.observations:
        references, valid = _resolve(observation.evidence, indexed, observation.field_path)
        if valid:
            field, _ = resolver.resolve(observation.field_path, references)
            accepted.append(observation.model_copy(update={"field_path": field}))
    citations_valid = len(accepted) == len(response.observations)
    return ExtractedObservations(
        complete=response.complete and citations_valid, observations=tuple(accepted)
    ), citations_valid


def _needs_evidence(
    status: FindingStatus, source: tuple[FieldEvidence, ...], packet: tuple[FieldEvidence, ...]
) -> bool:
    if status in (FindingStatus.MATCHED, FindingStatus.CONTRADICTED):
        return not (source and packet)
    if status is FindingStatus.MISSING:
        return not (source or packet)
    if status is FindingStatus.UNSUPPORTED:
        return not packet
    return False


def validate_findings(
    response: FindingsDraft,
    documents: tuple[InputDocument, ...],
    case_id: str,
    run_id: str,
    *,
    complete_coverage: bool,
) -> tuple[tuple[VerificationFinding, ...], tuple[str, ...]]:
    sources = {item.alias: item for item in documents if item.document.role is DocumentRole.SOURCE_RECORD}
    packets = {item.alias: item for item in documents if item.document.role is DocumentRole.REFERRAL_PACKET}
    resolver = FieldResolver(tuple(item.document for item in documents))
    findings = []
    warnings = []
    for index, draft in enumerate(response.findings, start=1):
        field = draft.field_path or draft.claim_id
        if field is None:
            warnings.append("finding_missing_field_or_claim")
            continue
        source, valid_source = _resolve(draft.source_evidence, sources, field)
        packet, valid_packet = _resolve(draft.packet_evidence, packets, field)
        field_path = draft.field_path
        identity_resolved = True
        if field_path is not None and valid_source and valid_packet:
            resolved, identity_resolved = resolver.resolve(field_path, (*source, *packet))
            if field_path != resolved:
                field_path = resolved
                source = tuple(ref.model_copy(update={"field_path": resolved}) for ref in source)
                packet = tuple(ref.model_copy(update={"field_path": resolved}) for ref in packet)
        status, explanation = draft.status, draft.explanation
        correction = draft.suggested_correction
        if not (valid_source and valid_packet):
            reason = "invalid_evidence_reference"
            explanation = "A cited quotation could not be verified in the indicated document and location."
        elif _needs_evidence(status, source, packet):
            reason = "missing_evidence_reference"
            explanation = "The finding did not include the evidence needed for its status."
        elif not complete_coverage and status in (FindingStatus.MISSING, FindingStatus.UNSUPPORTED):
            reason = "insufficient_document_coverage"
            explanation = "Incomplete document coverage prevents establishing this documentation gap."
        elif not identity_resolved:
            reason = "unresolved_field_identity"
            explanation = "The cited records do not establish one unambiguous entity for this field."
        else:
            reason = None

        if reason is not None:
            warnings.append(reason)
            status = FindingStatus.UNCERTAIN
        if (
            not complete_coverage or reason is not None or not source
            or status not in (FindingStatus.MISSING, FindingStatus.CONTRADICTED)
        ):
            correction = None
        findings.append(VerificationFinding(
            finding_id=f"{run_id}:{index}", case_id=case_id, field_path=field_path,
            claim_id=draft.claim_id, status=status, reason_code=reason or draft.reason_code,
            explanation=explanation, source_evidence=source, packet_evidence=packet,
            suggested_correction=correction, method=VerificationMethod.SEMANTIC,
        ))
    return tuple(findings), tuple(dict.fromkeys(warnings))
