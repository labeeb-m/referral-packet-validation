"""Replay recorded synthetic results only when the complete original input matches."""

from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from pydantic import Field, ValidationError

from .pipelines.runner import PipelineMode
from .providers.contracts import compact_json
from .schemas.documents import FrozenModel, IngestedCase
from .schemas.run import ReplayInfo, VerificationRun
from .schemas.verification import RunStatus


DEFAULT_REPLAY_FILE = Path(__file__).resolve().parents[2] / "fixtures" / "replays" / "live.json"
MAX_REPLAY_BYTES = 10_000_000
_LIVE_PROVIDERS = {"google_gemini", "openai_compatible_chat"}
_PIPELINES = {
    "v1_llm_only": PipelineMode.V1,
    "v2_llm_extraction": PipelineMode.V2,
    "v3_hybrid_extraction": PipelineMode.V3,
    "v4_full_hybrid": PipelineMode.V4,
}


def input_identity(case: IngestedCase) -> dict:
    documents = []
    for document in (*case.source_records, case.referral_packet):
        text = compact_json([page.model_dump(mode="json") for page in document.pages])
        documents.append({
            "document_id": document.document_id, "role": document.role.value,
            "format": document.format.value, "original_filename": document.original_filename,
            "content_sha256": document.content_hash, "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
            "metadata": document.metadata.model_dump(mode="json"), "review_draft": document.review_draft,
        })
    identity = {"case_id": case.case_id, "documents": documents}
    digest = sha256(compact_json(identity).encode("utf-8")).hexdigest()
    return {**identity, "sha256": digest}


class ReplayEntry(FrozenModel):
    mode: PipelineMode
    recorded_at: datetime
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result: VerificationRun


class ReplayCatalog(FrozenModel):
    schema_version: int = Field(default=1, ge=1, le=1)
    entries: tuple[ReplayEntry, ...]


def replayable(run: VerificationRun, mode: PipelineMode) -> bool:
    return (
        run.provider in _LIVE_PROVIDERS and not run.mocked and run.replay is None
        and run.status is not RunStatus.FAILED and bool(run.findings)
        and run.config is not None and _PIPELINES.get(run.pipeline) is mode
        and any(attempt.outcome == "ok" and attempt.usage is not None for attempt in run.attempts)
    )


def read_catalog(path: Path) -> ReplayCatalog:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_REPLAY_BYTES + 1)
        if len(data) <= MAX_REPLAY_BYTES:
            return ReplayCatalog.model_validate_json(data)
    except (OSError, ValidationError):
        pass
    return ReplayCatalog(entries=())


def find_replay(case: IngestedCase, pipeline: PipelineMode, path: Path) -> VerificationRun | None:
    if pipeline is PipelineMode.RULES or case.referral_packet.review_draft:
        return None
    identity = input_identity(case)["sha256"]
    matches = [
        entry for entry in read_catalog(path).entries
        if entry.mode is pipeline and entry.input_sha256 == identity
        and entry.result.case_id == case.case_id and replayable(entry.result, pipeline)
    ]
    if not matches:
        return None
    entry = max(matches, key=lambda item: item.recorded_at)
    return entry.result.model_copy(update={
        "run_id": uuid4().hex,
        "replay": ReplayInfo(original_run_id=entry.result.run_id, recorded_at=entry.recorded_at, input_sha256=identity),
    })
