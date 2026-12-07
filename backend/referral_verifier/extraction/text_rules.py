"""Section and label rules for predictable synthetic document text."""

import re
from collections.abc import Mapping

from ..normalization import UnrecognizedValue, WORDS_TO_INT, medication_key, text_key
from ..schemas.documents import IngestedDocument
from ..schemas.evidence import ExtractionMethod, ValueState
from .facts import Category, category_for
from .review_additions import read_text_addition
from .rule_builder import RuleBuilder, citation


FIELD_ALIASES = {
    "patient_identity.full_name": ("patient name", "full name", "patient's name"),
    "patient_identity.medical_record_number": ("patient id", "mrn", "medical record number", "patient number"),
    "patient_identity.date_of_birth": ("dob", "date of birth", "birth date"),
    "hospitalization.encounter_id": ("encounter", "encounter id", "encounter number"),
    "hospitalization.admission_date": ("admission", "admission date", "admitted"),
    "hospitalization.discharge_date": ("discharge date", "transfer date"),
    "hospitalization.discharge_or_transfer_status": ("discharge status", "transfer status"),
    "functional_status.activities_of_daily_living": ("adls", "activities of daily living"),
    "functional_status.mobility": ("mobility", "transfers", "ambulation"),
    "functional_status.qualifiers_and_limitations": ("limitations", "functional limitations", "qualifiers and limitations"),
    "functional_status.assistive_devices": ("assistive devices", "mobility equipment"),
    "care_requirements.nursing": ("nursing requirements", "nursing needs"),
    "care_requirements.therapy": ("therapy requirements", "therapy needs"),
    "care_requirements.medical_equipment": ("medical equipment", "equipment"),
}
SECTION_ALIASES = {
    Category.MEDICATIONS: ("medications", "current medications", "medication list",
                           "active medications", "medications on the current record"),
    Category.ALLERGIES: ("allergies", "known allergies", "allergy list"),
    Category.DIAGNOSES: ("diagnoses", "problem list"),
    Category.FUNCTION: ("functional status", "functional assessment"),
    Category.CARE: ("care requirements",),
    Category.SUMMARY: ("summary", "clinical summary", "hospital course"),
}
DATE = r"(?:\d{4}[-/]\d{2}[-/]\d{2}|\d{1,2}/\d{1,2}/\d{4}|[a-z]{3,9}\.? \d{1,2},? \d{4}|\d{1,2} [a-z]{3,9}\.? \d{4})"
AMOUNT = r"(?:\d+(?:\.\d+)?|\.\d+)"
UNITS = r"[a-zμµ]+(?:/[a-z]+)?"
FORM = r"(?:extended[- ]release tablet|immediate[- ]release tablet|tablet|tab|capsule|cap|solution|injection)"
MED_LINE = re.compile(
    rf"^[-*]?\s*(?P<name>[\w-][\w -]*?)\s+(?P<form>{FORM}),?\s+strength\s+"
    rf"(?P<strength>{AMOUNT})\s*(?P<strength_unit>{UNITS});\s*(?P<rest>.+)$",
    re.I,
)
ORDER_LINE = re.compile(
    rf"^(?P<name>[\w-][\w -]*?)\s+(?P<strength>{AMOUNT})\s*(?P<strength_unit>{UNITS})\s+"
    rf"(?P<form>{FORM}):\s*(?P<rest>.+)$", re.I,
)
MED_LABEL = re.compile(rf"^Medication:\s*(?P<name>[\w -]+?),\s*(?P<form>{FORM})[.]?$", re.I)
MED_STATUS = re.compile(
    r"^Medication status for\s+([\w -]+?):\s*(active|held|on hold|discontinued|unknown)[.]?$", re.I,
)
DOSE_LINE = re.compile(
    rf"^(?P<dose>{AMOUNT})\s*(?P<unit>{UNITS})\s+"
    r"(?P<route>by mouth|orally|oral|po|iv|intravenous|im|intramuscular|subcutaneous|sq|topical|inhaled)\s+"
    r"(?P<frequency>.+)$", re.I,
)
ASSIST = re.compile(
    rf"\b(?P<count>\d+|{'|'.join(WORDS_TO_INT)})[ -]+(?:persons?|people)\b", re.I
)
DEVICES = re.compile(r"\b(front[- ]wheeled walker|rolling walker|gait belt|wheelchair|walker|cane)\b", re.I)
DIAGNOSIS_PATTERNS = (
    (re.compile(r"\b(?:no evidence of|explicitly negate[s]?)\s+([^.;]+)", re.I), "negated", "patient"),
    (re.compile(r"\bfamily history:\s*(?:mother|father|sister|brother)\s+(?:with|had)\s+([^.;]+)", re.I),
     "historical", "family_member"),
    (re.compile(r"\b([^.;]+?)\s+is recorded in the patient(?:'|’)s (?:mother|father|sister|brother)\b", re.I),
     "historical", "family_member"),
    (re.compile(r"\b(?:the )?patient has a history of\s+([^.;]+)", re.I), "historical", "patient"),
    (re.compile(r"\b(?:the )?patient has active\s+([^.;]+)", re.I), "active", "patient"),
    (re.compile(r"\b(?:active|admitting) diagnos(?:is|es):\s*([^.;]+)", re.I), "active", "patient"),
    (re.compile(r"^suspected diagnos(?:is|es):\s*([^.;]+)", re.I), "suspected", "patient"),
    (re.compile(r"^resolved diagnos(?:is|es):\s*([^.;]+)", re.I), "resolved", "patient"),
)


