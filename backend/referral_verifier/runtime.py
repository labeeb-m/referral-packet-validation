"""Runtime wiring for synthetic fixture entry points."""

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from pydantic import AnyHttpUrl, TypeAdapter, ValidationError

from .ingestion.documents import IngestionError
from .ingestion.fixtures import load_fixture_case
from .pipelines.runner import PipelineMode, run_pipeline
from .providers.chat import ChatProvider
from .providers.contracts import ModelConfig
from .providers.gemini import GeminiProvider
from .replay import DEFAULT_REPLAY_FILE, find_replay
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


def public_demo_enabled() -> bool:
    return os.environ.get("REFERRAL_PUBLIC_DEMO", "").strip().lower() not in {"", "0", "false", "off", "no"}


def provider_name() -> str:
    name = os.environ.get("REFERRAL_LLM_PROVIDER", "openai").strip().lower()
    if name not in {"openai", "gemini"}:
        raise SettingsError("Set REFERRAL_LLM_PROVIDER to openai or gemini.")
    return name


def api_key_from_env(name: str) -> str:
    alias = "GEMINI_API_KEY" if name == "gemini" else "OPENAI_API_KEY"
    return (os.environ.get("REFERRAL_LLM_API_KEY") or os.environ.get(alias) or "").strip()


def _provider_url(name: str | None = None) -> str:
    name = name or provider_name()
    default = "https://generativelanguage.googleapis.com/v1beta" if name == "gemini" else "https://api.openai.com/v1"
    supplied = os.environ.get("REFERRAL_LLM_BASE_URL", default)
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


@asynccontextmanager
async def provider_session():
    if public_demo_enabled():
        raise SettingsError("Public demo mode disables external model requests.")
    name = provider_name()
    key = api_key_from_env(name)
    if not key:
        alias = "GEMINI_API_KEY" if name == "gemini" else "OPENAI_API_KEY"
        raise SettingsError(f"Set REFERRAL_LLM_API_KEY or {alias} for the live provider.")
    if name == "gemini":
        headers, provider_type = {"x-goog-api-key": key}, GeminiProvider
    else:
        headers, provider_type = {"Authorization": f"Bearer {key}"}, ChatProvider
    async with httpx.AsyncClient(base_url=_provider_url(name), headers=headers, follow_redirects=False) as client:
        yield provider_type(client)


async def verify_with_environment(
    case: IngestedCase, *, pipeline: PipelineMode = PipelineMode.V1
) -> VerificationRun:
    if pipeline is PipelineMode.RULES:
        return await run_pipeline(case, pipeline)
    policy = _source_policy(pipeline)
    if public_demo_enabled():
        replay_file = Path(os.environ.get("REFERRAL_DEMO_REPLAY_FILE", DEFAULT_REPLAY_FILE))
        replay = find_replay(case, pipeline, replay_file)
        if replay is not None:
            return replay
        if pipeline in (PipelineMode.V3, PipelineMode.V4):
            return await run_pipeline(case, pipeline, source_policy=policy)
        raise SettingsError(
            "This synthetic input has no matching precomputed run for this mode. "
            "Choose Rules only or V4 for a new verification."
        )
    name = provider_name()
    if not api_key_from_env(name) and pipeline in (PipelineMode.V3, PipelineMode.V4):
        return await run_pipeline(case, pipeline, source_policy=policy)
    config = model_config_from_env()
    async with provider_session() as provider:
        return await run_pipeline(case, pipeline, provider=provider, config=config, source_policy=policy)
