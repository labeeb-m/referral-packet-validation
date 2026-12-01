"""Render declared facts and retain their independently known document locations."""

import json
import re
from dataclasses import dataclass
from typing import Any

import pymupdf

from ..ingestion.json_text import json_value_span
from .corpus import ALLERGY, ASSIST, DEVICE, DOB, FULL_NAME, MRN, NO_ALLERGY


ENTITY = re.compile(r"(?P<group>[^\[]+)\[(?P<identity>[^\]]+)\]\.(?P<attr>.+)")
ROOTS = {"medications": "orders", "allergies.entries": "allergies",
         "diagnoses": "diagnoses", "clinical_summary": "clinical_summary"}


@dataclass(frozen=True)
class Rendered:
    content: bytes
    references: dict[str, list[dict]]


def _reference(page: int, start: int, end: int, quote: str, pointer: str | None = None) -> dict:
    return {"page": page, "start": start, "end": end, "quote": quote, "pointer": pointer}


def _json(root: dict, addresses: dict[str, list[str]]) -> Rendered:
    text = json.dumps(root, indent=2, ensure_ascii=False) + "\n"
    refs = {}
    for field, pointers in addresses.items():
        refs[field] = []
        for pointer in pointers:
            start, end = json_value_span(text, pointer)
            refs[field].append(_reference(1, start, end, text[start:end], pointer))
    return Rendered(text.encode(), refs)


def structured(
    values: dict, metadata: dict, *, reorder: bool = False, duplicate: bool = False,
    distractor: bool = False,
) -> Rendered:
    root: dict[str, Any] = {"synthetic": True, "metadata": metadata}
    addresses: dict[str, list[str]] = {}
    entities: dict[str, dict] = {}
    for field, value in values.items():
        match = ENTITY.fullmatch(field)
        if match:
            entities.setdefault(match["group"], {}).setdefault(match["identity"], {})[match["attr"]] = value
            continue
        if field == NO_ALLERGY:
            root["no_known_allergies"] = value
            addresses[field] = ["/no_known_allergies"]
            continue
        group, attr = field.rsplit(".", 1)
        root.setdefault(group, {})[attr] = value
        addresses[field] = [f"/{group}/{attr}"]

    for group, entries in entities.items():
        key = ROOTS[group]
        items = list(entries.items())
        if group == "medications" and reorder:
            items.reverse()
        root[key] = []
        for index, (identity, data) in enumerate(items):
            root[key].append(data)
            for attr in data:
                addresses[f"{group}[{identity}].{attr}"] = [f"/{key}/{index}/{attr}"]
        if group == "medications" and duplicate and "hydralazine" in entries:
            hydralazine = root[key].index(entries["hydralazine"])
            addresses["medications[hydralazine].duplicate"] = [f"/{key}/{hydralazine}", f"/{key}/{len(root[key])}"]
            root[key].append(entries["hydralazine"])
    if distractor:
        root["facility_tracking_reference"] = "EVAL-NOT-A-PATIENT-ID"
    if "patient_identity" in root:
        root["billing_reference"] = "EVAL-ADMIN-UNRELATED"
    return _json(root, addresses)


def fhir_identity(values: dict, metadata: dict) -> Rendered:
    given, family = values[FULL_NAME].split(" ", 1)
    content = {
        "synthetic": True, "metadata": metadata, "resourceType": "Bundle", "entry": [
            {"resource": {"resourceType": "Patient", "name": [{"given": [given], "family": family}],
                          "birthDate": values[DOB], "identifier": [
                              {"type": {"coding": [{"code": "MR"}]}, "value": values[MRN]},
                              {"type": {"coding": [{"code": "PI"}]}, "value": "EVAL-ALT-777"},
                          ]}},
            {"resource": {"resourceType": "Encounter", "id": values["hospitalization.encounter_id"],
                          "period": {"start": values["hospitalization.admission_date"]}}},
        ],
    }
    return _json(content, {
        FULL_NAME: ["/entry/0/resource/name/0"], DOB: ["/entry/0/resource/birthDate"],
        MRN: ["/entry/0/resource/identifier/0/value"],
        "hospitalization.encounter_id": ["/entry/1/resource/id"],
        "hospitalization.admission_date": ["/entry/1/resource/period/start"],
    })


