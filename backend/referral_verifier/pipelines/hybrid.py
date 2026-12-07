"""Independent hybrid runs using the common verification response."""

from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Mapping
from hashlib import sha256
from time import perf_counter
from uuid import uuid4

from ..extraction.facts import DocumentFacts, category_for, needed_categories
from ..extraction.model import extract_with_model, extraction_fingerprint
from ..extraction.hybrid import extract_hybrid
from ..extraction.text_rules import FIELD_ALIASES
from ..providers.contracts import ModelConfig, ModelProvider, TokenUsage
from ..providers.execution import ModelExecution
from ..schemas.completeness import SNF_PROFILE, CompletenessProfile
from ..schemas.documents import DocumentRole, IngestedCase, IngestedDocument
from ..schemas.evidence import ExtractionMethod, JsonLocation
from ..schemas.run import ComparisonInput, DocumentCoverage, RunMetrics, VerificationRun
from ..schemas.verification import FindingStatus, RunStatus, VerificationFinding, VerificationMethod
from ..verification.comparison import Outcome, compare_documents, resolve_unanimous
from ..verification.corrections import suggest_correction
from ..verification.reconciliation import DEFAULT_SOURCE_POLICY, SourcePolicy, SourceReconciler
from ..verification.semantic import adjudicate, semantic_fingerprint
from .trace import report_stage


Extract = Callable[[IngestedDocument], Awaitable[DocumentFacts]]


def _compared_spans(item: DocumentFacts) -> tuple[tuple[int, ...], int]:
    spans = defaultdict(set)
    for fact in item.facts:
        for ref in fact.observation.evidence:
            span = ref.location.span if isinstance(ref.location, JsonLocation) else ref.location
            if span:
                spans[span.page_number].add((span.start, span.end))
    compared = 0
    for ranges in spans.values():
        previous_end = 0
        for start, end in sorted(ranges):
            compared += max(0, end - max(start, previous_end))
            previous_end = max(previous_end, end)
    return tuple(sorted(spans)), compared


def _coverage(item: DocumentFacts) -> DocumentCoverage:
    pages = tuple(p.number for p in item.document.pages if p.has_text)
    chars = sum(len(p.text) for p in item.document.pages if p.has_text)
    processed = bool(item.methods)
    compared_pages, compared_characters = _compared_spans(item)
    return DocumentCoverage(
        document_id=item.document.document_id, role=item.document.role,
        total_pages=len(item.document.pages), unavailable_pages=item.document.pages_without_text,
        extracted_pages=pages if processed else (), compared_pages=compared_pages,
        available_characters=chars, extracted_characters=chars if processed else 0,
        compared_characters=compared_characters, original_characters_compared=0,
        assessed_categories=tuple(sorted(item.assessed)),
        unassessed_categories=tuple(sorted(item.scope - item.assessed)),
        extraction_methods=tuple(sorted(item.methods)),
        assessed_categories_by_method={
            method.value: tuple(sorted(categories)) for method, categories in item.method_categories
        },
    )


def _finding(
    outcome: Outcome, case_id: str, run_id: str, index: int, *,
    documents: tuple[DocumentFacts, ...], corrections: bool,
) -> VerificationFinding:
    correction = suggest_correction(outcome) if corrections else None
    category = category_for(outcome.field.field)

    def scope(role: DocumentRole) -> tuple[str, ...]:
        return tuple(
            item.document.document_id for item in documents
            if item.document.role is role and category in item.scope
        )

    return VerificationFinding(
        finding_id=f"{run_id}:{index}", case_id=case_id, field_path=outcome.field.path,
        status=outcome.status, reason_code=outcome.reason, explanation=outcome.explanation,
        source_evidence=outcome.source.evidence, packet_evidence=outcome.packet.evidence,
        method=outcome.method, correction=correction,
        suggested_correction=correction.suggested_replacement if correction else None,
        superseded_source_evidence=outcome.source.superseded,
        source_scope_document_ids=scope(DocumentRole.SOURCE_RECORD),
        packet_scope_document_ids=scope(DocumentRole.REFERRAL_PACKET),
    )


