import asyncio
import json
from pathlib import Path

from referral_verifier.extraction.facts import Category
from referral_verifier.extraction.structured import extract_structured
from referral_verifier.extraction.text_rules import FIELD_ALIASES, extract_text
from referral_verifier.ingestion import DocumentInput, ingest_document, verify_evidence
from referral_verifier.ingestion.fixtures import load_fixture_case
from referral_verifier.pipelines.hybrid import verify_rules, verify_v3
from referral_verifier.providers.contracts import FailureCode, ProviderError
from referral_verifier.providers.mock import MockProvider
from referral_verifier.schemas.documents import DocumentRole
from referral_verifier.schemas.evidence import ExtractionMethod
from referral_verifier.schemas.verification import FindingStatus, RunStatus

from test_v2 import SETTINGS, by_path, completion, row


INPUTS = Path(__file__).resolve().parents[2] / "fixtures" / "inputs"


def test_rules_parse_named_patient_not_physician_and_retain_repeated_fields():
    document = ingest_document(DocumentInput("sample.txt", (
        "SYNTHETIC\nPhysician Name: Dr. Example\n"
        "Client Name: Fictional Person\nDOB: 2026-07-15\n"
        "Patient Number: SYN-1\nMedical Record Number: SYN-2\n"
        "Allergies:\nDrug A, rash\nAllergy: Drug B, rash, moderate"
    ).encode()), DocumentRole.SOURCE_RECORD)
    aliases = FIELD_ALIASES | {"patient_identity.full_name": ("client name",)}
    result = extract_text(document, aliases)
    names = [fact.observation.value for fact in result.facts if fact.field.endswith("full_name")]
    mrns = [fact.observation.value for fact in result.facts if fact.field.endswith("medical_record_number")]
    assert names == ["Fictional Person"]
    assert mrns == ["SYN-1", "SYN-2"]
    assert Category.ALLERGIES not in result.assessed
    assert any(fact.observation.value == "Drug B" for fact in result.facts)
    for fact in result.facts:
        verify_evidence(document, fact.observation.evidence[0])


def test_text_pdf_rules_preserve_page_numbers_and_assistance_amount():
    case = load_fixture_case(INPUTS, "syn-002", "03")
    pdf = next(document for document in case.source_records if document.original_filename.endswith(".pdf"))
    result = extract_text(pdf)
    assert len(pdf.pages) == 2
    person_count = next(fact for fact in result.facts if fact.attribute == "people_required_for_assistance")
    assert person_count.observation.value == 2
    ref = person_count.observation.evidence[0]
    assert ref.location.page_number == 1
    verify_evidence(pdf, ref)


def test_simplified_fhir_uses_paths_and_separate_dose_and_form_data():
    payload = {
        "resourceType": "Bundle",
        "entry": [
            {"resource": {
                "resourceType": "Patient", "birthDate": "1956-03-22",
                "name": [{"given": ["Fictional"], "family": "Person"}],
                "identifier": [
                    {"type": {"coding": [{"code": "MR"}]}, "value": "SYN-500"},
                    {"type": {"coding": [{"code": "SS"}]}, "value": "NOT-MRN"},
                ],
            }},
            {"resource": {
                "resourceType": "MedicationRequest", "status": "active",
                "medicationCodeableConcept": {"text": "Synthetic Medicine"},
                "dosageInstruction": [{
                    "doseAndRate": [{"doseQuantity": {"value": 500, "code": "mg"}}],
                    "timing": {"code": {"text": "BID"}},
                    "route": {"text": "oral"},
                }],
            }},
        ],
    }
    document = ingest_document(DocumentInput("bundle.json", json.dumps(payload).encode()), DocumentRole.SOURCE_RECORD)
    result = extract_structured(document)
    facts = {fact.field: fact for fact in result.facts}
    assert facts["patient_identity.medical_record_number"].observation.value == "SYN-500"
    dose = facts["medications.prescribed_dose"]
    assert dose.observation.value == 500
    assert dose.observation.evidence[0].location.pointer.endswith("/doseQuantity")
    assert dose.observation.evidence[0].method is ExtractionMethod.STRUCTURED
    assert "medications.strength" not in facts
    verify_evidence(document, dose.observation.evidence[0])


