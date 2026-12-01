"""Select an independently executable mode for an ingested synthetic case."""

from enum import StrEnum

from ..providers.contracts import ModelConfig, ModelProvider
from ..schemas.completeness import SNF_PROFILE, CompletenessProfile
from ..schemas.documents import IngestedCase
from ..schemas.run import VerificationRun
from ..verification.reconciliation import DEFAULT_SOURCE_POLICY, SourcePolicy
from .baseline import verify_synthetic_case
from .hybrid import verify_rules, verify_v2, verify_v3, verify_v4


class PipelineMode(StrEnum):
    V1 = "v1"
    V2 = "v2"
    V3 = "v3"
    V4 = "v4"
    RULES = "rules"


async def run_pipeline(
    case: IngestedCase, mode: PipelineMode = PipelineMode.V1, *,
    provider: ModelProvider | None = None, config: ModelConfig | None = None,
    profile: CompletenessProfile = SNF_PROFILE,
    source_policy: SourcePolicy = DEFAULT_SOURCE_POLICY,
) -> VerificationRun:
    """Run one mode on inputs established by the caller to be synthetic."""
    mode = PipelineMode(mode)
    if mode is PipelineMode.RULES:
        return await verify_rules(case, profile=profile)
    if mode is PipelineMode.V3:
        return await verify_v3(case, provider, config, profile=profile)
    if mode is PipelineMode.V4:
        return await verify_v4(case, provider, config, profile=profile, source_policy=source_policy)
    if provider is None or config is None:
        raise ValueError("this pipeline requires both model settings and a provider")
    if mode is PipelineMode.V2:
        return await verify_v2(case, provider, config, profile=profile)
    return await verify_synthetic_case(case, provider, config, profile=profile)


def with_ingestion_timing(run: VerificationRun, elapsed_ms: float) -> VerificationRun:
    if run.replay is not None:
        return run
    metrics = run.metrics
    if metrics is not None:
        metrics = metrics.model_copy(update={"ingestion_ms": elapsed_ms})
    return run.model_copy(update={"metrics": metrics, "elapsed_ms": run.elapsed_ms + elapsed_ms})
