"""Read predictable prototype JSON and a small FHIR-inspired resource subset."""

from collections.abc import Callable

from ..ingestion.json_text import json_value_span, parse_json
from ..schemas.documents import IngestedDocument
from ..schemas.evidence import ExtractionMethod
from .facts import Category, category_for
from .review_additions import add_reviewed_field
from .rule_builder import RuleBuilder, citation


Path = tuple[str | int, ...]
IDENTITY = {
    "full_name": "full_name", "birth_date": "date_of_birth", "date_of_birth": "date_of_birth",
    "mrn": "medical_record_number", "medical_record_number": "medical_record_number",
    "age_years": "age_years", "age_reference_date": "age_reference_date",
}
ENCOUNTER = {
    "encounter_id": "encounter_id", "admission_date": "admission_date",
    "discharge_date": "discharge_date", "discharge_or_transfer_status": "discharge_or_transfer_status",
}
FUNCTION = (
    "mobility", "assistive_devices", "people_required_for_assistance",
    "activities_of_daily_living", "qualifiers_and_limitations",
)
MEDICATION = ("formulation", "strength", "administered_dose", "route", "frequency",
              "status", "effective_at", "normalized_identifier")


def _pointer(path: Path) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in path)


def _first(items: object) -> object:
    return items[0] if isinstance(items, list) and len(items) == 1 else None


def _date_part(value: object) -> object:
    return value.split("T", 1)[0] if isinstance(value, str) else value