async def _run(
    case: IngestedCase,
    extract: Extract,
    execution: ModelExecution | None,
    profile: CompletenessProfile,
    pipeline: str,
    *, source_policy: SourcePolicy | None = None,
    reconcile_sources: bool = True, semantic_enabled: bool = True,
) -> VerificationRun:
    started = perf_counter()
    run_id = uuid4().hex
    documents = (*case.source_records, case.referral_packet)
    extracted = tuple([await extract(document) for document in documents])
    report_stage("hybrid_extraction", extracted)
    extraction_ms = (perf_counter() - started) * 1000
    verification_started = perf_counter()
    reconcile = (
        SourceReconciler(extracted[:-1], case.referral_packet, source_policy)
        if source_policy and reconcile_sources else resolve_unanimous
    )
    outcomes = compare_documents(extracted[:-1], extracted[-1:], profile, source_resolver=reconcile)
    warnings = [warning for item in extracted for warning in item.warnings]
    semantic_incomplete = False
    resolved = []
    for outcome in outcomes:
        if source_policy and semantic_enabled:
            outcome, warning = await adjudicate(outcome, extracted, execution)
            if warning:
                warnings.append(warning)
                if warning != "semantic:insufficient_retrieval":
                    semantic_incomplete = True
        resolved.append(outcome)
    findings = tuple(
        _finding(
            item, case.case_id, run_id, index, documents=extracted, corrections=source_policy is not None
        )
        for index, item in enumerate(resolved, start=1)
    )
    verification_ms = (perf_counter() - verification_started) * 1000
    coverage = tuple(_coverage(item) for item in extracted)
    if any(item.unavailable_pages for item in coverage):
        warnings.append("document_pages_without_extractable_text")
    if any(item.unassessed_categories for item in coverage):
        warnings.append("incomplete_category_coverage")
    complete = not semantic_incomplete and all(
        not item.unavailable_pages and not item.unassessed_categories for item in coverage
    )
    status = RunStatus.COMPLETE if complete else RunStatus.PARTIAL
    if not any(item.methods for item in extracted):
        status = RunStatus.FAILED

    config = execution.config if execution else None
    provider = execution.provider if execution else None
    mocked = bool(provider and provider.is_mock)
    attempts = tuple(execution.attempts) if execution else ()
    use = TokenUsage(
        input_tokens=sum(item.usage.input_tokens for item in attempts if item.usage),
        output_tokens=sum(item.usage.output_tokens for item in attempts if item.usage),
    )
    usage_complete = all(item.usage is not None for item in attempts)
    if not usage_complete:
        warnings.append("provider_usage_incomplete")
    if mocked:
        warnings.append("mock_provider_no_model_performance")
    cost = None
    if config and config.pricing and not mocked and attempts and usage_complete:
        if all(
            item.reported_model is not None and item.reported_model in (config.model, config.model_version)
            for item in attempts
        ):
            cost = config.pricing.estimate(use.input_tokens, use.output_tokens)
        else:
            warnings.append("pricing_model_mismatch")
    counts = Counter(item.status for item in findings)
    methods = Counter(
        fact.observation.evidence[0].method for doc in extracted for fact in doc.facts
    )
    semantic_count = sum(item.method is VerificationMethod.SEMANTIC for item in findings)
    prompt_hash = extraction_fingerprint()
    if source_policy:
        prompt_hash = sha256((prompt_hash + semantic_fingerprint()).encode()).hexdigest()
    return VerificationRun(
        run_id=run_id, case_id=case.case_id, pipeline=pipeline,
        provider=provider.name if provider else "none", mocked=mocked, config=config, status=status,
        profile_id=profile.profile_id, profile_revision=profile.revision,
        profile_sha256=sha256(profile.model_dump_json().encode("utf-8")).hexdigest(),
        prompt_version="hybrid-semantic-2" if source_policy else "hybrid-extraction-2",
        prompt_sha256=prompt_hash,
        precedence_policy_sha256=(
            sha256(source_policy.model_dump_json().encode()).hexdigest() if source_policy else None
        ),
        comparison_input=ComparisonInput.OBSERVATIONS if any(item.facts for item in extracted) else None,
        coverage=coverage, findings=findings, counts_by_status={key: counts[key] for key in FindingStatus},
        attempts=attempts, reported_usage=use, token_usage_complete=usage_complete,
        estimated_cost_usd=cost, elapsed_ms=(perf_counter() - started) * 1000,
        warnings=tuple(dict.fromkeys(warnings)),
        limitations=(
            "Synthetic prototype. Document type limits the expected extraction scope.",
            "Verbatim citations establish provenance. They do not establish clinical correctness.",
            "Finding counts describe classifications. Accuracy requires independent ground truth.",
        ),
        metrics=RunMetrics(
            extraction_ms=extraction_ms, verification_ms=verification_ms, llm_requests=len(attempts),
            deterministic_extractions=methods[ExtractionMethod.RULE] + methods[ExtractionMethod.STRUCTURED],
            llm_extractions=methods[ExtractionMethod.MODEL],
            deterministic_verifications=len(findings) - semantic_count, semantic_verifications=semantic_count,
            unresolved_findings=counts[FindingStatus.UNCERTAIN],
        ),
    )


