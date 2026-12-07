"""Evidence-backed, flattened observations validated against canonical field types."""

import json
import re
from collections.abc import Hashable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from functools import lru_cache

from pydantic import Field, TypeAdapter

from .. import normalization as norm
from ..pipelines.trace import report_diagnostic
from ..schemas import clinical
from ..schemas.documents import DocumentTime, DocumentType, FrozenModel, IngestedDocument, NonBlank
from ..schemas.evidence import ExtractionMethod, FieldEvidence, Observation, ValueState
from ..verification.evidence import EvidenceCitation, anchor_citation


class Category(StrEnum):
    IDENTITY = "patient_identity"
    ENCOUNTER = "hospitalization"
    DIAGNOSES = "diagnoses"
    MEDICATIONS = "medications"
    ALLERGIES = "allergies"
    FUNCTION = "functional_status"
    CARE = "care_requirements"
    SUMMARY = "clinical_summary"


GROUPS = {
    "patient_identity": clinical.PatientIdentity,
    "hospitalization": clinical.Hospitalization,
    "diagnoses": clinical.Diagnosis,
    "medications": clinical.Medication,
    "allergies": clinical.AllergyInformation,
    "allergies.entries": clinical.Allergy,
    "functional_status": clinical.FunctionalStatus,
    "care_requirements": clinical.CareRequirements,
    "clinical_summary": clinical.ClinicalClaim,
}
ENTITY_NAMES = {
    "diagnoses": "name", "medications": "name", "allergies.entries": "allergen",
    "clinical_summary": "statement",
}
CATEGORY_BY_DOCUMENT = {
    DocumentType.ADMISSION_HISTORY: {Category.IDENTITY, Category.ENCOUNTER, Category.DIAGNOSES},
    DocumentType.MEDICATION_ORDERS: {Category.MEDICATIONS},
    DocumentType.PROGRESS_NOTE: {Category.DIAGNOSES, Category.FUNCTION, Category.CARE, Category.SUMMARY},
    DocumentType.PT_ASSESSMENT: {Category.FUNCTION, Category.CARE},
    DocumentType.ALLERGY_RECORD: {Category.ALLERGIES},
    DocumentType.DISCHARGE_PLANNING: {Category.ENCOUNTER, Category.FUNCTION, Category.CARE},
}
DATE_FIELDS = {"date_of_birth", "age_reference_date", "admission_date", "discharge_date"}
NUMERIC_FIELDS = {"age_years", "people_required_for_assistance", "prescribed_dose", "strength", "administered_dose"}


def category_for(field: str) -> Category:
    return Category(field.split(".", 1)[0])


def expected_categories(document: IngestedDocument) -> frozenset[Category]:
    return frozenset(CATEGORY_BY_DOCUMENT.get(document.metadata.document_type, Category))


def needed_categories(document: IngestedDocument) -> frozenset[Category]:
    """Extend the document-type scope when a recognized field supplies a cue."""
    text = "\n".join(page.text for page in document.pages)
    cues = {
        Category.ALLERGIES: r"\ballerg(?:y|ies|en)\b",
        Category.MEDICATIONS: r"\b(?:medications?|prescribed_dose|drug orders?|\d+\s*(?:mg|mcg))\b",
        Category.FUNCTION: r"\b(?:mobility|ambulation|assist(?:ance)?|walker|ADLs?)\b",
        Category.CARE: r"\b(?:nursing|equipment|oxygen|wound care|wheelchair)\b",
        Category.DIAGNOSES: r"\b(?:diagnos(?:is|es)|family history|no evidence of)\b",
    }
    return expected_categories(document) | frozenset(
        category for category, pattern in cues.items() if re.search(pattern, text, re.I)
    )


class FactDraft(FrozenModel):
    field: NonBlank
    entity: NonBlank | None
    state: ValueState
    value_json: str | None = Field(repr=False)
    unit: str | None
    evidence: tuple[EvidenceCitation, ...]
    supersedes: EvidenceCitation | None


class DocumentDraft(FrozenModel):
    assessed_categories: tuple[Category, ...]
    facts: tuple[FactDraft, ...]
    complete: bool = Field(strict=True)


@dataclass(frozen=True, slots=True)
class Fact:
    field: str
    entity: str | None
    observation: Observation
    comparison: Hashable | None
    unit: str | None = None
    supersedes: FieldEvidence | None = None

    @property
    def category(self) -> Category:
        return category_for(self.field)

    @property
    def group(self) -> str:
        return self.field.rsplit(".", 1)[0]

    @property
    def attribute(self) -> str:
        return self.field.rsplit(".", 1)[1]


