"""Runtime wiring for synthetic fixture entry points."""

import json
import os
from pathlib import Path

import httpx
from pydantic import AnyHttpUrl, TypeAdapter, ValidationError

from .ingestion.documents import IngestionError
from .ingestion.fixtures import load_fixture_case
from .pipelines.runner import PipelineMode, run_pipeline
from .providers.chat import ChatProvider
from .providers.contracts import ModelConfig
from .schemas.documents import IngestedCase
from .schemas.run import VerificationRun
from .verification.reconciliation import DEFAULT_SOURCE_POLICY, SourcePolicy


class SettingsError(Exception):
    """Safe message for configuration failures."""


class FixtureSelectionError(Exception):
    """The requested fixture or packet selection could not be loaded."""


def fixture_root() -> Path:
    default = Path(__file__).resolve().parents[2] / "fixtures" / "inputs"
    return Path(os.environ.get("REFERRAL_FIXTURE_ROOT", default))


def select_fixture(case_id: str, packet_id: str) -> IngestedCase:
    try:
        return load_fixture_case(fixture_root(), case_id, packet_id)
    except IngestionError:
        raise
    except (ValueError, OSError):
        raise FixtureSelectionError("Synthetic case or packet selection could not be loaded.") from None


def model_config_from_env() -> ModelConfig:
    values = {
        field: os.environ[f"REFERRAL_LLM_{field.upper()}"]
        for field in ModelConfig.model_fields if f"REFERRAL_LLM_{field.upper()}" in os.environ
    }
    try:
        if "pricing" in values:
            values["pricing"] = json.loads(values["pricing"])
        config = ModelConfig.model_validate(values)
    except (ValueError, TypeError):
        raise SettingsError(
            "Set REFERRAL_LLM_MODEL and REFERRAL_LLM_CONTEXT_TOKENS and check other model settings."
        ) from None
    if config.tokenizer != "utf8_bytes":
        try:
            import tiktoken
            tiktoken.get_encoding(config.tokenizer)
        except (ImportError, ValueError, OSError):
            raise SettingsError("The configured tokenizer could not be loaded.") from None
    return config


def _provider_url() -> str:
    supplied = os.environ.get("REFERRAL_LLM_BASE_URL", "https://api.openai.com/v1")
    try:
        url = TypeAdapter(AnyHttpUrl).validate_python(supplied)
    except ValidationError:
        raise SettingsError("Invalid REFERRAL_LLM_BASE_URL.") from None
    if url.username or url.password or url.query or url.fragment:
        raise SettingsError("REFERRAL_LLM_BASE_URL must be a plain base URL.")
    if url.scheme != "https" and url.host not in ("localhost", "127.0.0.1", "[::1]"):
        raise SettingsError("Use HTTPS or a loopback provider address.")
    return str(url).rstrip("/") + "/"


def _source_policy(pipeline: PipelineMode) -> SourcePolicy:
    configured = os.environ.get("REFERRAL_SOURCE_POLICY") if pipeline is PipelineMode.V4 else None
    if not configured:
        return DEFAULT_SOURCE_POLICY
    try:
        return SourcePolicy.model_validate_json(configured)
    except ValidationError:
        raise SettingsError("Invalid REFERRAL_SOURCE_POLICY JSON.") from None


async def verify_with_environment(
    case: IngestedCase, *, pipeline: PipelineMode = PipelineMode.V1
) -> VerificationRun:
    if pipeline is PipelineMode.RULES:
        return await run_pipeline(case, pipeline)
    api_key = (os.environ.get("REFERRAL_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    policy = _source_policy(pipeline)
    if not api_key and pipeline in (PipelineMode.V3, PipelineMode.V4):
        return await run_pipeline(case, pipeline, source_policy=policy)
    config = model_config_from_env()
    if not api_key:
        raise SettingsError("Set REFERRAL_LLM_API_KEY or OPENAI_API_KEY for the live provider.")
    async with httpx.AsyncClient(
        base_url=_provider_url(),
        headers={"Authorization": f"Bearer {api_key}"},
        follow_redirects=False,
    ) as client:
        return await run_pipeline(case, pipeline, provider=ChatProvider(client), config=config, source_policy=policy)
