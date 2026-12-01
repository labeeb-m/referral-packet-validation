"""Map extraction traces to the declared document/field evaluation unit."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from ..schemas.evidence import ExtractionMethod, FieldEvidence, ValueState
from ..verification.evidence import anchor_citation


ALIASES = {"apap": "acetaminophen", "paracetamol": "acetaminophen"}
ENTITY = re.compile(r"([^\[]+)\[([^\]]+)\](.*)")
IDENTITY_ATTRIBUTES = {"medications": ".name", "diagnoses": ".name", "allergies.entries": ".allergen"}


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold().strip()).strip("_")


def field_key(field: str) -> str:
    """Use a frozen spelling map. Product-specific slots remain distinct."""
    value = field.strip().casefold()
    match = ENTITY.fullmatch(value)
    if not match:
        return value
    group, entity, suffix = match.groups()
    if group == "medications":
        entity = ALIASES.get(entity, entity)
    if suffix == IDENTITY_ATTRIBUTES.get(group):
        suffix = ""
    if group == "clinical_summary" and not suffix:
        suffix = ".statement"
    return f"{group}[{_slug(entity)}]{suffix}"


def _text(value: str) -> str:
    return " ".join(value.casefold().split())


def _quantity(value, unit: str | None = None):
    if isinstance(value, dict):
        value, unit = value.get("amount", value.get("value")), value.get("unit")
    elif isinstance(value, str) and unit is None:
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?|\.\d+)\s*([a-zA-Z]+)\s*", value)
        if match:
            value, unit = match.groups()
    if unit is None:
        return None
    scales = {"g": ("mass", 1000), "mg": ("mass", 1), "mcg": ("mass", Decimal("0.001")),
              "ml": ("volume", 1)}
    dimension, multiplier = scales.get(unit.casefold(), (unit.casefold(), 1))
    try:
        return dimension, Decimal(str(value)) * multiplier
    except (InvalidOperation, TypeError):
        return None


def normalized(field: str, value):
    """Independent protocol normalization for the declared corpus."""
    if value is None:
        return None
    if field.endswith((".prescribed_dose", ".strength", ".administered_dose")):
        return _quantity(value)
    if field.endswith(".assistive_devices") and isinstance(value, list):
        return tuple(sorted(_text(item) for item in value))
    if not isinstance(value, str):
        return value
    text = _text(value)
    if field.endswith((".date_of_birth", ".admission_date", ".age_reference_date")):
        for layout in ("%Y-%m-%d", "%d %B %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(text, layout).date().isoformat()
            except ValueError:
                continue
    if field.endswith((".medical_record_number", ".encounter_id")):
        return re.sub(r"[\s-]", "", text)
    if field.endswith(".frequency"):
        return {"bid": "twice daily", "qd": "daily"}.get(text, text)
    if field.endswith(".route"):
        return {"iv": "intravenous", "po": "oral", "by mouth": "oral"}.get(text, text)
    if field.startswith("medications[") and field.endswith("]"):
        return ALIASES.get(text, text)
    if field.endswith(".people_required_for_assistance"):
        return {"one": 1, "two": 2, "1": 1, "2": 2}.get(text, text)
    if field.endswith(".no_known_allergies"):
        return {"true": True, "false": False, "no known allergies": True}.get(text, text)
    return text


@dataclass(frozen=True)
class ObservationTrace:
    document: str
    field: str
    raw: object
    method: str
    citations: tuple[FieldEvidence, ...]
    state: str


def traces(stages: dict) -> list[ObservationTrace]:
    material = []
    for item in stages.get("hybrid_extraction", ()):
        entity_names = defaultdict(set)
        for fact in item.facts:
            if fact.entity is not None and fact.field.endswith(
                IDENTITY_ATTRIBUTES.get(fact.group, ".statement")
            ) and fact.observation.state is ValueState.DOCUMENTED:
                key = fact.group, fact.entity, fact.observation.evidence[0].method
                entity_names[key].add(str(fact.observation.evidence[0].raw_value))
        for fact in item.facts:
            citations = fact.observation.evidence
            ref = citations[0]
            path = fact.field
            if fact.entity is not None:
                names = entity_names[fact.group, fact.entity, ref.method]
                label = next(iter(names)) if len(names) == 1 else "unmapped_entity"
                path = f"{fact.group}[{label}].{fact.attribute}"
            raw = ref.raw_value
            if fact.unit and fact.attribute == "prescribed_dose":
                raw = {"amount": raw, "unit": fact.unit}
            material.append(ObservationTrace(
                item.document.original_filename, field_key(path), raw, str(ref.method),
                citations, fact.observation.state.value,
            ))
    for unit in stages.get("baseline_extraction", ()):
        aliases = {item.alias: item.document for item in unit.documents}
        for item in unit.response.observations:
            refs = defaultdict(list)
            for citation in item.evidence:
                document = aliases[citation.document]
                try:
                    ref = anchor_citation(
                        document, citation, field_path=item.field_path, method=ExtractionMethod.MODEL
                    )
                except (ValueError, ArithmeticError, RecursionError):
                    continue
                refs[document.original_filename].append(ref)
            for document, citations in refs.items():
                raw = next((ref.raw_value for ref in citations if ref.raw_value is not None), None)
                material.append(ObservationTrace(
                    document, field_key(item.field_path), raw, "model", tuple(citations), "DOCUMENTED"
                ))
    return material


def serial_observation(item: ObservationTrace) -> dict:
    return {
        "document": item.document, "field": item.field, "raw": item.raw,
        "method": item.method, "state": item.state,
        "evidence": [ref.model_dump(mode="json") for ref in item.citations],
    }


def unique(values) -> set[str]:
    return {json.dumps(value, ensure_ascii=False, sort_keys=True, default=str) for value in values}
