"""Local HTTP endpoints for approved synthetic fixtures and review workspaces."""

import os
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from ..ingestion.documents import DEFAULT_LIMITS, IngestionCode, IngestionError
from ..ingestion.fixtures import read_fixture_manifest
from ..pipelines.runner import PipelineMode, with_ingestion_timing
from ..runtime import FixtureSelectionError, SettingsError, fixture_root, select_fixture
from ..schemas.documents import DocumentFormat, IngestedCase, IngestedDocument
from .drafts import DraftConflict
from .models import (
    CaseOption, Identifier, PacketOption, ReviewEvent, ReviewRequest, RunRecord, RunRequest,
    WorkspaceRequest, WorkspaceView,
)
from .store import MissingReviewResource, ReviewStore


def _options() -> tuple[CaseOption, ...]:
    root = fixture_root()
    options = []
    if not root.is_dir():
        return ()
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        try:
            _, manifest = read_fixture_manifest(root, entry.name)
            options.append(CaseOption(
                case_id=manifest.case_id, title=manifest.title,
                source_filenames=tuple(source.filename for source in manifest.source_records),
                packets=tuple(PacketOption(packet_id=key, filename=item.filename)
                              for key, item in sorted(manifest.packets.items())),
            ))
        except (OSError, ValueError):
            continue
    return tuple(options)


def _load(case_id: str, packet_id: str) -> tuple[IngestedCase, str]:
    case = select_fixture(case_id, packet_id)
    try:
        _, manifest = read_fixture_manifest(fixture_root(), case_id)
    except (ValueError, OSError):
        raise FixtureSelectionError("The selected case is unavailable.") from None
    return case, manifest.title


async def _check_upload(file: UploadFile, expected: IngestedDocument | None) -> None:
    suffix = Path(file.filename or "").suffix[1:].lower()
    if suffix not in {item.value for item in DocumentFormat}:
        raise IngestionError(IngestionCode.UNSUPPORTED_FORMAT, "Choose a PDF, TXT, or JSON file.")
    if file.size is not None and file.size > DEFAULT_LIMITS.max_file_bytes:
        raise IngestionError(IngestionCode.LIMIT_EXCEEDED, "Use a file of at most 5 MiB.")
    content = await file.read(DEFAULT_LIMITS.max_file_bytes + 1)
    if not content or len(content) > DEFAULT_LIMITS.max_file_bytes:
        raise IngestionError(IngestionCode.LIMIT_EXCEEDED, "Use a nonempty file of at most 5 MiB.")
    if expected is None or content != expected.original_bytes:
        raise HTTPException(status_code=422, detail="This file does not match an approved bundled file for the selected case and role.")


def install_review_routes(app: FastAPI, verify, store: ReviewStore | None) -> None:
    default_path = Path(__file__).resolve().parents[2] / ".data" / "review.sqlite3"
    storage = store or ReviewStore(Path(os.environ.get("REFERRAL_REVIEW_DB", default_path)))
    router = APIRouter(prefix="/api/v1/review", tags=["Synthetic review"])

    @app.exception_handler(MissingReviewResource)
    @app.exception_handler(FixtureSelectionError)
    async def missing(_request: Request, error: Exception):
        return JSONResponse(status_code=404, content={"detail": str(error)})

    @app.exception_handler(SettingsError)
    async def settings(_request: Request, error: SettingsError):
        return JSONResponse(status_code=503, content={"detail": str(error)})

    @app.exception_handler(DraftConflict)
    async def conflict(_request: Request, error: DraftConflict):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(IngestionError)
    async def ingest_error(_request: Request, error: IngestionError):
        return JSONResponse(status_code=422, content={
            "detail": {"code": error.code.value, "message": str(error)},
        })

    @router.get("/cases")
    def cases() -> tuple[CaseOption, ...]:
        return _options()

    @router.post("/workspaces")
    def open_workspace(selection: WorkspaceRequest) -> WorkspaceView:
        case, title = _load(selection.case_id, selection.packet_id)
        return storage.open(case, selection.packet_id, title)

    @router.post("/workspaces/upload")
    async def upload(
        case_id: Annotated[Identifier, Form()],
        packet_id: Annotated[Identifier, Form()],
        source_files: Annotated[list[UploadFile] | None, File()] = None,
        packet_file: Annotated[UploadFile | None, File()] = None,
    ) -> WorkspaceView:
        files = source_files or []
        if not files and packet_file is None:
            raise HTTPException(status_code=422, detail="Select at least one bundled synthetic file.")
        if len(files) + 1 > DEFAULT_LIMITS.max_documents:
            raise IngestionError(IngestionCode.LIMIT_EXCEEDED, "Select at most 15 source files and one packet.")
        case, title = await run_in_threadpool(_load, case_id, packet_id)
        sources = {document.original_filename: document for document in case.source_records}
        names = set()
        for file in files:
            if file.filename in names:
                raise HTTPException(status_code=422, detail="Select each source file only once.")
            names.add(file.filename)
            await _check_upload(file, sources.get(file.filename))
        if packet_file is not None:
            await _check_upload(packet_file, case.referral_packet)
        return await run_in_threadpool(storage.open, case, packet_id, title)

    @router.get("/workspaces/{workspace_id}")
    def workspace(workspace_id: Identifier, version_id: Identifier | None = None) -> WorkspaceView:
        return storage.view(workspace_id, version_id)

    @router.post("/workspaces/{workspace_id}/runs")
    async def run(workspace_id: Identifier, request: RunRequest) -> RunRecord:
        started = perf_counter()
        view = await run_in_threadpool(storage.view, workspace_id, request.version_id)
        case = IngestedCase(case_id=view.case_id, source_records=view.sources, referral_packet=view.packet)
        ingestion_ms = (perf_counter() - started) * 1000
        operation = verify(case) if request.pipeline is PipelineMode.V1 else verify(case, pipeline=request.pipeline)
        result = await operation
        record = RunRecord(
            workspace_id=workspace_id, version_id=request.version_id, mode=request.pipeline,
            created_at=datetime.now(timezone.utc), result=with_ingestion_timing(result, ingestion_ms),
        )
        await run_in_threadpool(storage.save_run, record)
        return record

    @router.get("/workspaces/{workspace_id}/runs/{run_id}")
    def get_run(workspace_id: Identifier, run_id: Identifier) -> RunRecord:
        return storage.run(workspace_id, run_id)

    @router.get("/workspaces/{workspace_id}/history")
    def history(workspace_id: Identifier) -> tuple[ReviewEvent, ...]:
        return storage.events(workspace_id)

    @router.post("/workspaces/{workspace_id}/reviews")
    def review(workspace_id: Identifier, decision: ReviewRequest) -> ReviewEvent:
        return storage.review(workspace_id, decision)

    app.include_router(router)
