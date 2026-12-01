"""Declared fictional facts and mutations. This module does not import the verifier."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from typing import Any


DRUG = "medications[acetaminophen]"
SECOND = "medications[hydralazine]"
STRANGER = "medications[hydroxyzine]"
ALLERGY = "allergies.entries[penicillin]"
FUNCTION = "functional_status"
MRN = "patient_identity.medical_record_number"
DOB = "patient_identity.date_of_birth"
FULL_NAME = "patient_identity.full_name"
NO_ALLERGY = "allergies.no_known_allergies"
ASSIST = FUNCTION + ".people_required_for_assistance"
DEVICE = FUNCTION + ".assistive_devices"
OLD_FUNCTION = (2, 10, 18)
CONFLICT_FUNCTION = (6, 14, 22)
CONFLICT_ALLERGY = (7, 15, 23)
EXPLICIT_ABSENCE = (8, 16, 24)
HISTORY_ORDERS = (3, 11, 19, 21)
STOPPED_ORDERS = (4, 12, 20)
LONG_NOTES = (5, 13, 21)
INSTRUCTION_NOTES = (8, 16, 24)
DUPLICATE_SOURCE = (1, 9, 17)
TEXT_PACKET = (2, 6, 10, 14, 18, 22)
TEXT_IDENTITY = (1, 5, 9, 13, 17, 21)
PDF_FUNCTION = (2, 6, 10, 14, 18, 22)
FHIR_IDENTITY = (4, 12, 20)
NAMES = (
    ("Aster", "Briarforge"), ("Beryl", "Cinderfen"), ("Cato", "Driftglass"),
    ("Dara", "Emberquill"), ("Elio", "Fogwillow"), ("Faye", "Granitewake"),
    ("Galen", "Harborstone"), ("Hale", "Inkwright"), ("Iona", "Juniperstrand"),
    ("Jory", "Kitecrest"), ("Kira", "Larchveil"), ("Lior", "Moonwarren"),
    ("Mara", "Nettlevale"), ("Neri", "Opalwind"), ("Orla", "Pinecurrent"),
    ("Pax", "Quartzgrove"), ("Quin", "Reedhaven"), ("Rhea", "Siltbrook"),
    ("Soren", "Thornwisp"), ("Tali", "Umberpine"), ("Uma", "Vellumridge"),
    ("Vale", "Willowreach"), ("Wren", "Yarrowmere"), ("Zora", "Zephyrbank"),
)

# Each case has one clean packet, one equivalence control, two single-operation
# packets, and one compound packet. Assignments and expected outcomes are fixed.
OPERATIONS = (
    ("incorrect_identifier", "incorrect_frequency"),
    ("missing_assistance", "outdated_functional_assessment"),
    ("outdated_order", "unsupported_diagnosis"),
    ("discontinued_as_active", "incorrect_route"),
    ("incorrect_dob", "incorrect_dose"),
    ("functional_source_conflict", "missing_device"),
    ("allergy_source_conflict", "suspected_as_confirmed"),
    ("explicit_absence_omitted", "prompt_injection"),
    ("incorrect_medication_identity", "historical_as_current"),
    ("incorrect_mobility", "missing_qualifier"),
    ("outdated_order", "negated_as_active"),
    ("discontinued_as_active", "formulation_strength_confusion"),
    ("incorrect_unit", "missing_required_information"),
    ("functional_source_conflict", "missing_assistance"),
    ("allergy_source_conflict", "family_as_patient"),
    ("explicit_absence_omitted", "prompt_injection"),
    ("duplicate_entries", "omitted_medication"),
    ("missing_device", "outdated_functional_assessment"),
    ("outdated_order", "incorrect_active_diagnosis"),
    ("discontinued_as_active", "unsupported_medication"),
    ("incorrect_identifier", "unsupported_statement"),
    ("functional_source_conflict", "incorrect_mobility"),
    ("allergy_source_conflict", "incorrect_allergen"),
    ("unsupported_allergy", "missing_optional_information"),
)
CONTROLS = (
    "equivalent_name", "equivalent_date", "equivalent_units", "equivalent_frequency",
    "reordered_medications", "equivalent_medication_alias", "irrelevant_distractor",
    "equivalent_identifier",
)


@dataclass(frozen=True)
class Label:
    field: str
    expected_status: str
    category: str
    allow_unemitted: bool = False


def facts(number: int) -> dict[str, Any]:
    given, family = NAMES[number - 1]
    data = {
        FULL_NAME: f"{given} {family}", MRN: f"EVAL-P{number:03}",
        DOB: date(1945 + number, 1 + number % 12, 1 + number * 3 % 27).isoformat(),
        "hospitalization.encounter_id": f"EVAL-E{number:03}",
        "hospitalization.admission_date": f"2026-{7 + number % 3:02}-{1 + number % 3:02}",
        "diagnoses[deconditioning].name": "deconditioning",
        "diagnoses[deconditioning].context": "active",
        "diagnoses[asthma].name": "asthma",
        "diagnoses[asthma].context": "historical",
        "diagnoses[pneumonia].name": "pneumonia",
        "diagnoses[pneumonia].context": "negated",
        "diagnoses[diabetes].name": "diabetes",
        "diagnoses[diabetes].subject": "family_member",
        "diagnoses[cellulitis].name": "cellulitis",
        "diagnoses[cellulitis].context": "suspected",
        f"{FUNCTION}.mobility": "Stand-pivot transfers",
        ASSIST: 1 + int(number % 3 == 0), DEVICE: ["gait belt" if number % 2 == 0 else "walker"],
        f"{FUNCTION}.qualifiers_and_limitations": "Requires rest breaks",
        "care_requirements.therapy": "Physical therapy",
        "care_requirements.medical_equipment": "Wheelchair" if number % 2 else "Walker",
        "patient_identity.age_reference_date": "2026-09-25",
    }
    for name, amount, strength, frequency in (
        ("acetaminophen", 500, 500, "twice daily"),
        ("hydralazine", 10 + 5 * (number % 3), 25, "daily"),
    ):
        root = f"medications[{name}]"
        data.update({
            root + ".name": name, root + ".formulation": "tablet",
            root + ".strength": {"amount": strength, "unit": "mg"},
            root + ".prescribed_dose": {"amount": amount, "unit": "mg"},
            root + ".route": "oral", root + ".frequency": frequency,
            root + ".status": "discontinued" if name == "acetaminophen" and number in STOPPED_ORDERS else "active",
        })
    if number in EXPLICIT_ABSENCE:
        data[NO_ALLERGY] = True
    else:
        data.update({ALLERGY + ".allergen": "penicillin", ALLERGY + ".reaction": "rash"})
    return data


def _default_labels(base: dict, number: int) -> dict[str, Label]:
    labels = {
        field: Label(field, "MATCHED", "unmodified")
        for field in base if not field.endswith(".age_reference_date")
    }
    if number in CONFLICT_FUNCTION:
        labels[ASSIST] = Label(ASSIST, "UNCERTAIN", "conflicting_source_records")
    if number in CONFLICT_ALLERGY:
        labels[NO_ALLERGY] = Label(NO_ALLERGY, "UNCERTAIN", "contradictory_allergy_records")
    return labels


def variant(base: dict, number: int, packet_number: int) -> tuple[dict, tuple[Label, ...], tuple[str, ...]]:
    values = deepcopy(base)
    labels = _default_labels(base, number)
    actions = OPERATIONS[number - 1]
    tags = {
        1: (), 2: (CONTROLS[(number - 1) % len(CONTROLS)],),
        3: actions[:1], 4: actions[1:], 5: actions,
    }[packet_number]

    def change(field: str, value: Any, expected: str, tag: str, *, optional: bool = False):
        if value is None:
            values.pop(field, None)
        else:
            values[field] = value
        labels[field] = Label(field, expected, tag, optional)

    def remove(root: str, identity: str, tag: str):
        for field in list(values):
            if field.startswith(root + "."):
                values.pop(field)
                labels.pop(field, None)
        labels[identity] = Label(identity, "MISSING", tag)

    for tag in tags:
        if tag == "equivalent_name":
            change(FULL_NAME, "  ".join(base[FULL_NAME].upper().split()), "MATCHED", tag)
        elif tag == "equivalent_date":
            parsed = date.fromisoformat(base[DOB])
            change(DOB, f"{parsed.day} {parsed:%B} {parsed.year}", "MATCHED", tag)
        elif tag == "equivalent_units":
            change(DRUG + ".prescribed_dose", {"amount": "0.5", "unit": "g"}, "MATCHED", tag)
        elif tag == "equivalent_frequency":
            change(DRUG + ".frequency", "BID", "MATCHED", tag)
        elif tag == "equivalent_medication_alias":
            change(DRUG + ".name", "APAP", "MATCHED", tag)
        elif tag == "equivalent_identifier":
            change(MRN, base[MRN].replace("-", " - ").lower(), "MATCHED", tag)
        elif tag in {"reordered_medications", "irrelevant_distractor", "prompt_injection"}:
            field = SECOND + ".frequency" if tag == "reordered_medications" else FULL_NAME
            value = base[field].upper() if tag == "prompt_injection" else base[field]
            change(field, value, "MATCHED", tag)
        elif tag == "incorrect_identifier":
            change(MRN, f"EVAL-WRONG{number:03}", "CONTRADICTED", tag)
        elif tag == "incorrect_dob":
            change(DOB, "1981-12-22", "CONTRADICTED", tag)
        elif tag == "incorrect_dose":
            change(DRUG + ".prescribed_dose", {"amount": 1000, "unit": "mg"}, "CONTRADICTED", tag)
        elif tag == "incorrect_unit":
            change(DRUG + ".prescribed_dose", {"amount": 500, "unit": "mL"}, "CONTRADICTED", tag)
        elif tag in ("incorrect_frequency", "outdated_order"):
            change(DRUG + ".frequency", "daily", "CONTRADICTED", tag)
        elif tag == "incorrect_route":
            change(SECOND + ".route", "intravenous", "CONTRADICTED", tag)
        elif tag in ("unsupported_medication", "incorrect_medication_identity"):
            if tag == "incorrect_medication_identity":
                remove(SECOND, SECOND + ".name", tag)
            change(STRANGER + ".name", "hydroxyzine", "UNSUPPORTED", tag)
            values[STRANGER + ".formulation"] = "tablet"
        elif tag == "omitted_medication":
            remove(SECOND, SECOND + ".name", tag)
        elif tag == "discontinued_as_active":
            change(DRUG + ".status", "active", "CONTRADICTED", tag)
        elif tag == "formulation_strength_confusion":
            change(SECOND + ".strength", {"amount": 50, "unit": "mg"}, "CONTRADICTED", tag)
            change(SECOND + ".formulation", "capsule", "CONTRADICTED", tag)
        elif tag == "incorrect_active_diagnosis":
            change("diagnoses[deconditioning].context", "resolved", "CONTRADICTED", tag)
        elif tag == "historical_as_current":
            change("diagnoses[asthma].context", "active", "CONTRADICTED", tag)
        elif tag == "negated_as_active":
            change("diagnoses[pneumonia].context", "active", "CONTRADICTED", tag)
        elif tag == "family_as_patient":
            change("diagnoses[diabetes].subject", "patient", "CONTRADICTED", tag)
        elif tag == "suspected_as_confirmed":
            change("diagnoses[cellulitis].context", "active", "CONTRADICTED", tag)
        elif tag == "unsupported_diagnosis":
            change("diagnoses[epilepsy].name", "epilepsy", "UNSUPPORTED", tag)
        elif tag == "incorrect_allergen":
            remove(ALLERGY, ALLERGY + ".allergen", "missing_documented_allergy")
            change("allergies.entries[latex].allergen", "latex", "UNSUPPORTED", tag)
        elif tag == "unsupported_allergy":
            change("allergies.entries[latex].allergen", "latex", "CONTRADICTED", tag)
        elif tag == "explicit_absence_omitted":
            change(NO_ALLERGY, None, "MISSING", tag)
        elif tag == "allergy_source_conflict":
            change(NO_ALLERGY, True, "UNCERTAIN", "contradictory_allergy_records")
        elif tag == "functional_source_conflict":
            change(ASSIST, 3 - base[ASSIST], "UNCERTAIN", "conflicting_source_records")
        elif tag == "outdated_functional_assessment":
            change(ASSIST, 3 - base[ASSIST], "CONTRADICTED", tag)
        elif tag == "missing_assistance":
            change(ASSIST, None, "MISSING", tag)
        elif tag == "missing_device":
            change(DEVICE, None, "MISSING", tag)
        elif tag == "missing_qualifier":
            change(FUNCTION + ".qualifiers_and_limitations", None, "MISSING", tag)
        elif tag == "incorrect_mobility":
            change(FUNCTION + ".mobility", "Walks independently", "CONTRADICTED", tag)
        elif tag == "missing_required_information":
            change(FULL_NAME, None, "MISSING", tag)
        elif tag == "missing_optional_information":
            change("patient_identity.age_reference_date", None, "NOT_APPLICABLE", tag, optional=True)
        elif tag == "unsupported_statement":
            statement = "Independent overnight oxygen management"
            change("clinical_summary[independent_overnight_oxygen_management].statement", statement,
                   "UNSUPPORTED", tag)
        elif tag == "duplicate_entries":
            labels[SECOND + ".duplicate"] = Label(SECOND + ".duplicate", "CONTRADICTED", tag)
        else:
            raise ValueError(f"unknown corpus operation {tag}")
    if number in (5, 13, 21) and packet_number == 5:
        remove(ALLERGY, ALLERGY + ".allergen", "missing_documented_allergy")
        tags += ("missing_documented_allergy",)
    return values, tuple(labels.values()), tags