class JsonRules:
    def __init__(self, document: IngestedDocument) -> None:
        self.builder = RuleBuilder(document, ExtractionMethod.STRUCTURED)
        self.text = document.pages[0].text
        self.root = parse_json(self.text)
        self.unmapped_resource = False

    def read(self, path: Path):
        node = self.root
        try:
            for item in path:
                node = node[item]
        except (TypeError, KeyError, IndexError):
            return None
        return node

    def ref(self, path: Path):
        pointer = _pointer(path)
        start, end = json_value_span(self.text, pointer)
        return citation(self.text[start:end], pointer=pointer)

    def emit(
        self, field: str, path: Path, *, entity: str | None = None,
        transform: Callable = lambda value: value, unit: str | None = None, supersedes=None,
    ) -> bool:
        if (value := self.read(path)) is None:
            return False
        try:
            value = transform(value)
        except (ValueError, TypeError, KeyError, AttributeError):
            self.builder.unresolved.add(category_for(field))
            return False
        if value is None:
            return False
        self.builder.add(field, value, self.ref(path), entity=entity, unit=unit, supersedes=supersedes)
        return True

    def mapped(self, path: Path, group: str, fields: dict[str, str], *, supersedes=None) -> None:
        if isinstance(self.read(path), dict):
            for key, attr in fields.items():
                self.emit(f"{group}.{attr}", (*path, key), supersedes=supersedes)

    def collection(self, path: Path, category: Category, handle: Callable) -> None:
        items = self.read(path)
        if items is None:
            return
        if not isinstance(items, list):
            self.builder.unresolved.add(category)
            return
        self.builder.seen.add(category)
        for index, item in enumerate(items):
            if not isinstance(item, dict) or not handle((*path, index), item):
                self.builder.unresolved.add(category)

    def medication(self, path: Path, item: dict) -> bool:
        entity = _pointer(path)
        supersedes = self.ref((*path, "supersedes")) if isinstance(item.get("supersedes"), str) else None
        known = self.emit("medications.name", (*path, "medication"), entity=entity)
        if not known:
            known = self.emit("medications.name", (*path, "name"), entity=entity)
        for attribute in MEDICATION:
            self.emit(f"medications.{attribute}", (*path, attribute),
                      entity=entity, supersedes=supersedes)
        if isinstance(dose := item.get("prescribed_dose"), dict):
            if not self.emit("medications.prescribed_dose", (*path, "prescribed_dose"), entity=entity,
                             transform=lambda value: value.get("amount"), unit=dose.get("unit"),
                             supersedes=supersedes):
                self.builder.unresolved.add(Category.MEDICATIONS)
            self.emit("medications.dose_unit", (*path, "prescribed_dose", "unit"), entity=entity)
        elif dose is not None:
            self.builder.unresolved.add(Category.MEDICATIONS)
        if type(item.get("prn")) is bool:
            self.emit("medications.as_needed", path, entity=entity, transform=lambda value: {
                "prn": value["prn"], "indication": value.get("indication"),
            }, supersedes=supersedes)
        return known

    def allergy(self, path: Path, _item: dict) -> bool:
        entity = _pointer(path)
        known = self.emit("allergies.entries.allergen", (*path, "allergen"), entity=entity)
        for field in ("reaction", "severity", "status"):
            self.emit(f"allergies.entries.{field}", (*path, field), entity=entity)
        return known

    def diagnosis(self, path: Path, _item: dict) -> bool:
        entity = _pointer(path)
        known = self.emit("diagnoses.name", (*path, "name"), entity=entity)
        for field in ("code", "context", "subject", "clinical_status"):
            self.emit(f"diagnoses.{field}", (*path, field), entity=entity)
        return known

    def prototype(self) -> None:
        self.mapped(("patient",), "patient_identity", IDENTITY)
        self.mapped(("patient_identity",), "patient_identity", IDENTITY)
        self.mapped(("encounter",), "hospitalization", ENCOUNTER)
        self.mapped(("hospitalization",), "hospitalization", ENCOUNTER)
        function_path = ("functional_status",)
        marker = (*function_path, "supersedes")
        supersedes = self.ref(marker) if isinstance(self.read(marker), str) else None
        self.mapped(function_path, "functional_status", {field: field for field in FUNCTION}, supersedes=supersedes)
        self.mapped(("care_requirements",), "care_requirements", {
            field: field for field in ("nursing", "therapy", "medical_equipment", "other")
        })
        self.collection(("orders",), Category.MEDICATIONS, self.medication)
        self.collection(("medications",), Category.MEDICATIONS, self.medication)
        self.collection(("diagnoses",), Category.DIAGNOSES, self.diagnosis)
        self.emit("allergies.no_known_allergies", ("no_known_allergies",))
        self.emit("allergies.no_known_allergies", ("allergies", "no_known_allergies"))
        if isinstance(self.read(("allergies",)), dict):
            self.collection(("allergies", "entries"), Category.ALLERGIES, self.allergy)
        else:
            self.collection(("allergies",), Category.ALLERGIES, self.allergy)
        summaries = self.read(("clinical_summary",))
        if isinstance(summaries, list):
            for index, claim in enumerate(summaries):
                path = ("clinical_summary", index)
                self.emit("clinical_summary.statement", (*path, "statement") if isinstance(claim, dict) else path,
                          entity=_pointer(path))

    def _concept(self, field: str, path: Path, entity: str):
        return self.emit(field, (*path, "text"), entity=entity) or (
            _first(self.read((*path, "coding"))) is not None
            and self.emit(field, (*path, "coding", 0, "display"), entity=entity)
        )

    def fhir_patient(self, path: Path) -> None:
        identity = "patient_identity"
        names = self.read((*path, "name"))
        if _first(names) is not None:
            self.emit(f"{identity}.full_name", (*path, "name", 0), transform=lambda name: (
                name.get("text") or " ".join((*name.get("given", []), name.get("family", ""))).strip()
            ) if isinstance(name, dict) else None)
        elif names:
            self.builder.unresolved.add(Category.IDENTITY)
        self.emit(f"{identity}.date_of_birth", (*path, "birthDate"))
        identifiers = self.read((*path, "identifier"))
        if isinstance(identifiers, list):
            for index, item in enumerate(identifiers):
                if not isinstance(item, dict):
                    continue
                types = item.get("type")
                coding = types.get("coding", []) if isinstance(types, dict) else []
                if any(isinstance(code, dict) and code.get("code") == "MR" for code in coding):
                    self.emit(f"{identity}.medical_record_number", (*path, "identifier", index, "value"))

    def fhir_medication(self, path: Path) -> None:
        entity = _pointer(path)
        concept = (*path, "medicationCodeableConcept")
        if not self._concept("medications.name", concept, entity):
            self.builder.unresolved.add(Category.MEDICATIONS)
        self.emit("medications.normalized_identifier", (*concept, "coding", 0), entity=entity,
                  transform=lambda value: {key: value[key] for key in ("code", "system") if key in value})
        self.emit("medications.status", (*path, "status"), entity=entity, transform=lambda value: {
            "on-hold": "held", "stopped": "discontinued", "cancelled": "discontinued",
        }.get(value, value))
        instructions = self.read((*path, "dosageInstruction"))
        if _first(instructions) is None:
            if instructions:
                self.builder.unresolved.add(Category.MEDICATIONS)
            return
        dosage = (*path, "dosageInstruction", 0)
        dose_path = (*dosage, "doseAndRate", 0, "doseQuantity")
        if _first(self.read((*dosage, "doseAndRate"))) is not None:
            if isinstance(dose := self.read(dose_path), dict):
                unit = dose.get("code", dose.get("unit"))
                self.emit("medications.prescribed_dose", dose_path, entity=entity,
                          transform=lambda value: value.get("value"), unit=unit)
            else:
                self.builder.unresolved.add(Category.MEDICATIONS)
        elif self.read((*dosage, "doseAndRate")):
            self.builder.unresolved.add(Category.MEDICATIONS)
        self._concept("medications.route", (*dosage, "route"), entity)
        self.emit("medications.as_needed", (*dosage, "asNeededBoolean"), entity=entity,
                  transform=lambda value: {"prn": value})
        has_frequency = self.emit("medications.frequency", (*dosage, "timing", "code", "text"), entity=entity)
        timing = self.read((*dosage, "timing"))
        if timing is not None and (not has_frequency or not isinstance(timing, dict) or set(timing) - {"code"}):
            self.builder.unresolved.add(Category.MEDICATIONS)
        self.emit("medications.effective_at", (*dosage, "timing", "repeat", "boundsPeriod", "start"),
                  entity=entity)

    def fhir_resource(self, path: Path) -> None:
        resource_type = self.read((*path, "resourceType"))
        entity = _pointer(path) or "/"
        match resource_type:
            case "Patient":
                self.fhir_patient(path)
            case "Encounter":
                self.emit("hospitalization.encounter_id", (*path, "id"))
                self.emit("hospitalization.admission_date", (*path, "period", "start"), transform=_date_part)
                self.emit("hospitalization.discharge_date", (*path, "period", "end"), transform=_date_part)
                self.emit("hospitalization.discharge_or_transfer_status", (*path, "status"))
            case "Condition":
                self._concept("diagnoses.name", (*path, "code"), entity)
                verification = self.read((*path, "verificationStatus", "coding", 0, "code"))
                if verification in ("refuted", "provisional", "differential"):
                    self.emit("diagnoses.context", (*path, "verificationStatus", "coding", 0, "code"),
                              entity=entity, transform=lambda value: "negated" if value == "refuted" else "suspected")
                else:
                    self.emit("diagnoses.context", (*path, "clinicalStatus", "coding", 0, "code"),
                              entity=entity, transform=lambda value: {"inactive": "historical"}.get(value, value))
            case "MedicationRequest":
                self.fhir_medication(path)
            case "AllergyIntolerance":
                concept = (*path, "code", "text")
                if str(self.read(concept)).casefold().strip() == "no known allergies":
                    self.emit("allergies.no_known_allergies", concept, transform=lambda _: True)
                    return
                self._concept("allergies.entries.allergen", (*path, "code"), entity)
                self.emit("allergies.entries.status", (*path, "clinicalStatus", "coding", 0, "code"), entity=entity)
                reaction = self.read((*path, "reaction"))
                if _first(reaction) is not None and _first(self.read((*path, "reaction", 0, "manifestation"))) is not None:
                    self._concept("allergies.entries.reaction", (*path, "reaction", 0, "manifestation", 0), entity)
                    self.emit("allergies.entries.severity", (*path, "reaction", 0, "severity"), entity=entity)
                elif reaction:
                    self.builder.unresolved.add(Category.ALLERGIES)
            case _:
                self.unmapped_resource = True


def extract_structured(document: IngestedDocument):
    rules = JsonRules(document)
    resource_type = rules.read(("resourceType",))
    if resource_type == "Bundle":
        entries = rules.read(("entry",))
        items = (("entry", index, "resource") for index in range(len(entries or ()))) if isinstance(entries, list) else ()
    elif resource_type is not None:
        items = ((),)
    elif isinstance(rules.root, list):
        items = ((index,) for index in range(len(rules.root)))
    else:
        rules.prototype()
        items = ()
    for path in items:
        try:
            rules.fhir_resource(path)
        except (ValueError, TypeError, AttributeError, KeyError):
            # Preserve other resources and send the remaining structured scope to fallback.
            rules.unmapped_resource = True
    if rules.unmapped_resource:
        rules.builder.unresolved.update(rules.builder.seen)
    additions = rules.read(("_review_additions",))
    if document.review_draft and isinstance(additions, list):
        for index, addition in enumerate(additions):
            if isinstance(addition, dict) and isinstance(addition.get("value"), str):
                add_reviewed_field(rules.builder, addition, rules.ref(("_review_additions", index, "value")))
    return rules.builder.finish()