async def verify_v2(
    case: IngestedCase, provider: ModelProvider, config: ModelConfig,
    *, profile: CompletenessProfile = SNF_PROFILE,
) -> VerificationRun:
    """Extract with a model and perform all subsequent comparison deterministically."""
    execution = ModelExecution(provider, config)

    async def extract(document: IngestedDocument) -> DocumentFacts:
        return await extract_with_model(document, needed_categories(document), execution)

    return await _run(case, extract, execution, profile, "v2_llm_extraction")


async def verify_v3(
    case: IngestedCase, provider: ModelProvider | None = None, config: ModelConfig | None = None,
    *, profile: CompletenessProfile = SNF_PROFILE,
    aliases: Mapping[str, tuple[str, ...]] = FIELD_ALIASES,
) -> VerificationRun:
    """Use rules first, then ask the model to extract outstanding categories."""
    return await _verify_rule_hybrid(case, provider, config, profile, aliases, None)


async def verify_v4(
    case: IngestedCase, provider: ModelProvider | None = None, config: ModelConfig | None = None,
    *, profile: CompletenessProfile = SNF_PROFILE,
    aliases: Mapping[str, tuple[str, ...]] = FIELD_ALIASES,
    source_policy: SourcePolicy = DEFAULT_SOURCE_POLICY,
) -> VerificationRun:
    """Reconcile source history and selectively adjudicate narrative findings."""
    return await _verify_rule_hybrid(case, provider, config, profile, aliases, source_policy)


async def _verify_rule_hybrid(
    case: IngestedCase, provider: ModelProvider | None, config: ModelConfig | None,
    profile: CompletenessProfile, aliases: Mapping[str, tuple[str, ...]], policy: SourcePolicy | None,
) -> VerificationRun:
    if (provider is None) != (config is None):
        raise ValueError("provide both model settings and provider")
    execution = ModelExecution(provider, config) if provider and config else None

    async def extract(document: IngestedDocument) -> DocumentFacts:
        return await extract_hybrid(document, execution, aliases=aliases)

    pipeline = "v4_full_hybrid" if policy else "v3_hybrid_extraction"
    return await _run(case, extract, execution, profile, pipeline, source_policy=policy)


async def verify_rules(
    case: IngestedCase, *, profile: CompletenessProfile = SNF_PROFILE,
    aliases: Mapping[str, tuple[str, ...]] = FIELD_ALIASES,
) -> VerificationRun:
    """Run deterministic extraction and comparison with zero model requests."""
    async def extract(document: IngestedDocument) -> DocumentFacts:
        return await extract_hybrid(document, None, aliases=aliases, use_model=False)

    return await _run(case, extract, None, profile, "rules_only")
