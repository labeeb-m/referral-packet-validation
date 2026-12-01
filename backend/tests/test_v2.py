import asyncio
import json
from decimal import Decimal

import pytest

from referral_verifier.extraction.facts import canonical_catalog
from referral_verifier.ingestion import DocumentInput, ingest_case, verify_evidence
from referral_verifier.normalization import (
    UnrecognizedValue, identifier_key, medication_key, normalize_frequency, parse_date, quantity_key,
)
from referral_verifier.pipelines.hybrid import verify_v2
from referral_verifier.providers.contracts import Completion, ModelConfig
from referral_verifier.providers.mock import MockProvider
from referral_verifier.schemas.verification import FindingStatus, RunStatus


SETTINGS = ModelConfig(model="scripted-test", context_tokens=100_000, max_retries=0)


def row(field, raw, quote, *, entity=None, unit=None, state="DOCUMENTED"):
    return {
        "field": field, "entity": entity, "state": state,
        "value_json": json.dumps(raw), "unit": unit, "supersedes": None,
        "evidence": [{
            "document": "D", "page": 1, "quote": quote, "start": None, "json_pointer": None,
            "raw_value": None, "normalized_value": None, "qualifiers": [],
        }],
    }


def completion(facts):
    async def reply(request, _):
        data = json.loads(request.user)
        return Completion(json.dumps({
            "complete": True, "assessed_categories": data["categories"], "facts": facts,
        }))
    return reply


def run(sources, packet, steps):
    case = ingest_case(
        "test-v2", [DocumentInput(f"s{i}.txt", data.encode()) for i, data in enumerate(sources)],
        DocumentInput("packet.txt", packet.encode()),
    )
    provider = MockProvider(steps)
    run = asyncio.run(verify_v2(case, provider, SETTINGS))
    return case, provider, run


def med(entity, name, form, amount, unit, frequency, status):
    return [
        row("medications.name", name, name, entity=entity),
        row("medications.formulation", form, form, entity=entity),
        row("medications.prescribed_dose", amount, f"{amount} {unit}", entity=entity, unit=unit),
        row("medications.frequency", frequency, frequency, entity=entity),
        row("medications.status", status, status, entity=entity),
    ]


def by_path(result):
    return {item.field_path: item for item in result.findings}


def test_normalization_exact_and_unambiguous():
    assert quantity_key("0.5", "g") == ("mass", Decimal("500"))
    assert quantity_key(".50000000000000000000000000001", "g")[1] != Decimal("500")
    assert quantity_key("500", "mL") != quantity_key("500", "mg")
    assert normalize_frequency("B.I.D.") == normalize_frequency("twice daily")
    assert medication_key("APAP") == medication_key("Paracetamol")
    assert identifier_key(" SYN - P 10 ") == "synp10"
    assert parse_date("2026-07-15") == parse_date("15 July 2026") == parse_date("07/15/2026")
    for value in ("06/07/2026", "2026-02-30"):
        with pytest.raises(UnrecognizedValue):
            parse_date(value)
    with pytest.raises(UnrecognizedValue):
        quantity_key(500, "mystery")
    with pytest.raises(UnrecognizedValue):
        medication_key("ZZZ")
    assert "medications.prescribed_dose" in canonical_catalog()


def test_independent_extraction_reordered_medications_and_decimal_comparison():
    source = "SYNTHETIC Hydralazine tablet 20 mg twice daily active. Hydroxyzine tablet 5 mg nightly held."
    packet = "SYNTHETIC Hydroxyzine tablet 5 mg nightly active. Hydralazine tablet 0.02 g BID active."
    left = med("a", "Hydralazine", "tablet", "20", "mg", "twice daily", "active")
    left += med("b", "Hydroxyzine", "tablet", "5", "mg", "nightly", "held")
    right = med("z", "Hydroxyzine", "tablet", "5", "mg", "nightly", "active")
    right += med("y", "Hydralazine", "tablet", "0.02", "g", "BID", "active")
    # The excerpt must be long enough to disambiguate a repeated occurrence.
    for item in left + right:
        quote = item["evidence"][0]["quote"]
        document = source if item in left else packet
        if document.count(quote) > 1:
            label = next(entry["evidence"][0]["quote"] for entry in (left if item in left else right)
                         if entry["field"] == "medications.name" and entry["entity"] == item["entity"])
            item["evidence"][0]["start"] = document.index(quote, document.index(label))
    case, provider, result = run([source], packet, [completion(left), completion(right)])
    assert result.status == RunStatus.COMPLETE
    assert source not in provider.requests[1].user and packet not in provider.requests[0].user
    findings = by_path(result)
    assert findings["medications[hydralazine].prescribed_dose"].status == FindingStatus.MATCHED
    assert findings["medications[hydralazine].frequency"].status == FindingStatus.MATCHED
    assert findings["medications[hydroxyzine].status"].status == FindingStatus.CONTRADICTED
    assert result.metrics.llm_requests == 2 and result.metrics.llm_extractions == 20
    for finding in result.findings:
        for quote in finding.source_evidence:
            verify_evidence(case.source_records[0], quote)


