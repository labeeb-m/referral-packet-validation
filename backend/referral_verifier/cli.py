"""Verify one synthetic fixture and print its JSON result."""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from time import perf_counter

from .ingestion.documents import IngestionError
from .pipelines.runner import PipelineMode, with_ingestion_timing
from .runtime import FixtureSelectionError, SettingsError, select_fixture, verify_with_environment
from .schemas.verification import RunStatus


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_id", help="Synthetic fixture ID, for example syn-001")
    parser.add_argument("packet_id", help="Packet selection, for example 02")
    parser.add_argument("--pipeline", type=PipelineMode, choices=list(PipelineMode), default=PipelineMode.V1)
    args = parser.parse_args(argv)
    try:
        started = perf_counter()
        case = select_fixture(args.case_id, args.packet_id)
        ingestion_ms = (perf_counter() - started) * 1000
        operation = (
            verify_with_environment(case) if args.pipeline is PipelineMode.V1
            else verify_with_environment(case, pipeline=args.pipeline)
        )
        result = with_ingestion_timing(asyncio.run(operation), ingestion_ms)
    except IngestionError as error:
        print(f"Ingestion failed ({error.code}).", file=sys.stderr)
        return 1
    except (FixtureSelectionError, SettingsError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(result.model_dump_json(indent=2))
    return {RunStatus.COMPLETE: 0, RunStatus.PARTIAL: 2, RunStatus.FAILED: 1}[result.status]


if __name__ == "__main__":
    raise SystemExit(main())
