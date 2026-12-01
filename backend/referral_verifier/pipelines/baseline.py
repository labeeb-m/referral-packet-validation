"""V1 runs all clinical reasoning through the configured model."""

from collections import Counter
from hashlib import sha256
from time import perf_counter
from uuid import uuid4

from ..providers.contracts import FailureCode, ModelConfig, ModelProvider, ProviderError, TokenUsage
from ..providers.execution import ModelExecution
from ..schemas.completeness import SNF_PROFILE, CompletenessProfile
from ..schemas.documents import DocumentRole, IngestedCase
from ..schemas.run import ComparisonInput, DocumentCoverage, RunMetrics, VerificationRun
from ..schemas.verification import FindingStatus, RunStatus, VerificationFinding
from .baseline_contracts import ExtractedObservations, FindingsDraft
from .baseline_findings import validate_extraction, validate_findings
from .baseline_input import (
    Extraction,
    InputDocument,
    comparison_request,
    extraction_request,
    prompt_fingerprint,
)
from .baseline_prompts import PROMPT_VERSION
from .trace import report_stage


_SPLITTABLE = {FailureCode.CONTEXT, FailureCode.OUTPUT_LIMIT}
_PARTIAL_FAILURES = _SPLITTABLE | {FailureCode.ATTEMPT_LIMIT}


async def _extract_role(
    execution: ModelExecution,
    documents: tuple[InputDocument, ...],
    profile: CompletenessProfile,
    warnings: list[str],
    *,
    reserve_attempts: int,
) -> list[Extraction]:
    pending = [documents]
    extracted = []
    while pending:
        group = pending.pop(0)
        request = extraction_request(group, profile)
        try:
            response = await execution.parse(
                request, ExtractedObservations, reserve_attempts=reserve_attempts
            )
        except ProviderError as error:
            if error.code in _SPLITTABLE and len(group) > 1:
                warnings.append(f"{request.purpose}:document_level_fallback")
                pending.extend((item,) for item in group)
                continue
            warnings.append(f"{request.purpose}:{error.code}")
            if error.code in (FailureCode.AUTH, FailureCode.ATTEMPT_LIMIT):
                break
        else:
            checked, citations_valid = validate_extraction(response, group)
            if not citations_valid:
                warnings.append(f"{request.purpose}:invalid_extraction_evidence")
            if not response.complete:
                warnings.append(f"{request.purpose}:model_reported_incomplete")
            extracted.append(Extraction(group, checked))
    return extracted


async def _compare(
    execution: ModelExecution,
    documents: tuple[InputDocument, ...],
    extractions: tuple[Extraction, ...],
    profile: CompletenessProfile,
    warnings: list[str],
    *,
    complete: bool,
) -> tuple[FindingsDraft, ComparisonInput]:
    for mode in ComparisonInput:
        originals = mode is not ComparisonInput.OBSERVATIONS
        observations = mode is not ComparisonInput.ORIGINALS
        request = comparison_request(
            documents, extractions, profile, complete=complete,
            include_originals=originals, include_observations=observations,
        )
        if not execution.fits(request):
            continue
        try:
            result = await execution.parse(request, FindingsDraft)
        except ProviderError as error:
            if error.code is not FailureCode.CONTEXT:
                raise
            continue
        if not originals:
            warnings.append("compare:observation_only_synthesis")
        if not observations:
            warnings.append("compare:original_text_only_synthesis")
        return result, mode
    raise ProviderError(FailureCode.CONTEXT)


def _coverage(
    documents: tuple[InputDocument, ...],
    extracted: tuple[InputDocument, ...],
    compared: tuple[InputDocument, ...],
    comparison_input: ComparisonInput | None,
) -> tuple[DocumentCoverage, ...]:
    extracted_ids = {item.alias for item in extracted}
    compared_ids = {item.alias for item in compared}
    coverage = []
    for item in documents:
        pages = tuple(page.number for page in item.document.pages if page.has_text)
        characters = sum(len(page.text) for page in item.document.pages if page.has_text)
        compared_characters = characters if item.alias in compared_ids else 0
        coverage.append(DocumentCoverage(
            document_id=item.document.document_id, role=item.document.role,
            total_pages=len(item.document.pages), unavailable_pages=item.document.pages_without_text,
            extracted_pages=pages if item.alias in extracted_ids else (),
            compared_pages=pages if item.alias in compared_ids else (),
            available_characters=characters,
            extracted_characters=characters if item.alias in extracted_ids else 0,
            compared_characters=compared_characters,
            original_characters_compared=(
                0 if comparison_input is ComparisonInput.OBSERVATIONS else compared_characters
            ),
        ))
    return tuple(coverage)


