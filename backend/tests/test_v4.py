import asyncio
import json
from itertools import repeat

import pytest
from fastapi.testclient import TestClient

from referral_verifier.api import create_app
from referral_verifier.ingestion import DocumentInput, ingest_case, verify_evidence
from referral_verifier.ingestion.fixtures import load_fixture_case
from referral_verifier.pipelines.hybrid import verify_v4
from referral_verifier.pipelines.runner import PipelineMode, run_pipeline
from referral_verifier.providers.contracts import Completion, FailureCode, ProviderError
from referral_verifier.providers.mock import MockProvider
from referral_verifier.schemas.verification import FindingStatus as Status
from referral_verifier.schemas.verification import RunStatus, VerificationMethod
from referral_verifier.verification.reconciliation import SourcePolicy

from test_v2 import SETTINGS, by_path, completion
from test_v3 import INPUTS


async def offline_reply(request, config):
    if request.purpose.startswith("extract_"):
        return await completion([])(request, config)
    return Completion(json.dumps({
        "status": "UNCERTAIN", "explanation": "Scripted response for coverage testing.",
        "source_ids": [], "packet_ids": [],
    }))


def run(case, step=offline_reply, **settings):
    provider = MockProvider(repeat(step))
    return asyncio.run(verify_v4(case, provider, SETTINGS, **settings)), provider


def test_stale_order_conflicts_with_authoritative_source_and_proposes_a_draft_edit():
    case = load_fixture_case(INPUTS, "syn-001", "04")
    result, _ = run(case)
    finding = by_path(result)["medications[hydralazine].frequency"]
    assert finding.status is Status.CONTRADICTED
    assert finding.reason_code == "superseded_source_value"
    assert finding.correction.original_packet_value == "three times daily"
    assert finding.correction.suggested_replacement == "twice daily"
    assert finding.correction.requires_human_review
    assert len(finding.superseded_source_evidence) == 1
    documents = {doc.document_id: doc for doc in (*case.source_records, case.referral_packet)}
    for reference in (*finding.source_evidence, *finding.superseded_source_evidence, *finding.packet_evidence):
        verify_evidence(documents[reference.document_id], reference)
    with pytest.raises(ValueError, match="require human review"):
        type(finding).model_validate(finding.model_dump() | {
            "correction": finding.correction.model_dump() | {"requires_human_review": False}
        })


def inputs(filename, payload, document_type, day, *, finalized=True):
    return DocumentInput(filename, json.dumps({
        "synthetic": True,
        "metadata": {
            "document_type": document_type, "encounter_id": "SYN-E49",
            "patient_id": "SYN-P49", "effective_at": f"2026-09-{day:02d}", "finalized": finalized,
        },
    } | payload).encode())


def test_newer_progress_note_does_not_automatically_win_over_an_order():
    early = inputs("old.json", {"orders": [{
        "name": "Synthetic Medicine", "formulation": "tablet",
        "prescribed_dose": {"amount": 10, "unit": "mg"},
    }]}, "medication_orders", 1)
    newer = inputs("new.json", {"orders": [{
        "name": "Synthetic Medicine", "formulation": "tablet",
        "prescribed_dose": {"amount": 20, "unit": "mg"},
    }]}, "progress_note", 3)
    packet = inputs("packet.json", {"orders": [{
        "name": "Synthetic Medicine", "formulation": "tablet",
        "prescribed_dose": {"amount": 20, "unit": "mg"},
    }]}, "referral_packet", 4)
    case = ingest_case("precedence", [early, newer], packet)
    baseline = by_path(run(case)[0])["medications[synthetic_medicine].prescribed_dose"]
    assert baseline.status is Status.UNCERTAIN
    assert len(baseline.source_evidence) == 2 and baseline.correction is None
    policy = SourcePolicy(medication_authorities=("medication_orders", "progress_note"))
    qualified = by_path(run(case, source_policy=policy)[0])["medications[synthetic_medicine].prescribed_dose"]
    assert qualified.status is Status.MATCHED


def test_final_discontinuation_prevents_matching_obsolete_instructions():
    active_payload = {"orders": [{
        "name": "Synthetic Medicine", "formulation": "tablet", "status": "active",
        "prescribed_dose": {"amount": 20, "unit": "mg"},
    }]}
    stopped_payload = {"orders": [{
        "name": "Synthetic Medicine", "formulation": "tablet", "status": "discontinued",
    }]}
    active = inputs("active.json", active_payload, "medication_orders", 1)
    stopped = inputs("stopped.json", stopped_payload, "medication_orders", 3)
    packet = inputs("packet.json", active_payload, "referral_packet", 4)
    case = ingest_case("medication-stop", [active, stopped], packet)
    findings = by_path(run(case)[0])
    assert findings["medications[synthetic_medicine].status"].status is Status.CONTRADICTED
    dose = findings["medications[synthetic_medicine].prescribed_dose"]
    assert dose.status is Status.UNCERTAIN and dose.correction is None
    assert dose.reason_code == "source_status_supersedes_instructions"
    assert dose.source_evidence[0].raw_value == "discontinued"
    assert dose.superseded_source_evidence[0].raw_value == 20

    historical_packet = inputs("earlier-packet.json", active_payload, "referral_packet", 2)
    prior_case = ingest_case("before-change", [active, stopped], historical_packet)
    prior = by_path(run(prior_case)[0])
    assert prior["medications[synthetic_medicine].prescribed_dose"].status is Status.MATCHED


