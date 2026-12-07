"""Resolve V1 entity identifiers from already-validated document anchors."""

import json
import re
from dataclasses import dataclass

from .. import normalization as norm
from ..extraction.facts import ENTITY_NAMES, canonical_catalog
from ..ingestion.json_text import json_value_span
from ..schemas.documents import DocumentFormat, IngestedDocument
from ..schemas.evidence import FieldEvidence, JsonLocation
from ..verification.alignment import entity_slug


_COLLECTIONS = {
    "orders": "medications",
    "medications": "medications",
    "diagnoses": "diagnoses",
    "allergies": "allergies.entries",
    "allergies.entries": "allergies.entries",
}
_PATH = re.compile(r"([\w.]+)\[([^\]]*)\](?:\.(\w+))?")
_DECODER = json.JSONDecoder()
_WHITESPACE = re.compile(r"\s*")


@dataclass(frozen=True, slots=True)
class Entry:
    group: str
    start: int
    end: int
    name: str | None
    identity_details: tuple = ()


def _medication_product(row: dict) -> tuple:
    identifier = row.get("normalized_identifier")
    code = (identifier.get("system"), identifier.get("code")) if isinstance(identifier, dict) else None
    if not code or not all(isinstance(part, str) and part.strip() for part in code):
        code = None
    formulation = row.get("formulation")
    form = norm.term_key(formulation) if isinstance(formulation, str) else None
    if form:
        try:
            form = norm.normalize_formulation(formulation)
        except norm.UnrecognizedValue:
            pass
    strength = row.get("strength")
    quantity = None
    if isinstance(strength, dict):
        try:
            quantity = norm.quantity_key(strength.get("amount"), strength.get("unit"))
        except (ValueError, TypeError, AttributeError, ArithmeticError):
            if all(isinstance(strength.get(key), str) for key in ("amount", "unit")):
                quantity = (strength["amount"], strength["unit"])
    return code, form, quantity


def _entry(group: str, row: object, start: int, end: int) -> Entry:
    if not isinstance(row, dict):
        return Entry(group, start, end, None)
    identity = ENTITY_NAMES[group]
    names = [row[key] for key in (("medication", identity) if group == "medications" else (identity,)) if key in row]
    normalize = norm.medication_key if group == "medications" else norm.term_key
    name = None
    if names and all(isinstance(value, str) and value.strip() for value in names):
        try:
            keys = {normalize(value) for value in names}
            if len(keys) == 1 and "" not in keys:
                name = keys.pop()
        except norm.UnrecognizedValue:
            pass
    if group == "medications":
        details = _medication_product(row)
    elif group == "diagnoses":
        subject = row.get("subject")
        details = (norm.term_key(subject) if isinstance(subject, str) else None,)
    else:
        details = ()
    return Entry(group, start, end, name, details)


def _entries(document: IngestedDocument) -> tuple[Entry, ...]:
    if document.format is not DocumentFormat.JSON:
        return ()
    text = document.pages[0].text
    entries = []
    for container, group in _COLLECTIONS.items():
        try:
            start, end = json_value_span(text, "/" + container.replace(".", "/"))
        except ValueError:
            continue
        if text[start] != "[":
            continue
        cursor = _WHITESPACE.match(text, start + 1).end()
        while cursor < end - 1:
            row, stop = _DECODER.raw_decode(text, cursor)
            entries.append(_entry(group, row, cursor, stop))
            delimiter = _WHITESPACE.match(text, stop).end()
            cursor = _WHITESPACE.match(text, delimiter + 1).end()
    return tuple(entries)


class FieldResolver:
    """Use collection entry bounds for identity, leaving the model's decisions intact."""

    def __init__(self, documents: tuple[IngestedDocument, ...]) -> None:
        self.documents = {document.document_id: document for document in documents}
        self.entries: dict[str, tuple[Entry, ...]] = {}

    def _entries_for(self, document_id: str) -> tuple[Entry, ...]:
        if document_id not in self.entries:
            try:
                self.entries[document_id] = _entries(self.documents[document_id])
            except (ValueError, RecursionError):
                self.entries[document_id] = ()
        return self.entries[document_id]

    def resolve(self, field: str, references: tuple[FieldEvidence, ...]) -> tuple[str, bool]:
        match = _PATH.fullmatch(field)
        if not match:
            return field, True
        alias, identifier, attribute = match.groups()
        group = _COLLECTIONS.get(alias)
        indexed = not identifier or identifier.isdecimal()
        if group is None or (attribute and f"{group}.{attribute}" not in canonical_catalog()):
            return field, not indexed

        matched = []
        for reference in references:
            span = reference.location.span if isinstance(reference.location, JsonLocation) else reference.location
            if span is None or span.page_number != 1:
                continue
            overlapping = [
                entry for entry in self._entries_for(reference.document_id)
                if entry.group == group and entry.start < span.end and span.start < entry.end
            ]
            if not overlapping:
                continue
            entry = overlapping[0]
            if len(overlapping) != 1 or not entry.name or not (entry.start <= span.start < span.end <= entry.end):
                return field, False
            matched.append((reference.document_role, entry.name))

        if not matched:
            return field, not indexed
        if len({name for _, name in matched}) != 1:
            return field, False
        name = matched[0][1]
        slug = entity_slug(name)
        if indexed and {role for role, _ in matched} != {ref.document_role for ref in references}:
            return field, False
        stated_name = norm.term_key(identifier.split(":", 1)[0])
        if group == "medications":
            stated_name = norm.MEDICATION_ALIASES.get(stated_name, stated_name)
        if not indexed and entity_slug(stated_name) != slug:
            return field, False

        peers = []
        for document_id in self.documents:
            members = [entry for entry in self._entries_for(document_id) if entry.group == group and entry.name
                       and entity_slug(entry.name) == slug]
            if len(members) > 1 or any(entry.name != name for entry in members):
                return field, False
            peers.extend(members)
        if any(len({value for value in values if value}) > 1
               for values in zip(*(entry.identity_details for entry in peers))):
            return field, False

        entity = identifier if ":" in identifier else slug
        return f"{group}[{entity}]" + (f".{attribute}" if attribute else ""), True