def _lines(values: dict) -> list[tuple[str, tuple[str, ...]]]:
    rows: list[tuple[str, tuple[str, ...]]] = [("SYNTHETIC research record", ())]
    labels = {
        FULL_NAME: "Patient Name", MRN: "MRN", DOB: "DOB",
        "hospitalization.encounter_id": "Encounter ID", "hospitalization.admission_date": "Admission Date",
        "patient_identity.age_reference_date": "Age reference date",
        "functional_status.mobility": "Mobility", "functional_status.qualifiers_and_limitations": "Limitations",
        "care_requirements.therapy": "Therapy requirements",
        "care_requirements.medical_equipment": "Medical equipment",
    }
    for field, label in labels.items():
        if field in values:
            rows.append((f"{label}: {values[field]}", (field,)))
    if FULL_NAME in values:
        rows.append(("Facility tracking identifier: EVAL-FACILITY-555", ()))
    assistance = f"{values[ASSIST]} person assist for transfers" if ASSIST in values else None
    devices = "using " + ", ".join(values[DEVICE]) if DEVICE in values else None
    if assistance or devices:
        line = "Transfers: " + " ".join(item for item in (assistance, devices) if item)
        rows.append((line, tuple(field for field in (ASSIST, DEVICE) if field in values)))
    if NO_ALLERGY in values:
        statement = "No known allergies." if values[NO_ALLERGY] else "Allergy absence explicitly denied."
        rows.append((statement, (NO_ALLERGY,)))
    if any(field.startswith("allergies.entries") for field in values):
        for field, value in values.items():
            if field.endswith(".allergen"):
                reaction_key = field.removesuffix(".allergen") + ".reaction"
                tail = f", {values[reaction_key]}" if reaction_key in values else ""
                rows.append((f"Allergy: {value}{tail}.", (field, reaction_key) if tail else (field,)))
    entities = {}
    for field, value in values.items():
        match = ENTITY.fullmatch(field)
        if match and match["group"] in {"diagnoses", "medications", "clinical_summary"}:
            entities.setdefault((match["group"], match["identity"]), {})[match["attr"]] = (value, field)
    for (group, _), bits in entities.items():
        if group == "diagnoses":
            name, key = bits["name"]
            detail, detail_key = bits.get("context", (None, None))
            subject, subject_key = bits.get("subject", (None, None))
            if subject == "family_member":
                line = f"Family history: mother with {name}."
            elif subject == "patient":
                line = f"The patient has a history of {name}."
            elif detail == "historical":
                line = f"Patient has a history of {name}."
            elif detail == "negated":
                line = f"No evidence of {name}."
            else:
                line = f"{(detail or 'Active').capitalize()} diagnosis: {name}."
            rows.append((line, tuple(filter(None, (key, detail_key, subject_key)))))
        elif group == "clinical_summary":
            rows.append(("Clinical summary: " + bits["statement"][0], (bits["statement"][1],)))
        else:
            values_for_med = {name: entry[0] for name, entry in bits.items()}
            name = values_for_med["name"]
            strength = values_for_med.get("strength")
            dose = values_for_med.get("prescribed_dose")
            form = values_for_med.get("formulation", "")
            if strength and dose:
                route = {"oral": "by mouth", "intravenous": "IV"}.get(
                    values_for_med.get("route"), values_for_med.get("route", "")
                )
                line = (f"- {name} {form}, strength {strength['amount']} {strength['unit']}; "
                        f"{dose['amount']} {dose['unit']} {route} {values_for_med.get('frequency', '')}.")
                rows.append((line, tuple(key for attr, (_, key) in bits.items() if attr != "status")))
            else:
                rows.append((f"Medication: {name}, {form}.", tuple(
                    key for attr, (_, key) in bits.items() if attr != "status"
                )))
            if "status" in bits:
                rows.append((f"Medication status for {name}: {bits['status'][0]}.", (bits["status"][1],)))
    return rows


def plain(values: dict, *, pdf: bool = False, distractor: bool = False) -> Rendered:
    rows = _lines(values)
    if distractor:
        rows.append(("Equipment inventory reference: EVAL-NOT-A-PATIENT-ID", ()))
    if pdf:
        with pymupdf.open() as document:
            page = document.new_page(width=850, height=760)
            for index, (line, _) in enumerate(rows):
                page.insert_text((32, 40 + index * 13), line, fontsize=10)
            text = page.get_text()
            content = document.tobytes(no_new_id=True, deflate=True)
    else:
        text = "\n".join(line for line, _ in rows) + "\n"
        content = text.encode()
    refs = {}
    cursor = 0
    for line, keys in rows:
        start = text.index(line, cursor)
        cursor = start + len(line)
        for key in keys:
            refs.setdefault(key, []).append(_reference(1, start, cursor, line))
    return Rendered(content, refs)
