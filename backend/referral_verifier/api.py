"""Local FastAPI interface for synthetic fixture verification."""

from collections.abc import Awaitable
from time import perf_counter
from typing import Protocol

from fastapi import FastAPI, HTTPException
from starlette.concurrency import run_in_threadpool

from .ingestion.documents import IngestionError
from .pipelines.runner import PipelineMode, with_ingestion_timing
from .runtime import FixtureSelectionError, SettingsError, select_fixture, verify_with_environment
from .schemas.documents import IngestedCase
from .schemas.run import VerificationRun
from .review.api import install_review_routes
from .review.store import ReviewStore

class Verifier(Protocol):
    def __call__(
        self, case: IngestedCase, *, pipeline: PipelineMode = PipelineMode.V1
    ) -> Awaitable[VerificationRun]: ...


def create_app(verify: Verifier = verify_with_environment, *, review_store: ReviewStore | None = None) -> FastAPI:
    app = FastAPI(title="Referral Packet Verification Engine")

    @app.post("/api/v1/synthetic-cases/{case_id}/packets/{packet_id}/verify", response_model=VerificationRun)
    async def verify_fixture(
        case_id: str, packet_id: str, pipeline: PipelineMode = PipelineMode.V1
    ) -> VerificationRun:
        try:
            started = perf_counter()
            case = await run_in_threadpool(select_fixture, case_id, packet_id)
            ingestion_ms = (perf_counter() - started) * 1000
            operation = verify(case) if pipeline is PipelineMode.V1 else verify(case, pipeline=pipeline)
            return with_ingestion_timing(await operation, ingestion_ms)
        except FixtureSelectionError as error:
            raise HTTPException(status_code=404, detail=str(error)) from None
        except IngestionError as error:
            raise HTTPException(status_code=422, detail={"code": error.code}) from None
        except SettingsError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None

    install_review_routes(app, verify, review_store)
    return app


app = create_app()