async def verify_synthetic_case(
    case: IngestedCase,
    provider: ModelProvider,
    config: ModelConfig,
    *,
    profile: CompletenessProfile = SNF_PROFILE,
) -> VerificationRun:
    """Run V1 on an ingested case known by the caller to be exclusively synthetic."""
    started = perf_counter()
    run_id = uuid4().hex
    execution = ModelExecution(provider, config)
    sources = tuple(
        InputDocument(f"S{index}", document)
        for index, document in enumerate(case.source_records, start=1)
    )
    packet = (InputDocument("P1", case.referral_packet),)
    documents = sources + packet
    warnings = []
    if provider.is_mock:
        warnings.append("mock_provider_no_model_performance")
    no_text = any(item.document.pages_without_text for item in documents)
    if no_text:
        warnings.append("document_pages_without_extractable_text")

    source_units = await _extract_role(execution, sources, profile, warnings, reserve_attempts=2)
    auth_failed = any(attempt.outcome == FailureCode.AUTH for attempt in execution.attempts)
    packet_units = [] if auth_failed else await _extract_role(
        execution, packet, profile, warnings, reserve_attempts=1
    )
    verification_started = perf_counter()
    units = tuple(source_units + packet_units)
    report_stage("baseline_extraction", units)
    extracted = tuple(item for unit in units for item in unit.documents)
    compared: tuple[InputDocument, ...] = ()
    comparison_input = None
    findings: tuple[VerificationFinding, ...] = ()
    complete_coverage = (
        not no_text and len(extracted) == len(documents) and all(unit.response.complete for unit in units)
    )
    if not (source_units and packet_units):
        warnings.append("compare:missing_extracted_role")
        budget_limited = any(
            item.endswith((FailureCode.CONTEXT, FailureCode.OUTPUT_LIMIT, FailureCode.ATTEMPT_LIMIT))
            for item in warnings
        )
        status = RunStatus.PARTIAL if not auth_failed and (units or budget_limited) else RunStatus.FAILED
    else:
        try:
            response, comparison_input = await _compare(
                execution, documents, units, profile, warnings, complete=complete_coverage
            )
        except ProviderError as error:
            warnings.append(f"compare:{error.code}")
            status = RunStatus.PARTIAL if error.code in _PARTIAL_FAILURES else RunStatus.FAILED
        else:
            compared = extracted
            if not response.complete:
                warnings.append("compare:model_reported_incomplete")
            if not response.findings:
                warnings.append("compare:no_findings_returned")
            findings, finding_warnings = validate_findings(
                response, compared, case.case_id, run_id,
                complete_coverage=complete_coverage and response.complete,
            )
            warnings.extend(finding_warnings)
            status = (
                RunStatus.COMPLETE
                if complete_coverage and response.complete and findings and not finding_warnings
                else RunStatus.PARTIAL
            )

    verification_ms = (perf_counter() - verification_started) * 1000
    attempts = tuple(execution.attempts)
    usage = TokenUsage(
        input_tokens=sum(item.usage.input_tokens for item in attempts if item.usage is not None),
        output_tokens=sum(item.usage.output_tokens for item in attempts if item.usage is not None),
    )
    usage_complete = bool(attempts) and all(item.usage is not None for item in attempts)
    if attempts and not usage_complete:
        warnings.append("provider_usage_incomplete")
    cost = None
    if config.pricing and not provider.is_mock and usage_complete:
        if all(
            item.reported_model is not None and item.reported_model in (config.model, config.model_version)
            for item in attempts
        ):
            cost = config.pricing.estimate(usage.input_tokens, usage.output_tokens)
        else:
            warnings.append("pricing_model_mismatch")
    counts = Counter(finding.status for finding in findings)
    return VerificationRun(
        run_id=run_id, case_id=case.case_id, provider=provider.name, mocked=provider.is_mock,
        status=status, config=config, profile_id=profile.profile_id,
        profile_revision=profile.revision,
        profile_sha256=sha256(profile.model_dump_json().encode("utf-8")).hexdigest(),
        prompt_version=PROMPT_VERSION, prompt_sha256=prompt_fingerprint(),
        comparison_input=comparison_input,
        coverage=_coverage(documents, extracted, compared, comparison_input), findings=findings,
        counts_by_status={key: counts[key] for key in FindingStatus},
        attempts=attempts, reported_usage=usage, token_usage_complete=usage_complete,
        estimated_cost_usd=cost, elapsed_ms=(perf_counter() - started) * 1000,
        warnings=tuple(dict.fromkeys(warnings)),
        metrics=RunMetrics(
            extraction_ms=(verification_started - started) * 1000,
            verification_ms=verification_ms,
            llm_requests=len(attempts),
            deterministic_extractions=0,
            llm_extractions=sum(len(unit.response.observations) for unit in units),
            deterministic_verifications=0,
            semantic_verifications=len(findings),
            unresolved_findings=counts[FindingStatus.UNCERTAIN],
        ),
        limitations=(
            "Verbatim evidence checks establish provenance. Clinical interpretation is model-generated.",
            "Text-only ingestion cannot assess images or scanned content.",
            "Finding counts describe classifications. Accuracy requires independent ground truth.",
        ),
    )