def test_wrong_numeric_attribution_and_incomplete_coverage_are_uncertain():
    source = "SYNTHETIC Medication Alpha tablet strength 500 mg, prescribed dose 250 mg."
    packet = "SYNTHETIC Medication Alpha tablet, 500 mg."
    left = med("m", "Medication Alpha", "tablet", "500", "mg", "daily", "active")[:2]
    left.append(row(
        "medications.prescribed_dose", "500", "prescribed dose 250 mg", entity="m", unit="mg",
    ))
    right = med("m", "Medication Alpha", "tablet", "500", "mg", "daily", "active")[:3]
    _, _, result = run([source], packet, [completion(left), completion(right)])
    assert result.status == RunStatus.PARTIAL
    finding = by_path(result)["medications[medication_alpha].prescribed_dose"]
    assert finding.status == FindingStatus.UNCERTAIN
    assert finding.source_evidence[0].quote == "prescribed dose 250 mg"


def test_collection_equivalence_family_attribution_and_required_missing_fields():
    source = "SYNTHETIC mother had asthma. Devices: cane and walker."
    packet = "SYNTHETIC patient has asthma. Devices: walker and cane."
    left = [
        row("diagnoses.name", "asthma", "mother had asthma", entity="d"),
        row("diagnoses.subject", "family_member", "mother had asthma", entity="d"),
        row("functional_status.assistive_devices", ["cane", "walker"], "cane and walker"),
    ]
    right = [
        row("diagnoses.name", "asthma", "patient has asthma", entity="d"),
        row("diagnoses.subject", "patient", "patient has asthma", entity="d"),
        row("functional_status.assistive_devices", ["walker", "cane"], "walker and cane"),
    ]
    _, _, result = run([source], packet, [completion(left), completion(right)])
    findings = by_path(result)
    assert findings["functional_status.assistive_devices"].status == FindingStatus.MATCHED
    assert findings["diagnoses[asthma].subject"].status == FindingStatus.CONTRADICTED
    assert findings["patient_identity.full_name"].status == FindingStatus.MISSING
    assert findings["patient_identity.blood_group"].status == FindingStatus.NOT_APPLICABLE


def test_broad_quote_cannot_substitute_strength_for_dose():
    source = "SYNTHETIC Drug tablet, strength 500 mg; prescribed dose 250 mg."
    packet = "SYNTHETIC Drug tablet, prescribed dose 500 mg."
    left = med("m", "Drug", "tablet", "500", "mg", "daily", "active")[:2]
    left.append(row("medications.prescribed_dose", "500", source, entity="m", unit="mg"))
    right = med("m", "Drug", "tablet", "500", "mg", "daily", "active")[:3]
    _, _, result = run([source], packet, [completion(left), completion(right)])
    assert result.status is RunStatus.PARTIAL
    assert by_path(result)["medications[drug].prescribed_dose"].status is FindingStatus.UNCERTAIN


def test_dose_requirement_is_checked_for_packet_only_medication():
    source = "SYNTHETIC reviewed medication list."
    packet = "SYNTHETIC Drug tablet."
    right = med("m", "Drug", "tablet", "500", "mg", "daily", "active")[:2]
    _, _, result = run([source], packet, [completion([]), completion(right)])
    findings = by_path(result)
    assert findings["medications[drug]"].status is FindingStatus.UNSUPPORTED
    measured = findings["medications[drug].prescribed_dose"]
    assert measured.status is FindingStatus.MISSING
    assert measured.packet_scope_document_ids and not measured.packet_evidence


def test_labeled_strength_alone_cannot_ground_a_prescribed_dose():
    source = "SYNTHETIC Drug tablet strength 500 mg."
    packet = "SYNTHETIC Drug tablet prescribed dose 500 mg."
    left = med("m", "Drug", "tablet", "500", "mg", "daily", "active")[:2]
    left.append(row("medications.prescribed_dose", "500", "strength 500 mg", entity="m", unit="mg"))
    right = med("m", "Drug", "tablet", "500", "mg", "daily", "active")[:3]
    _, _, result = run([source], packet, [completion(left), completion(right)])
    assert by_path(result)["medications[drug].prescribed_dose"].status is FindingStatus.UNCERTAIN
