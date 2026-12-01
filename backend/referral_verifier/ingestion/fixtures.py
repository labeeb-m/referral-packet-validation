"""Load synthetic test inputs. Expected findings are held outside the input tree."""

import re
from pathlib import Path

from pydantic import Field

from ..schemas.documents import DocumentMetadata, FrozenModel, IngestedCase, NonBlank
from .documents import (
    DEFAULT_LIMITS,
    DocumentInput,
    IngestionCode,
    IngestionError,
    IngestionLimits,
    ingest_case,
)


_CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


class FixtureDocument(FrozenModel):
    filename: NonBlank
    metadata: DocumentMetadata = Field(default_factory=DocumentMetadata)


class FixtureManifest(FrozenModel):
    case_id: NonBlank
    synthetic: bool = Field(strict=True)
    title: NonBlank
    source_records: tuple[FixtureDocument, ...] = Field(min_length=1)
    packets: dict[NonBlank, FixtureDocument] = Field(min_length=1)


def _within(directory: Path, name: str) -> Path:
    if "/" in name or "\\" in name or name in {".", ".."}:
        raise ValueError("fixture names must be single path components")
    path = (directory / name).resolve()
    if path.parent != directory:
        raise ValueError("fixture path must stay within its input directory")
    return path


def read_fixture_manifest(inputs_root: Path, case_id: str) -> tuple[Path, FixtureManifest]:
    """Read an approved synthetic input manifest."""
    if not _CASE_ID.fullmatch(case_id):
        raise ValueError("invalid fixture case ID")
    directory = _within(inputs_root.resolve(), case_id)
    manifest = FixtureManifest.model_validate_json(_within(directory, "manifest.json").read_bytes())
    if not manifest.synthetic or manifest.case_id != case_id:
        raise ValueError("fixture manifest must identify the requested synthetic case")
    return directory, manifest


def load_fixture_case(
    inputs_root: Path,
    case_id: str,
    packet_id: str,
    *,
    limits: IngestionLimits = DEFAULT_LIMITS,
) -> IngestedCase:
    """Load one packet variant and its sources from the synthetic input directory."""
    directory, manifest = read_fixture_manifest(inputs_root, case_id)
    try:
        packet = manifest.packets[packet_id]
    except KeyError:
        raise ValueError("unknown fixture packet ID") from None
    if len(manifest.source_records) + 1 > limits.max_documents:
        raise IngestionError(IngestionCode.LIMIT_EXCEEDED, "Case exceeds the document count limit.")

    def read(descriptor: FixtureDocument) -> DocumentInput:
        path = _within(directory, descriptor.filename)
        return DocumentInput.from_path(path, metadata=descriptor.metadata, limits=limits)

    return ingest_case(case_id, tuple(map(read, manifest.source_records)), read(packet), limits=limits)
