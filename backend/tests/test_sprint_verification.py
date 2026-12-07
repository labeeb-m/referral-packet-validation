import json
import warnings
from decimal import Decimal

import pytest

from referral_verifier.extraction.facts import Category, FactDraft, raw_json, validated_fact
from referral_verifier.extraction.text_rules import extract_text
from referral_verifier.ingestion import DocumentInput, ingest_case, ingest_document, verify_evidence
from referral_verifier.pipelines.trace import observe_diagnostics
from referral_verifier.schemas.documents import DocumentRole
from referral_verifier.schemas.evidence import ExtractionMethod, FieldEvidence, JsonLocation, ValueState
from referral_verifier.schemas.verification import FindingStatus as Status
from referral_verifier.verification.evidence import CitationRejected, EvidenceCitation, anchor_citation

from test_v2 import by_path
from test_v4 import inputs, run


def quote(text, *, pointer=None, start=None):
    return EvidenceCitation(
        document="D", page=1, quote=text, start=start, json_pointer=pointer,
        raw_value=None, normalized_value=None, qualifiers=(),
    )


def document(text, suffix="json"):
    return ingest_document(DocumentInput(f"synthetic.{suffix}", text.encode()), DocumentRole.SOURCE_RECORD)


def anchor(source, ref):
    return anchor_citation(source, ref, field_path="functional_status.mobility", method=ExtractionMethod.MODEL)


@pytest.mark.parametrize(("pointer", "excerpt", "original", "recovery"), [
    ("/a", "use a walker", '"use a walker"', "equivalent_json_token"),
    ("/b", '{"unit":"mg","amount":2.0}', '{"amount": 2, "unit": "mg"}', "equivalent_json_token"),
    ("/a", '"a": "use a walker"', '"a": "use a walker"', "verbatim_quote_context_at_pointer"),
    ("/b", '"unit": "mg"', '"unit": "mg"', "verbatim_quote_context_at_pointer"),
])
def test_json_citation_recovery_keeps_exact_original_location(pointer, excerpt, original, recovery):
    source = document('{"a": "use a walker", "b":{"amount": 2, "unit": "mg"}}')
    events = []
    with observe_diagnostics(lambda kind, data: events.append((kind, data))):
        reference = anchor(source, quote(excerpt, pointer=pointer))
    assert reference.quote == original
    assert events[0][0] == "citation_recovered" and events[0][1]["recovery"] == recovery
    verify_evidence(source, reference)


def test_model_citation_recovers_offset_and_requires_unique_quote_for_invalid_pointer():
    text = '{"a":"rollator", "b":"aaa"}'
    source = document(text)
    at = text.index("rollator")
    assert anchor(source, quote("rollator", start=0)).location.start == at
    assert anchor(source, quote("rollator", start=at, pointer="/missing")).location.start == at
    with pytest.raises(CitationRejected) as ambiguous:
        anchor(source, quote("aa", start=text.index("aaa"), pointer="/missing"))
    assert ambiguous.value.code == "invalid_json_pointer"
    with pytest.raises(CitationRejected) as no_offset:
        anchor(source, quote("rollator", pointer="/missing"))
    assert no_offset.value.code == "invalid_json_pointer"


@pytest.mark.parametrize(("excerpt", "pointer", "code"), [
    ('"tablet"', "/other", "pointer_quote_mismatch"),
    ('1', "/active", "pointer_quote_mismatch"),
    ('aa', "/repeated", "ambiguous_pointer_quote"),
    ('"form":"tablet","other":"capsule"', "/form", "pointer_quote_mismatch"),
])
def test_citation_recovery_rejects_conflicting_or_ambiguous_values(excerpt, pointer, code):
    source = document('{"form":"tablet","other":"capsule","active":true,"repeated":"aaa"}')
    with pytest.raises(CitationRejected) as rejected:
        anchor(source, quote(excerpt, pointer=pointer))
    assert rejected.value.code == code


@pytest.mark.parametrize("excerpt", ['walker', '"walker"'])
def test_exact_offset_elsewhere_does_not_override_valid_pointer_context(excerpt):
    text = '{"first":"walker","second":"walker"}'
    with pytest.raises(CitationRejected, match="different locations"):
        anchor(document(text), quote(excerpt, pointer="/first", start=text.rindex(excerpt)))


