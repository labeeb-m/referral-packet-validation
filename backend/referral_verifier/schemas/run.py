"""Evaluation-compatible result envelope for a single verification run."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import Field

from ..providers.contracts import ModelConfig, TokenUsage
from .documents import DocumentRole, FrozenModel
from .verification import FindingStatus, RunStatus, VerificationFinding


class ComparisonInput(StrEnum):
    ORIGINALS_AND_OBSERVATIONS = "originals_and_observations"
    OBSERVATIONS = "observations"
    ORIGINALS = "originals"


class DocumentCoverage(FrozenModel):
    document_id: str
    role: DocumentRole
    total_pages: int
    unavailable_pages: tuple[int, ...]
    extracted_pages: tuple[int, ...]
    compared_pages: tuple[int, ...]
    available_characters: int
    extracted_characters: int
    compared_characters: int
    original_characters_compared: int
    assessed_categories: tuple[str, ...] = ()
    unassessed_categories: tuple[str, ...] = ()
    extraction_methods: tuple[str, ...] = ()
    assessed_categories_by_method: dict[str, tuple[str, ...]] = Field(default_factory=dict)


class ModelAttempt(FrozenModel):
    purpose: str
    outcome: str
    request_elapsed_ms: float
    estimated_input_tokens: int
    usage: TokenUsage | None = None
    reported_model: str | None = None
    http_status: int | None = Field(default=None, ge=100, le=599)
    provider_error_code: str | None = None
    action: str | None = None


class RunMetrics(FrozenModel):
    ingestion_ms: float | None = None
    extraction_ms: float
    verification_ms: float
    llm_requests: int
    deterministic_extractions: int
    llm_extractions: int
    deterministic_verifications: int
    semantic_verifications: int
    unresolved_findings: int


class ReplayInfo(FrozenModel):
    original_run_id: str
    recorded_at: datetime
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class VerificationRun(FrozenModel):
    schema_version: int = 1
    run_id: str
    case_id: str
    pipeline: str = "v1_llm_only"
    provider: str
    mocked: bool
    status: RunStatus
    config: ModelConfig | None
    profile_id: str
    profile_revision: int
    profile_sha256: str
    prompt_version: str
    prompt_sha256: str
    comparison_input: ComparisonInput | None
    coverage: tuple[DocumentCoverage, ...]
    findings: tuple[VerificationFinding, ...]
    counts_by_status: dict[FindingStatus, int]
    attempts: tuple[ModelAttempt, ...]
    reported_usage: TokenUsage
    token_usage_complete: bool
    estimated_cost_usd: Decimal | None
    elapsed_ms: float = Field(ge=0)
    warnings: tuple[str, ...]
    limitations: tuple[str, ...]
    metrics: RunMetrics | None = None
    precedence_policy_sha256: str | None = None
    replay: ReplayInfo | None = None