@dataclass(frozen=True, slots=True)
class DocumentFacts:
    document: IngestedDocument
    facts: tuple[Fact, ...] = ()
    assessed: frozenset[Category] = frozenset()
    methods: frozenset[ExtractionMethod] = frozenset()
    warnings: tuple[str, ...] = ()
    # Retain the requested scope even when a source contains no observed fact.
    scope: frozenset[Category] = frozenset()
    method_categories: tuple[tuple[ExtractionMethod, frozenset[Category]], ...] = ()


@lru_cache(maxsize=100)
def _observation_adapter(field: str) -> TypeAdapter:
    group, attribute = field.rsplit(".", 1)
    annotation = GROUPS[group].model_fields[attribute].annotation
    if not hasattr(annotation, "__args__") or not issubclass(annotation.__args__[0], Observation):
        raise ValueError("field is not a canonical observation")
    return TypeAdapter(annotation.__args__[0])


def _value(field: str, raw: object, unit: str | None) -> tuple[object, Hashable]:
    group, name = field.rsplit(".", 1)
    if name in DATE_FIELDS:
        value = norm.parse_date(raw)
        return value, value
    if name == "effective_at":
        value = (
            datetime.fromisoformat(raw) if isinstance(raw, str) and raw[10:11] in ("T", " ")
            else norm.parse_date(raw)
        )
        return value, value
    if name in {"age_years", "people_required_for_assistance"}:
        value = norm.count_value(raw)
        return value, value
    if name in {"strength", "administered_dose"}:
        amount = norm.parse_decimal(raw["amount"])
        return clinical.Quantity(amount=amount, unit=raw["unit"]), norm.quantity_key(amount, raw["unit"])
    if name == "prescribed_dose":
        value = norm.parse_decimal(raw)
        return value, norm.quantity_key(value, unit or "")
    if name in {"normalized_identifier", "code"}:
        value = clinical.CodedIdentifier.model_validate(raw)
        return value, (value.system, value.code)
    if name == "as_needed":
        value = clinical.AsNeeded.model_validate(raw)
        return value, (value.prn, norm.term_key(value.indication or ""))
    if name == "assistive_devices":
        if not isinstance(raw, (list, tuple)):
            raise ValueError("devices must be a list")
        return tuple(raw), tuple(sorted({norm.term_key(item) for item in raw}))
    if name == "no_known_allergies":
        if type(raw) is not bool:
            raise ValueError("allergy absence must be explicitly boolean")
        return raw, raw
    if not isinstance(raw, str):
        raise ValueError("canonical text field requires a string")
    match name:
        case "full_name":
            key = norm.text_key(raw)
        case "medical_record_number" | "encounter_id":
            key = norm.identifier_key(raw)
        case "frequency":
            key = norm.normalize_frequency(raw)
        case "route":
            key = norm.normalize_route(raw)
        case "formulation":
            key = norm.normalize_formulation(raw)
        case "dose_unit":
            key = norm.unit_key(raw)[0]
        case "name" if group == "medications":
            key = norm.medication_key(raw)
        case _:
            key = norm.term_key(raw)
    return key if name in {"status", "context", "subject"} else raw, key


def raw_json(value: object) -> str:
    if isinstance(value, Decimal):
        return json.dumps(str(value))
    return json.dumps(value, ensure_ascii=False, default=str)


@lru_cache(maxsize=1)
def canonical_catalog() -> dict[str, str]:
    result = {}
    for group, target in GROUPS.items():
        for field, model in target.model_fields.items():
            if getattr(model.annotation, "__args__", ()) and (
                isinstance(model.annotation.__args__[0], type)
                and issubclass(model.annotation.__args__[0], Observation)
            ):
                result[f"{group}.{field}"] = str(model.annotation.__args__[0].model_fields["value"].annotation)
    return result


