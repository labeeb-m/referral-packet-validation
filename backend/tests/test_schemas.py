from decimal import Decimal

import pytest
from pydantic import ValidationError

from referral_verifier.ingestion import DocumentInput, ingest_document, make_evidence
from referral_verifier.schemas.clinical import ClinicalRecord, Diagnosis, Medication, Quantity
from referral_verifier.schemas.completeness import (
    SNF_PROFILE,
    CompletenessProfile,
    FieldRequirement,
    Requirement,
)
from referral_verifier.schemas.documents import DocumentRole
from referral_verifier.schemas.evidence import ExtractionMethod, JsonLocation, Observation, PageLocation
from referral_verifier.schemas.verification import FindingStatus, RunStatus, VerificationFinding


def medication_evidence(role=DocumentRole.SOURCE_RECORD):
    document = ingest_document(DocumentInput("order.json", b'{"synthetic":true,"dose":10}'), role)
    return make_evidence(
        document, JsonLocation(pointer="/dose"),
        field_path="medications[one].prescribed_dose", raw_value=10,
        normalized_value="10 mg", method=ExtractionMethod.STRUCTURED,
        qualifiers=("as needed",),
    )


def test_absence_unknown_and_missing_have_distinct_states():
    kinds = ["UNKNOWN", "NOT_DOCUMENTED", "NOT_APPLICABLE", "EXTRACTION_FAILED"]
    states = [Observation[str](state=state) for state in kinds]
    assert [observation.state.value for observation in states] == kinds
    assert all(observation.value is None for observation in states)
    document = ingest_document(
        DocumentInput("allergy.txt", b"SYNTHETIC: No known allergies."),
        DocumentRole.SOURCE_RECORD,
    )
    evidence = make_evidence(
        document, PageLocation(page_number=1, start=11, end=29),
        field_path="allergies.no_known_allergies", raw_value="No known allergies",
        method=ExtractionMethod.MANUAL,
    )
    absence = Observation[bool](state="EXPLICIT_ABSENCE", evidence=(evidence,))
    assert absence.value is None and absence.evidence[0].quote == "No known allergies"
    with pytest.raises(ValidationError, match="explicit absence requires evidence"):
        Observation[bool](state="EXPLICIT_ABSENCE")
    with pytest.raises(ValidationError, match="requires a value and evidence"):
        Observation[str](state="DOCUMENTED", value="10 mg")
    with pytest.raises(ValidationError, match="only a documented"):
        Observation[str](state="UNKNOWN", value="10 mg")
    assert ClinicalRecord().allergies.no_known_allergies == ()


def test_medication_preserves_strength_dose_administered_dose_and_old_claims():
    first = medication_evidence()
    second = medication_evidence(DocumentRole.REFERRAL_PACKET)
    observation = {
        "state": "DOCUMENTED", "value": "10", "evidence": (first, second),
    }
    medication = Medication(
        medication_id="one",
        strength=({"state": "DOCUMENTED", "value": {"amount": "20", "unit": "mg"},
                   "evidence": (first,)},),
        prescribed_dose=(observation, observation | {"value": "8", "evidence": (first,)}),
        dose_unit=({"state": "DOCUMENTED", "value": "mg", "evidence": (first,)},),
        administered_dose=({"state": "DOCUMENTED", "value": {"amount": "5", "unit": "mg"},
                            "evidence": (second,)},),
    )
    record = ClinicalRecord(medications=(medication,))
    copy = ClinicalRecord.model_validate_json(record.model_dump_json())
    assert copy == record
    assert medication.strength[0].value == Quantity(amount=Decimal("20"), unit="mg")
    assert medication.administered_dose[0].value.amount == Decimal("5")
    assert tuple(item.value for item in medication.prescribed_dose) == (Decimal("10"), Decimal("8"))
    assert medication.prescribed_dose[0].evidence == (first, second)
    with pytest.raises(ValidationError):
        Medication(medication_id="bad", prescribed_dose=(observation | {"value": "-1"},))
    with pytest.raises(ValidationError):
        Diagnosis(diagnosis_id="bad", context=({
            "state": "DOCUMENTED", "value": "yes", "evidence": (first,),
        },))


def test_verification_finding_status_method_and_evidence_roles():
    evidence = medication_evidence()
    fields = {
        "finding_id": "F1", "case_id": "SYN-C", "reason_code": "conflict",
        "explanation": "The synthetic documents disagree.", "method": "deterministic",
    }
    for status in FindingStatus:
        finding = VerificationFinding(status=status, field_path=evidence.field_path, **fields)
        assert VerificationFinding.model_validate_json(finding.model_dump_json()) == finding
    assert {status.value for status in RunStatus} == {"COMPLETE", "PARTIAL", "FAILED"}
    with pytest.raises(ValidationError, match="field path"):
        VerificationFinding(status="MATCHED", **fields)
    with pytest.raises(ValidationError, match="packet evidence"):
        VerificationFinding(status="MATCHED", claim_id="claim", packet_evidence=(evidence,), **fields)
    with pytest.raises(ValidationError, match="requires source evidence"):
        VerificationFinding(status="MISSING", claim_id="claim", suggested_correction="edit", **fields)
    assert VerificationFinding(
        status="MISSING", claim_id="claim", source_evidence=(evidence,),
        suggested_correction="Synthetic edit for review", **fields
    ).review_status.value == "PENDING"


def test_profile_is_validated_configurable_and_leaves_unknown_conditions_open():
    profile = CompletenessProfile.model_validate_json(SNF_PROFILE.model_dump_json())
    rules = {rule.field_path: rule for rule in profile.rules}
    med_rule = rules["medications[].prescribed_dose"]
    assert med_rule.resolve({}) is Requirement.CONDITIONALLY_REQUIRED
    assert med_rule.resolve({"relevant_medication_listed": True}) is Requirement.REQUIRED
    assert med_rule.resolve({"relevant_medication_listed": False}) is Requirement.OPTIONAL
    assert rules["allergies"].requirement is Requirement.REQUIRED
    assert rules["patient_identity.blood_group"].requirement is Requirement.NOT_APPLICABLE
    discharge_rule = rules["hospitalization.discharge_date"]
    assert discharge_rule.resolve({"discharge_date_finalized": False}) is Requirement.OPTIONAL
    with pytest.raises(ValidationError):
        FieldRequirement(field_path="example", requirement="conditionally_required", rationale="test")
    with pytest.raises(ValidationError):
        CompletenessProfile(
            profile_id="example", revision=1, description="test", rules=(med_rule, med_rule)
        )


def test_location_validation_rejects_bad_pointer_or_span():
    with pytest.raises(ValidationError):
        JsonLocation(pointer="/a~3")
    with pytest.raises(ValidationError):
        JsonLocation(pointer="a")
    with pytest.raises(ValidationError):
        PageLocation(page_number=1, start=3, end=3)