def _key(value: str) -> str:
    return text_key(value.replace("’", "'")).rstrip(" :")


class TextRules(RuleBuilder):
    def __init__(self, document: IngestedDocument, aliases: Mapping[str, tuple[str, ...]]) -> None:
        super().__init__(document, ExtractionMethod.RULE)
        self.aliases = {
            _key(label): field
            for field, labels in aliases.items() if "." in field for label in labels
        }
        sections = SECTION_ALIASES | {Category(field): values for field, values in aliases.items() if "." not in field}
        self.sections = {_key(label): section for section, labels in sections.items() for label in labels}
        self.section: Category | None = None
        self.page = 0
        self.start = 0
        self.line = ""
        self.previous_medication: tuple[str, str] | None = None

    def quote(self):
        return citation(self.line, page=self.page, start=self.start)

    def heading(self, key: str) -> bool:
        if section := self.sections.get(key):
            self.section = section
            self.seen.add(section)
            return True
        return False

    def labels(self, text: str) -> bool:
        found = False
        for part in re.split(r"\s*[|;]\s*", text):
            match = re.fullmatch(r"([^:]+):\s*(.+)", part)
            if match:
                field = self.aliases.get(_key(match[1]))
                value = match[2]
            else:
                label = re.match(
                    r"^(MRN|DOB|Encounter|Admitted|Admission)\s+(.+)", part, re.I,
                )
                if not label:
                    continue
                field = self.aliases.get(_key(label[1]))
                value = label[2]
            if not field:
                continue
            if field == "functional_status.mobility" and match and _key(match[1]) == "transfers" and (
                ASSIST.search(value) or re.match(r"using\s+", value, re.I)
            ):
                # An assistance/device statement does not establish the type of mobility by itself.
                continue
            category = category_for(field)
            found = True
            self.section = category
            value = value.strip().rstrip(".")
            if field.endswith(("admission_date", "discharge_date", "date_of_birth")):
                date = re.match(DATE, value, re.I)
                if not date:
                    if re.search(r"\b(?:pending|unconfirmed|unknown|tbd)\b", value, re.I):
                        self.add(field, None, self.quote(), state=ValueState.UNKNOWN)
                    else:
                        self.unresolved.add(category)
                    continue
                value = date[0]
            elif field.endswith("assistive_devices"):
                if _key(value) in {"none", "no assistive devices"}:
                    value = []
                elif re.search(r"\b(?:without|no|not|denies)\b", value, re.I):
                    self.unresolved.add(category)
                    continue
                else:
                    value = [item[0] for item in DEVICES.finditer(value)]
                    if not value:
                        self.unresolved.add(category)
                        continue
            self.add(field, value, self.quote())
        return found

    def demographics(self, text: str) -> bool:
        referral = re.fullmatch(r"SYNTHETIC SNF REFERRAL\s*\|\s*(.+)", text, re.I)
        if referral:
            self.add("patient_identity.full_name", referral[1], self.quote())
            return True
        identity = re.match(
            rf"^(?:Patient\s+)?([a-z][a-z .'-]+?)[,;]\s*(?:born|date of birth|dob)\s+({DATE})",
            text, re.I,
        )
        if identity and not re.match(r"^(?:Dr\.|Physician|Provider|Mother|Father)\b", identity[1], re.I):
            self.add("patient_identity.full_name", identity[1], self.quote())
            self.add("patient_identity.date_of_birth", identity[2], self.quote())
            return True
        return False

    def medication(self, text: str) -> bool:
        match = MED_LINE.fullmatch(text) or ORDER_LINE.fullmatch(text)
        label = MED_LABEL.fullmatch(text) if match is None else None
        if not (match or label):
            return False
        row = match or label
        self.section = Category.MEDICATIONS
        entity = f"{self.page}:{self.start}"
        ref = self.quote()
        name = row["name"].strip()
        self.add("medications.name", name, ref, entity=entity)
        self.add("medications.formulation", row["form"], ref, entity=entity)
        try:
            self.previous_medication = (medication_key(name), entity)
        except UnrecognizedValue:
            self.previous_medication = None
        if match is None:
            return True
        rest = match["rest"].strip().rstrip(".")
        dose = DOSE_LINE.fullmatch(rest)
        self.add("medications.strength", {"amount": match["strength"], "unit": match["strength_unit"]},
                 ref, entity=entity)
        if not dose:
            disposition = {"held": "held", "on hold": "held", "discontinued": "discontinued"}
            status = disposition.get(_key(rest))
            if status:
                self.add("medications.status", status, ref, entity=entity)
            else:
                self.unresolved.add(Category.MEDICATIONS)
            return True
        raw_frequency = re.split(r",\s*effective\b", dose["frequency"], maxsplit=1, flags=re.I)[0]
        frequency, *prn = re.split(r"\s+as needed(?:\s+for\s+)?", raw_frequency, maxsplit=1, flags=re.I)
        # Anchor the administration dose to its own fragment rather than the strength near it.
        offset = self.line.index(match["rest"])
        end = offset + dose.end("unit")
        self.add("medications.prescribed_dose", dose["dose"],
                 citation(self.line[offset:end], page=self.page, start=self.start + offset),
                 entity=entity, unit=dose["unit"])
        self.add("medications.dose_unit", dose["unit"], ref, entity=entity)
        self.add("medications.route", "oral" if _key(dose["route"]) == "orally" else dose["route"], ref,
                 entity=entity)
        self.add("medications.frequency", frequency, ref, entity=entity)
        if prn:
            self.add("medications.as_needed", {"prn": True, "indication": prn[0] or None},
                     ref, entity=entity)
        return True

    def allergy(self, text: str) -> bool:
        value = re.sub(r"^(?:allergy|allergies):\s*", "", text, flags=re.I)
        if re.match(r"^no known (?:drug )?allergies\b|^(?:nkda|nka)\s*[.]?$", value, re.I):
            if re.match(r"^(?:no known drug allergies|nkda)\b", value, re.I):
                self.unresolved.add(Category.ALLERGIES)
                return True
            self.add("allergies.no_known_allergies", True, self.quote())
            self.section = Category.ALLERGIES
            return True
        match = re.match(r"^(?:allergy|allergies):\s*([^.;]+)", text, re.I)
        if not match:
            return False
        if re.search(r"\b(?:unknown|none listed|not documented|not reviewed)\b", match[1], re.I):
            self.add("allergies.no_known_allergies", None, self.quote(), state=ValueState.UNKNOWN)
            return True
        # Recognize an allergen with optional reaction and explicit severity.
        entries = re.split(r"\s*,\s*", match[1])
        if not 1 <= len(entries) <= 3 or (len(entries) == 3 and _key(entries[2]) not in {
            "mild", "moderate", "severe",
        }):
            self.unresolved.add(Category.ALLERGIES)
            return True
        entity = f"{self.page}:{self.start}"
        for field, value in zip(("allergen", "reaction", "severity"), entries):
            self.add(f"allergies.entries.{field}", value, self.quote(), entity=entity)
        self.section = Category.ALLERGIES
        return True

    def diagnoses(self, text: str) -> bool:
        matched = False
        for pattern, context, subject in DIAGNOSIS_PATTERNS:
            for match in pattern.finditer(text):
                if re.search(r"\b(?:possible|versus|unclear|or|rule out|not)\b", match[1], re.I):
                    self.unresolved.add(Category.DIAGNOSES)
                    continue
                for index, term in enumerate(re.split(r"\s*,\s*|\s+and\s+", match[1])):
                    entity = f"{self.page}:{self.start}:{match.start()}:{index}"
                    for attr, value in (("name", term.strip()), ("context", context), ("subject", subject)):
                        self.add(f"diagnoses.{attr}", value, self.quote(), entity=entity)
                    matched = True
        if matched:
            self.section = Category.DIAGNOSES
        return matched

    def functional(self, text: str) -> bool:
        if not re.search(r"\b(?:mobility|transfer(?:s|ring)?|ambulat\w*|walker|gait belt)\b", text, re.I):
            return False
        assist = list(ASSIST.finditer(text))
        devices = [match[0] for match in DEVICES.finditer(text)]
        positive_transfer = bool(re.search(r"\b(?:assist\w*|stand-pivot|requires?|help|gait belt|walker)\b", text, re.I))
        if not positive_transfer and not assist:
            return False
        if re.search(r"\b(?:unclear|unconfirmed|no longer|does not|denies|declined|without|confirm|might)\b", text, re.I):
            self.unresolved.add(Category.FUNCTION)
            return False
        ref = self.quote()
        for count in assist:
            self.add("functional_status.people_required_for_assistance", count["count"], ref)
        if devices:
            self.add("functional_status.assistive_devices", devices, ref)
        self.section = Category.FUNCTION
        return bool(assist or devices)

    def care(self, text: str) -> bool:
        if not re.match(r"^(?:care:|needs\s+nursing|physical therapy follow-up)", text, re.I):
            return False
        for field, pattern in (
            ("nursing", r"\bnursing\s+[^.;]+?(?=\s+and\s+physical therapy|[.;]|$)"),
            ("therapy", r"\b(?:physical|occupational|speech) therapy\b"),
            ("medical_equipment", r"\b(?:wheelchair|transfer equipment)\b"),
        ):
            if match := re.search(pattern, text, re.I):
                self.add(f"care_requirements.{field}", match[0], self.quote())
        self.section = Category.CARE
        return True

    def parse(self, text: str) -> None:
        preceding = self.previous_medication
        self.previous_medication = None
        if status := MED_STATUS.fullmatch(text):
            try:
                name = medication_key(status[1])
            except UnrecognizedValue:
                name = None
            if preceding and preceding[0] == name:
                state = status[2].casefold()
                self.add("medications.status", "held" if state == "on hold" else state,
                         self.quote(), entity=preceding[1])
            else:
                self.unresolved.add(Category.MEDICATIONS)
            return
        if read_text_addition(self, text, self.quote()):
            return
        key = _key(text)
        if self.heading(key):
            return
        if re.match(r"^synthetic (?:admission|medication|physician|physical therapy|allergy|discharge|therapy addendum)", text, re.I):
            return
        if self.section is Category.SUMMARY and not re.match(r"^[^:]+:", text):
            # Keep narrative for the extractor or semantic stage.
            self.unresolved.add(Category.SUMMARY)
            return
        demographics = self.demographics(text)
        labels = self.labels(text)
        if demographics or labels:
            self.functional(text)
            self.diagnoses(text)
            self.care(text)
            return
        if self.medication(text) or self.allergy(text):
            return
        diagnoses = self.diagnoses(text)
        functional = self.functional(text)
        care = self.care(text)
        if diagnoses or functional or care:
            return
        if re.match(r"^(?:Final\. Effective\b|August \d|September \d)", text, re.I):
            return
        if self.section in (Category.MEDICATIONS, Category.ALLERGIES, Category.DIAGNOSES, Category.SUMMARY):
            self.unresolved.add(self.section)
        if re.search(r"\b(?:ambulat\w*|mobility|transfer assistance)\b", text, re.I):
            self.unresolved.add(Category.FUNCTION)
        if re.match(r"^clinical summary\s*:", text, re.I):
            self.unresolved.add(Category.SUMMARY)

    def extract(self):
        for page in self.document.pages:
            self.page = page.number
            self.start = 0
            self.previous_medication = None
            for line in page.text.splitlines(keepends=True):
                self.line = line.rstrip("\r\n")
                if self.line.strip():
                    self.parse(self.line.strip())
                self.start += len(line)
        return self.finish()


def extract_text(
    document: IngestedDocument, aliases: Mapping[str, tuple[str, ...]] = FIELD_ALIASES
):
    return TextRules(document, aliases).extract()