def test_v3_routes_only_unassessed_categories_and_keeps_disagreements():
    case = load_fixture_case(INPUTS, "syn-001", "02")
    requested = []

    async def model(request, config):
        payload = json.loads(request.user)
        requested.append(payload)
        facts = []
        if payload["role"] == "referral_packet" and "medications" in payload["categories"]:
            facts = [row("medications.name", "Acetaminophen", "Acetaminophen", entity="new")]
        return await completion(facts)(request, config)

    provider = MockProvider([model] * 8)
    result = asyncio.run(verify_v3(case, provider, SETTINGS))
    assert all(item["metadata"]["document_type"] != "medication_orders"
               or "supersedes" not in item["pages"][0]["text"] for item in requested)
    assert all(item["role"] in ("source_record", "referral_packet") for item in requested)
    assert "medications" not in requested[-1]["categories"]
    found = by_path(result)["medications[acetaminophen].prescribed_dose"]
    assert found.status is FindingStatus.CONTRADICTED
    assert found.source_evidence[0].raw_value == 500
    assert result.metrics.deterministic_extractions > 0
    assert result.metrics.llm_requests < len(case.source_records) + 1
    assert result.pipeline == "v3_hybrid_extraction"


def test_rule_and_model_disagreement_preserves_both_observations():
    from referral_verifier.extraction.hybrid import extract_hybrid
    from referral_verifier.providers.execution import ModelExecution

    document = ingest_document(DocumentInput("source.txt", (
        "SYNTHETIC\nCurrent medications:\n"
        "- Synthetic Medicine tablet, strength 25 mg; 10 mg by mouth twice daily.\n"
        "Narrative order details need attention; documented prescribed dose is 15 mg."
    ).encode()), DocumentRole.SOURCE_RECORD)
    model_facts = [
        row("medications.name", "Synthetic Medicine", "Synthetic Medicine", entity="m"),
        row("medications.formulation", "tablet", "tablet", entity="m"),
        row("medications.prescribed_dose", "15", "15 mg", entity="m", unit="mg"),
    ]
    execution = ModelExecution(MockProvider([completion(model_facts)]), SETTINGS)
    extracted = asyncio.run(extract_hybrid(document, execution))
    doses = [fact for fact in extracted.facts if fact.attribute == "prescribed_dose"]
    assert {fact.observation.value for fact in doses} == {10, 15}
    assert {fact.observation.evidence[0].method for fact in doses} == {
        ExtractionMethod.RULE, ExtractionMethod.MODEL,
    }


def test_unavailable_model_leaves_deterministic_findings_and_partial_run():
    case = load_fixture_case(INPUTS, "syn-001", "03")
    provider = MockProvider([ProviderError(FailureCode.TIMEOUT)] * 10)
    result = asyncio.run(verify_v3(case, provider, SETTINGS))
    assert result.status is RunStatus.PARTIAL
    assert by_path(result)["medications[acetaminophen].prescribed_dose"].status is FindingStatus.MATCHED
    assert any("timeout" in warning for warning in result.warnings)
    rules_only = asyncio.run(verify_rules(case))
    assert rules_only.metrics.llm_requests == 0 and rules_only.config is None
    assert by_path(rules_only)["medications[acetaminophen].prescribed_dose"].status is FindingStatus.MATCHED


def test_configurable_section_and_explicit_allergy_absence():
    document = ingest_document(DocumentInput("sample.txt", (
        "SYNTHETIC\nMedication Overview:\n"
        "- Synthetic Medicine tablet, strength 25 mg; 10 mg by mouth twice daily.\n"
        "Allergies: No known allergies."
    ).encode()), DocumentRole.SOURCE_RECORD)
    aliases = FIELD_ALIASES | {"medications": ("medication overview",)}
    result = extract_text(document, aliases)
    absence = next(fact for fact in result.facts if fact.field == "allergies.no_known_allergies")
    assert absence.observation.value is True
    assert not any(fact.field == "allergies.entries.allergen" for fact in result.facts)
    assert Category.ALLERGIES in result.assessed


def test_invalid_resource_shapes_leave_categories_unassessed():
    payload = {
        "resourceType": "Bundle",
        "entry": [{"resource": {
            "resourceType": "Patient", "birthDate": "1956-03-22",
            "identifier": [{"type": {"coding": 123}, "value": "SYN-1"}],
        }}],
    }
    document = ingest_document(
        DocumentInput("bundle.json", json.dumps(payload).encode()), DocumentRole.SOURCE_RECORD
    )
    result = extract_structured(document)
    assert Category.IDENTITY not in result.assessed
    assert any(fact.field == "patient_identity.date_of_birth" for fact in result.facts)
