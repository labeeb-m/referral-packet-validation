"""Local FastAPI interface for synthetic fixture verification."""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, HTTPException
from starlette.concurrency import run_in_threadpool

from .ingestion.documents import IngestionError
from .runtime import FixtureSelectionError, SettingsError, select_fixture, verify_with_environment
from .schemas.documents import IngestedCase
from .schemas.run import VerificationRun

Verifier = Callable[[IngestedCase], Awaitable[VerificationRun]]


def create_app(verify: Verifier = verify_with_environment) -> FastAPI:
    app = FastAPI(title="Referral Packet Verification Engine")

    @app.post("/api/v1/synthetic-cases/{case_id}/packets/{packet_id}/verify", response_model=VerificationRun)
    async def verify_fixture(case_id: str, packet_id: str) -> VerificationRun:
        try:
            case = await run_in_threadpool(select_fixture, case_id, packet_id)
            return await verify(case)
        except FixtureSelectionError as error:
            raise HTTPException(status_code=404, detail=str(error)) from None
        except IngestionError as error:
            raise HTTPException(status_code=422, detail={"code": error.code}) from None
        except SettingsError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None

    return app


app = create_app()
