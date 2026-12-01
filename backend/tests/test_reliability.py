import asyncio
import json
from itertools import repeat
from pathlib import Path

import httpx
import pytest

from referral_verifier.ingestion import DocumentInput, IngestionError, ingest_case
from referral_verifier.ingestion.documents import IngestionCode
from referral_verifier.ingestion.fixtures import load_fixture_case
from referral_verifier.pipelines.runner import PipelineMode, run_pipeline
from referral_verifier.providers.chat import ChatProvider
from referral_verifier.providers.contracts import Completion, FailureCode, ModelConfig, ProviderError
from referral_verifier.providers.mock import MockProvider
from referral_verifier.schemas.documents import DocumentMetadata, DocumentType
from referral_verifier.schemas.verification import RunStatus
from test_v2 import completion, row


CONFIG = ModelConfig(model="synthetic-only-mock", context_tokens=64_000, max_retries=1)
INPUTS = Path(__file__).resolve().parents[2] / "fixtures" / "inputs"


def test_provider_outage_preserves_deterministic_findings_and_records_failure():
    case = load_fixture_case(INPUTS, "syn-001", "02")

    async def experiment():
        def outage(_request):
            return httpx.Response(503, json={"error": {"code": "service_unavailable"}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(outage), base_url="https://provider.example/v1/") as client:
            return await run_pipeline(case, PipelineMode.V4, provider=ChatProvider(client), config=CONFIG)

    result = asyncio.run(experiment())
    assert result.status is RunStatus.PARTIAL
    assert any(item.outcome == "api_error" for item in result.attempts)
    assert any(finding.field_path == "medications[acetaminophen].prescribed_dose" and
               finding.status == "CONTRADICTED" for finding in result.findings)


def test_rate_limited_extraction_retries_and_recovers():
    name = "Synthetic Eider Glass"
    key = "patient_identity.full_name"
    case = ingest_case("recovery", [DocumentInput("source.txt", name.encode())],
                       DocumentInput("packet.txt", name.encode()))
    response = completion([row(key, name, name)])
    provider = MockProvider([ProviderError(FailureCode.RATE_LIMIT, retryable=True), response, response])
    result = asyncio.run(run_pipeline(case, PipelineMode.V2, provider=provider, config=CONFIG))
    assert [item.outcome for item in result.attempts] == ["rate_limit", "ok", "ok"]
    assert result.status is RunStatus.COMPLETE and result.mocked


def test_invalid_provider_output_cannot_report_complete():
    case = load_fixture_case(INPUTS, "syn-001", "02")
    provider = MockProvider(repeat(Completion("synthetic invalid JSON")))
    result = asyncio.run(run_pipeline(case, PipelineMode.V2, provider=provider, config=CONFIG))
    assert result.status is RunStatus.FAILED
    assert all(item.outcome == "invalid_json" for item in result.attempts)


@pytest.mark.parametrize("field", ["patient_id", "encounter_id"])
def test_cross_case_association_is_rejected_before_provider_use(field):
    with pytest.raises(IngestionError) as raised:
        ingest_case("synthetic-association", [
            DocumentInput("source.txt", b"SYNTHETIC source", DocumentMetadata(**{field: "SYN-1"}))
        ], DocumentInput("packet.txt", b"SYNTHETIC packet", DocumentMetadata(**{field: "SYN-2"})))
    assert raised.value.code is IngestionCode.INVALID_CASE


def test_missing_required_source_file_cannot_be_ingested(tmp_path):
    directory = tmp_path / "fake-case"
    directory.mkdir()
    (directory / "p.txt").write_bytes(b"SYNTHETIC referral")
    (directory / "manifest.json").write_text(json.dumps({
        "case_id": "fake-case", "synthetic": True, "title": "Synthetic missing file",
        "source_records": [{"filename": "missing.txt"}], "packets": {"01": {"filename": "p.txt"}},
    }), encoding="utf-8")
    with pytest.raises(IngestionError) as raised:
        load_fixture_case(tmp_path, "fake-case", "01")
    assert raised.value.code is IngestionCode.READ_FAILED


def test_oversized_record_is_partial_when_context_cannot_cover_it():
    source = DocumentInput("long.txt", b"SYNTHETIC " + b"distractor " * 6000,
                           DocumentMetadata(document_type=DocumentType.PROGRESS_NOTE))
    packet = DocumentInput("packet.txt", b"SYNTHETIC packet")
    case = ingest_case("synthetic-context", [source], packet)
    value = "SYNTHETIC packet"
    provider = MockProvider(repeat(completion([row("patient_identity.full_name", value, value)])))
    settings = ModelConfig(model="synthetic-small-context", context_tokens=24_000, max_output_tokens=1024)
    result = asyncio.run(run_pipeline(case, PipelineMode.V2, provider=provider, config=settings))
    assert result.status is RunStatus.PARTIAL
    assert result.coverage[0].extracted_characters == 0
    assert any("context_limit" in warning for warning in result.warnings)