@pytest.mark.parametrize(("case_id", "packet_id", "path", "status"), [
    ("syn-001", "01", "allergies.no_known_allergies", Status.MATCHED),
    ("syn-001", "03", "medications[acetaminophen].prescribed_dose", Status.MATCHED),
    ("syn-002", "02", "allergies.entries[penicillin]", Status.MISSING),
    ("syn-002", "03", "functional_status.people_required_for_assistance", Status.MISSING),
    ("syn-003", "02", "diagnoses[epilepsy]", Status.UNSUPPORTED),
    ("syn-003", "03", "diagnoses[pneumonia].context", Status.CONTRADICTED),
    ("syn-003", "04", "diagnoses[atrial_fibrillation].subject", Status.CONTRADICTED),
    ("syn-003", "05", "functional_status.people_required_for_assistance", Status.UNCERTAIN),
])
def test_multiple_end_to_end_fixture_variants(case_id, packet_id, path, status):
    case = load_fixture_case(INPUTS, case_id, packet_id)
    result, _ = run(case)
    finding = by_path(result)[path]
    assert finding.status is status
    if status is Status.UNCERTAIN:
        assert not finding.correction and len(finding.source_evidence) == 2


def test_explicit_allergy_absence_conflicts_with_packet_assertion():
    source = inputs("allergy.json", {"no_known_allergies": True}, "allergy_record", 1)
    packet = inputs("packet.json", {"allergies": [{"allergen": "Synthetic Allergen"}]}, "referral_packet", 2)
    case = ingest_case("allergy-absence", [source], packet)
    found = by_path(run(case)[0])["allergies.entries[synthetic_allergen]"]
    assert found.status is Status.CONTRADICTED
    assert found.source_evidence[0].raw_value is True
    assert found.packet_evidence[0].raw_value == "Synthetic Allergen"
    assert found.correction is None


def mobility_case():
    source = inputs("therapy.json", {"functional_status": {
        "mobility": "Requires help from two people to walk using a walker.",
        "people_required_for_assistance": 2,
    }, "unrelated": "UNRELATED LONG SYNTHETIC SECTION " * 100}, "pt_assessment", 1)
    packet = inputs("packet.json", {"functional_status": {
        "mobility": "Can walk using a walker.",
    }}, "referral_packet", 2)
    return ingest_case("selective", [source], packet)


def test_selective_semantic_verification_uses_bounded_exact_evidence():
    async def answer(request, config):
        if request.purpose.startswith("extract_"):
            return await completion([])(request, config)
        payload = json.loads(request.user)
        assert payload["field"] == "functional_status.mobility"
        assert "UNRELATED LONG SYNTHETIC SECTION" not in request.user
        assert {entry["role"] for entry in payload["evidence"]} == {"source_record", "referral_packet"}
        assert len(payload["evidence"]) <= 12
        return Completion(json.dumps({
            "status": "MISSING", "explanation": "The packet omits the assistance qualifier.",
            "source_ids": ["S1"], "packet_ids": ["P1"],
        }))

    result, provider = run(mobility_case(), answer)
    found = by_path(result)["functional_status.mobility"]
    assert found.status is Status.MISSING and found.method is VerificationMethod.SEMANTIC
    assert "two people" in found.source_evidence[0].quote
    assert result.metrics.semantic_verifications == 1
    assert result.metrics.llm_requests == len(provider.requests)


@pytest.mark.parametrize("failure", ["timeout", "fake_id", "unsupported"])
def test_bad_or_failed_semantic_results_preserve_unresolved_and_other_findings(failure):
    async def answer(request, config):
        if request.purpose.startswith("extract_"):
            return await completion([])(request, config)
        if failure == "timeout":
            raise ProviderError(FailureCode.TIMEOUT)
        return Completion(json.dumps({
            "status": "UNSUPPORTED" if failure == "unsupported" else "MATCHED",
            "explanation": "Scripted invalid response.",
            "source_ids": ["fake" if failure == "fake_id" else "S1"], "packet_ids": ["P1"],
        }))

    result, _ = run(mobility_case(), answer)
    findings = by_path(result)
    assert result.status is RunStatus.PARTIAL
    assert findings["functional_status.mobility"].status is Status.UNCERTAIN
    assert findings["functional_status.people_required_for_assistance"].status is Status.MISSING


def test_common_cli_and_api_keep_the_mode_and_report_ingestion(monkeypatch, capsys):
    from referral_verifier import cli

    monkeypatch.delenv("REFERRAL_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert cli.main(["syn-001", "04", "--pipeline", "v4"]) == 2
    body = json.loads(capsys.readouterr().out)
    assert body["pipeline"] == "v4_full_hybrid"
    assert body["metrics"]["ingestion_ms"] >= 0
    resource = "/api/v1/synthetic-cases/syn-001/packets/03/verify"
    with TestClient(create_app()) as client:
        response = client.post(resource + "?pipeline=rules")
        assert response.status_code == 200
        assert response.json()["metrics"]["llm_requests"] == 0
        assert response.json()["metrics"]["ingestion_ms"] >= 0
        assert client.post(resource + "?pipeline=unknown").status_code == 422

    case = load_fixture_case(INPUTS, "syn-001", "03")
    for mode in (PipelineMode.V2, PipelineMode.V3, PipelineMode.V4):
        result = asyncio.run(run_pipeline(
            case, mode, provider=MockProvider(repeat(offline_reply)), config=SETTINGS
        ))
        assert result.pipeline.startswith(mode.value) and result.mocked