@pytest.mark.parametrize(("field", "entity", "value", "token", "unit", "comparison"), [
    ("medications.prescribed_dose", "a", Decimal("1.25"), '{"amount":1.25,"unit":"mg"}', "mg",
     ("mass", Decimal("1.25"))),
    ("medications.strength", "a", {"amount": Decimal("2.5"), "unit": "mg"},
     '{"amount":2.5,"unit":"mg"}', None, ("mass", Decimal("2.5"))),
    ("functional_status.assistive_devices", None, ["walker", "gait belt"], '["walker","gait belt"]', None,
     ("gait belt", "walker")),
    ("allergies.no_known_allergies", None, True, "true", None, True),
    ("functional_status.people_required_for_assistance", None, 2, "2", None, 2),
])
def test_structured_observations_round_trip_with_typed_evidence(field, entity, value, token, unit, comparison):
    source = document('{"value":' + token + '}')
    row = FactDraft(
        field=field, entity=entity, value_json=raw_json(value), unit=unit, state=ValueState.DOCUMENTED,
        evidence=(quote(token, pointer="/value"),), supersedes=None,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        fact, valid = validated_fact(row, source, alias="D", method=ExtractionMethod.MODEL)
        assert valid and fact.comparison == comparison
        original = fact.observation.evidence[0]
        assert original.raw_value == json.loads(raw_json(value))
        assert original == FieldEvidence.model_validate_json(original.model_dump_json())
        observed = fact.observation
        assert observed == type(observed).model_validate_json(observed.model_dump_json())
    assert isinstance(original.location, JsonLocation)
    verify_evidence(source, original)


def test_numeric_rejection_diagnostics_keep_wire_citation_serializable():
    source = document('{"value":{"amount":2,"unit":"mg"}}')
    row = FactDraft(
        field="medications.strength", entity="a", value_json='{"amount":3,"unit":"mg"}',
        unit=None, state=ValueState.DOCUMENTED,
        evidence=(quote('{"amount":2,"unit":"mg"}', pointer="/value"),), supersedes=None,
    )
    events = []
    with warnings.catch_warnings(), observe_diagnostics(lambda kind, data: events.append((kind, data))):
        warnings.simplefilter("error", UserWarning)
        fact, valid = validated_fact(row, source, alias="D", method=ExtractionMethod.MODEL)
    assert not valid and fact.observation.state is ValueState.EXTRACTION_FAILED
    assert events[0][1]["reason"] == "numeric_value_not_supported"


def test_named_medication_status_only_attaches_to_matching_adjacent_entity():
    source = document("SYNTHETIC\nMedication: Synthetic Remedy, tablet.\n"
                      "Medication status for Synthetic Remedy: discontinued.\n", "txt")
    facts = extract_text(source)
    assert Category.MEDICATIONS in facts.assessed
    name, form, status = facts.facts
    assert name.entity == form.entity == status.entity
    assert status.comparison == "discontinued"
    verify_evidence(source, status.observation.evidence[0])

    mismatch = document("SYNTHETIC\nMedication: Synthetic Remedy, tablet.\n"
                        "Medication status for Other Remedy: active.\n", "txt")
    unresolved = extract_text(mismatch)
    assert Category.MEDICATIONS not in unresolved.assessed
    assert not any(fact.attribute == "status" for fact in unresolved.facts)


def test_transfer_assistance_preserves_primary_mobility_and_explicit_qualifiers():
    source = document("SYNTHETIC\nMobility: Stand-pivot only.\n"
                      "Transfers: two-person assist using a gait belt.\n"
                      "Limitations: Short distances only.\n", "txt")
    facts = {fact.attribute: fact for fact in extract_text(source).facts}
    assert facts["mobility"].comparison == "stand-pivot only"
    assert facts["people_required_for_assistance"].comparison == 2
    assert facts["assistive_devices"].comparison == ("gait belt",)
    assert facts["qualifiers_and_limitations"].comparison == "short distances only"
    negative = document("SYNTHETIC\nTransfers: does not use a walker.\n", "txt")
    assert not any(fact.attribute == "assistive_devices" for fact in extract_text(negative).facts)


@pytest.mark.parametrize(("marker", "finalized", "expected"), [
    ("old.json", True, Status.CONTRADICTED),
    ("previous-old.json", True, Status.UNCERTAIN),
    ("does not supersede old.json", True, Status.UNCERTAIN),
    ("2026-09-01", True, Status.UNCERTAIN),
    (None, True, Status.UNCERTAIN),
    ("old.json", False, Status.UNCERTAIN),
])
def test_only_finalized_explicit_functional_supersession_resolves_conflict(marker, finalized, expected):
    early = inputs("old.json", {"functional_status": {"people_required_for_assistance": 1}},
                   "pt_assessment", 1)
    updated = {"people_required_for_assistance": 2}
    if marker:
        updated["supersedes"] = marker
    later = inputs("new.json", {"functional_status": updated}, "pt_assessment", 2, finalized=finalized)
    packet = inputs("packet.json", {"functional_status": {"people_required_for_assistance": 1}},
                    "referral_packet", 3)
    case = ingest_case("functional", [early, later], packet)
    result, _ = run(case)
    finding = by_path(result)["functional_status.people_required_for_assistance"]
    assert finding.status is expected
    if expected is Status.CONTRADICTED:
        assert finding.superseded_source_evidence[0].raw_value == 1
        assert any(ref.quote == '"old.json"' for ref in finding.source_evidence)
    else:
        assert len(finding.source_evidence) == 2 and finding.correction is None


def test_conflicting_allergies_remain_uncertain_and_keep_positive_and_negative_evidence():
    source = inputs("allergy.json", {
        "no_known_allergies": True, "allergies": [{"allergen": "Synthetic Allergen"}],
    }, "allergy_record", 1)
    packet = inputs("packet.json", {"allergies": [{"allergen": "Other Allergen"}]}, "referral_packet", 2)
    result, _ = run(ingest_case("allergy-conflict", [source], packet))
    findings = by_path(result)
    finding = findings["allergies.no_known_allergies"]
    assert finding.status is Status.UNCERTAIN and finding.correction is None
    assert {ref.raw_value for ref in finding.source_evidence} == {True, "Synthetic Allergen"}
    assert findings["allergies.entries[other_allergen]"].status is Status.UNCERTAIN


def test_duplicate_medication_entries_flag_one_verified_discrepancy_without_conflating_products():
    med = {"name": "Synthetic Remedy", "formulation": "tablet", "frequency": "twice daily",
           "strength": {"amount": 10, "unit": "mg"}}
    variant = med | {"strength": {"amount": 20, "unit": "mg"}}
    source = inputs("orders.json", {"orders": [med, variant]}, "medication_orders", 1)
    packet = inputs("packet.json", {"orders": [variant, med, med]}, "referral_packet", 2)
    case = ingest_case("repeat", [source], packet)
    result, _ = run(case)
    findings = [item for item in result.findings if item.reason_code == "duplicate_packet_medication_entry"]
    assert len(findings) == 1 and findings[0].status is Status.CONTRADICTED
    assert findings[0].correction is None
    assert {item.location.pointer for item in findings[0].packet_evidence} == {"/orders/1/name", "/orders/2/name"}

    differing = med | {"frequency": "once daily"}
    distinct = inputs("distinct.json", {"orders": [med, differing, variant]}, "referral_packet", 2)
    alternative, _ = run(ingest_case("different", [source], distinct))
    assert not any(item.reason_code == "duplicate_packet_medication_entry" for item in alternative.findings)
    assert any(item.status is Status.UNCERTAIN and item.field_path.endswith(".frequency")
               for item in alternative.findings)


@pytest.mark.parametrize("has_context", [True, False])
def test_semantic_routing_requires_anchored_counterpart_and_records_decision(has_context):
    source = inputs("therapy.json", {"care_requirements": {
        "medical_equipment": "Ceiling lift transfer sling required."}}, "pt_assessment", 1)
    text = "SYNTHETIC\nNotes: " + (
        "A ceiling lift sling is available for transfers." if has_context else "Equipment shelf inspected."
    )
    packet = DocumentInput("packet.txt", text.encode())
    case = ingest_case("retrieval", [source], packet)
    events = []
    with observe_diagnostics(lambda kind, data: events.append((kind, data))):
        result, provider = run(case)
    assert any(req.purpose == "semantic_verify" for req in provider.requests) == has_context
    observed = [data for kind, data in events if kind == "semantic_route"
                and data["field_path"] == "care_requirements.medical_equipment"]
    assert len(observed) == 1
    if has_context:
        assert observed[0]["decision"] == "invoke"
        assert "ceiling lift sling" in next(req.user for req in provider.requests if req.purpose == "semantic_verify")
    else:
        assert observed[0]["reason"] == "insufficient_retrieval"
    assert by_path(result)["care_requirements.medical_equipment"].status is Status.UNCERTAIN