def _numeric_in_quote(field: str, raw: object, unit: str | None, quote: str) -> bool:
    name = field.rsplit(".", 1)[-1]
    if name in DATE_FIELDS or name == "effective_at":
        expected, _ = _value(field, raw, unit)
        if isinstance(expected, datetime):
            return str(raw) in quote
        for candidate in norm.DATE_IN_TEXT.finditer(quote):
            try:
                if norm.parse_date(candidate[0]) == expected:
                    return True
            except norm.UnrecognizedValue:
                continue
        return False
    if name not in NUMERIC_FIELDS:
        return True
    if name in {"age_years", "people_required_for_assistance"}:
        expected = norm.count_value(raw)
        return any(
            word.casefold() in norm.WORDS_TO_INT and norm.WORDS_TO_INT[word.casefold()] == expected
            or word.isdecimal() and int(word) == expected
            for word in re.findall(r"\b(?:[a-z]+|\d+)\b", quote, re.I)
        )
    amount = raw if name == "prescribed_dose" else raw["amount"]
    uom = unit if name == "prescribed_dose" else raw["unit"]
    wanted = norm.quantity_key(amount, uom or "")
    labels = list(re.finditer(r"\b(strength|administered dose|prescribed dose|dose)\b", quote, re.I))
    if labels:
        wanted_labels = {
            "strength": {"strength"}, "administered_dose": {"administered dose"},
            "prescribed_dose": {"prescribed dose", "dose"},
        }[name]
        quote = " ".join(
            quote[label.end() : labels[index + 1].start() if index + 1 < len(labels) else len(quote)]
            for index, label in enumerate(labels) if label[0].casefold() in wanted_labels
        )
    # The quote can be a short prose span or a lexical JSON object token.
    pattern = re.compile(norm.NUMBER.replace(r"(?![\w.])", r"(?![\d.])") + r"\s*([a-zμµ]+(?:/[a-z]+)?)\b", re.I)
    for match in pattern.finditer(quote):
        try:
            if norm.quantity_key(match[0][:match.start(1) - match.start()].strip(), match[1]) == wanted:
                return True
        except norm.UnrecognizedValue:
            continue
    try:
        value = json.loads(quote, parse_float=Decimal)
        return isinstance(value, dict) and norm.quantity_key(
            value.get("amount", value.get("value")), value.get("code", value.get("unit", ""))
        ) == wanted
    except (ValueError, TypeError, AttributeError):
        return False


def validated_fact(
    row: FactDraft,
    document: IngestedDocument,
    *,
    alias: str,
    method: ExtractionMethod,
) -> tuple[Fact, bool]:
    """Return a typed observation and whether the claimed interpretation passed local checks."""
    adapter = _observation_adapter(row.field)
    group, _ = row.field.rsplit(".", 1)
    if (group in ENTITY_NAMES) != (row.entity is not None):
        raise ValueError("canonical entity fields require an entity key")
    if not row.evidence or any(cite.document != alias for cite in row.evidence):
        if method is ExtractionMethod.MODEL:
            for cite in row.evidence:
                if cite.document != alias:
                    report_diagnostic(
                        "citation_rejected", reason="wrong_observation_document_alias",
                        field_path=row.field, citation=cite.model_dump(mode="json"),
                    )
        raise ValueError("observation evidence must cite its input document")
    if row.supersedes is not None and row.supersedes.document != alias:
        if method is ExtractionMethod.MODEL:
            report_diagnostic(
                "citation_rejected", reason="wrong_supersession_document_alias",
                field_path=row.field, citation=row.supersedes.model_dump(mode="json"),
            )
        raise ValueError("supersession evidence must cite its input document")
    raw = json.loads(row.value_json, parse_float=Decimal) if row.value_json is not None else None
    raw_value = json.loads(raw_json(raw))
    references = tuple(
        anchor_citation(document, cite, field_path=row.field, method=method).model_copy(
            update={"raw_value": raw_value},
        ) for cite in row.evidence
    )
    supersedes = (
        anchor_citation(document, row.supersedes, field_path=row.field, method=method)
        if row.supersedes is not None else None
    )
    state, value, comparable, valid = row.state, None, None, True
    if row.field == "medications.status" and isinstance(raw, str) and norm.text_key(raw) == "unknown":
        state = ValueState.UNKNOWN
    if state is ValueState.DOCUMENTED:
        try:
            value, comparable = _value(row.field, raw, row.unit)
            if not any(_numeric_in_quote(row.field, raw, row.unit, ref.quote) for ref in references):
                if method is ExtractionMethod.MODEL:
                    for cite in row.evidence:
                        report_diagnostic(
                            "citation_rejected", reason="numeric_value_not_supported",
                            field_path=row.field, citation=cite.model_dump(mode="json"),
                        )
                raise ValueError("numeric value is not supported by its quote")
            normalized = json.loads(raw_json(comparable))
            references = tuple(ref.model_copy(update={"normalized_value": normalized}) for ref in references)
            observation = adapter.validate_python({"state": state, "value": value, "evidence": references})
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
            state, comparable, valid = ValueState.EXTRACTION_FAILED, None, False
    elif state is ValueState.EXPLICIT_ABSENCE:
        comparable = True if row.field == "allergies.no_known_allergies" else state
    if state is not ValueState.DOCUMENTED:
        observation = adapter.validate_python({"state": state, "evidence": references})
    return Fact(row.field, row.entity, observation, comparable, row.unit, supersedes), valid
