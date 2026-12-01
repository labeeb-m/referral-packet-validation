"""Wire contracts for workspaces, immutable drafts, and review events."""

from datetime import datetime
from typing import Annotated

from pydantic import Field, JsonValue, StringConstraints

from ..pipelines.runner import PipelineMode
from ..schemas.documents import FrozenModel, IngestedDocument, NonBlank
from ..schemas.run import VerificationRun
from ..schemas.verification import ReviewStatus, RunStatus


Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")]


class PacketOption(FrozenModel):
    packet_id: Identifier
    filename: str


class CaseOption(FrozenModel):
    case_id: Identifier
    title: str
    source_filenames: tuple[str, ...]
    packets: tuple[PacketOption, ...]


class WorkspaceRequest(FrozenModel):
    case_id: Identifier
    packet_id: Identifier


class PacketPatch(FrozenModel):
    field_path: NonBlank
    page_number: int
    start: int
    end: int
    old_text: str
    new_text: str


class PacketVersion(FrozenModel):
    version_id: str
    version_number: int
    parent_version_id: str | None = None
    document_id: str
    created_at: datetime
    patch: PacketPatch | None = None


class RunRequest(FrozenModel):
    version_id: Identifier
    pipeline: PipelineMode = PipelineMode.V4


class RunRecord(FrozenModel):
    workspace_id: str
    version_id: str
    mode: PipelineMode
    created_at: datetime
    result: VerificationRun


class RunSummary(FrozenModel):
    run_id: str
    version_id: str
    mode: PipelineMode
    created_at: datetime
    status: RunStatus


class WorkspaceView(FrozenModel):
    workspace_id: str
    case_id: str
    packet_id: str
    title: str
    latest_version_id: str
    version: PacketVersion
    versions: tuple[PacketVersion, ...]
    runs: tuple[RunSummary, ...]
    sources: tuple[IngestedDocument, ...]
    packet: IngestedDocument


class ReviewRequest(FrozenModel):
    request_id: Identifier
    run_id: Identifier
    finding_id: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    expected_version_id: Identifier
    decision: ReviewStatus
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    replacement: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)] | None = None
    note: str = Field(default="", max_length=2000)


class ReviewEvent(FrozenModel):
    event_id: str
    workspace_id: str
    run_id: str
    finding_id: str
    field_path: str
    decision: ReviewStatus
    reviewer: str
    note: str
    previous_value: JsonValue
    proposed_value: str | None
    applied_value: str | None
    run_version_id: str
    version_id: str
    created_at: datetime
