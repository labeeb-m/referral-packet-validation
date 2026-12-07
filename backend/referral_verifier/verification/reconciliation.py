"""Explicit source precedence for the synthetic V4 prototype."""

import re
from collections import defaultdict
from datetime import date, datetime

from pydantic import Field

from ..extraction.facts import Category, DocumentFacts, Fact
from ..ingestion.json_text import parse_json_value
from ..schemas.documents import DocumentTime, DocumentType, FrozenModel, IngestedDocument
from ..schemas.evidence import JsonLocation
from .alignment import Entity
from .comparison import Resolution, evidence_for, resolve_unanimous


class SourcePolicy(FrozenModel):
    policy_id: str = "synthetic-snf-source-precedence"
    revision: int = Field(default=2, ge=1)
    medication_authorities: tuple[DocumentType, ...] = (DocumentType.MEDICATION_ORDERS,)
    diagnosis_authorities: tuple[DocumentType, ...] = ()
    functional_authorities: tuple[DocumentType, ...] = (DocumentType.PT_ASSESSMENT,)
    require_same_encounter: bool = True
    require_finalized: bool = True


DEFAULT_SOURCE_POLICY = SourcePolicy()
_ACTIVE_INSTRUCTIONS = {
    "prescribed_dose", "administered_dose", "route", "frequency", "as_needed",
}


def _calendar(value: DocumentTime) -> date:
    return value.date() if isinstance(value, datetime) else value


def _later(first: DocumentTime | None, second: DocumentTime | None) -> bool:
    if first is None or second is None:
        return False
    if isinstance(first, datetime) and isinstance(second, datetime):
        if (first.utcoffset() is None) == (second.utcoffset() is None):
            return first > second
        return False
    return _calendar(first) > _calendar(second)


def _document_id(fact: Fact) -> str:
    return fact.observation.evidence[0].document_id


class SourceReconciler:
    def __init__(
        self, sources: tuple[DocumentFacts, ...], packet: IngestedDocument, policy: SourcePolicy
    ) -> None:
        self.policy = policy
        self.anchor_time = packet.metadata.effective_at or packet.metadata.created_at
        self.documents = {item.document.document_id: item.document for item in sources}
        self.entities: dict[tuple, Entity] = {}
        self.medications: dict[object, list[Entity]] = defaultdict(list)
        grouped = defaultdict(list)
        for document in sources:
            for fact in document.facts:
                if fact.entity is not None:
                    grouped[self._entity_key(fact)].append(fact)
        for key, facts in grouped.items():
            entity = Entity(facts[0].group, tuple(facts))
            self.entities[key] = entity
            if entity.group == "medications" and len(names := entity.values("name")) == 1:
                self.medications[next(iter(names))].append(entity)

    @staticmethod
    def _entity_key(fact: Fact) -> tuple:
        ref = fact.observation.evidence[0]
        return ref.document_id, ref.method, fact.group, fact.entity

    def _time(self, fact: Fact) -> DocumentTime | None:
        entity = self.entities.get(self._entity_key(fact))
        if entity and len(known := entity.values("effective_at")) == 1:
            return next(iter(known))
        return fact.observation.evidence[0].effective_at

    def _applicable(self, fact: Fact) -> bool:
        return not _later(self._time(fact), self.anchor_time)

    def _same_encounter(self, left: IngestedDocument, right: IngestedDocument) -> bool:
        first, second = left.metadata.encounter_id, right.metadata.encounter_id
        if first is not None and second is not None:
            return first == second
        return not self.policy.require_same_encounter

    def _explicit(self, candidate: Fact, previous: Fact) -> bool:
        if not candidate.supersedes:
            return False
        doc = self.documents[_document_id(previous)]
        quote = candidate.supersedes.quote.casefold()
        location = candidate.supersedes.location
        structured_marker = isinstance(location, JsonLocation) and location.pointer.endswith("/supersedes")
        textual_marker = (
            re.search(r"\b(?:supersedes|replaces)\b", quote)
            and not re.search(r"\b(?:not|never|may|might)\b", quote)
        )
        if not structured_marker and not textual_marker:
            return False
        if structured_marker:
            value = parse_json_value(candidate.supersedes.quote)
            if not isinstance(value, str):
                return False
            quote = value.casefold()
        time = self._time(previous)
        if _later(time, self._time(candidate)):
            return False
        identifiers = (doc.original_filename, doc.document_id, doc.content_hash)
        different_document = _document_id(candidate) != _document_id(previous)
        if candidate.category is Category.FUNCTION and structured_marker:
            # The structured value must identify a prior document, not merely mention it.
            return different_document and quote.strip() in {key.casefold() for key in identifiers}
        if different_document and any(
            re.search(rf"(?<![\w.-]){re.escape(key.casefold())}(?![\w-]|\.[\w])", quote)
            for key in identifiers
        ):
            return True
        if candidate.category is Category.FUNCTION or time is None or not _later(self._time(candidate), time):
            return False
        day = _calendar(time)
        return any(
            re.search(rf"(?<!\w){re.escape(value)}(?!\w)", quote) for value in (
                day.isoformat(), f"{day:%B} {day.day}".casefold(), f"{day:%b} {day.day}".casefold(),
            )
        )

    def _dominates(self, candidate: Fact, previous: Fact) -> bool:
        doc = self.documents[_document_id(candidate)]
        prior = self.documents[_document_id(previous)]
        if not self._same_encounter(doc, prior):
            return False
        if self.policy.require_finalized and doc.metadata.finalized is not True:
            return False
        authoritative = {
            Category.MEDICATIONS: self.policy.medication_authorities,
            Category.DIAGNOSES: self.policy.diagnosis_authorities,
            Category.FUNCTION: self.policy.functional_authorities,
        }.get(candidate.category, ())
        if candidate.category is Category.FUNCTION:
            return doc.metadata.document_type in authoritative and self._explicit(candidate, previous)
        if candidate.category not in (Category.MEDICATIONS, Category.DIAGNOSES):
            return False
        if self._explicit(candidate, previous):
            return doc.metadata.document_type in authoritative or (
                candidate.category is Category.DIAGNOSES
                and doc.metadata.document_type is DocumentType.PROGRESS_NOTE
            )
        return (
            doc.metadata.document_type in authoritative
            and _later(self._time(candidate), self._time(previous))
            and _document_id(candidate) != _document_id(previous)
        )

    @staticmethod
    def _same_product(left: Entity, right: Entity, cohort: list[Entity]) -> bool:
        for attr in ("formulation", "strength", "normalized_identifier"):
            first, second = left.values(attr), right.values(attr)
            if first and second and not (first & second):
                return False
            if (not first or not second) and len(frozenset.union(
                *(item.values(attr) for item in cohort)
            )) > 1:
                return False
        return True

    def _stale_instructions(self, facts: tuple[Fact, ...]) -> tuple[Fact, ...]:
        if not facts or facts[0].group != "medications" or facts[0].attribute not in _ACTIVE_INSTRUCTIONS:
            return ()
        blockers = []
        for previous in facts:
            entity = self.entities.get(self._entity_key(previous))
            if entity is None or len(names := entity.values("name")) != 1:
                continue
            cohort = self.medications[next(iter(names))]
            statuses = tuple(
                fact for member in cohort if self._same_product(entity, member, cohort)
                for fact in member.facts if fact.attribute == "status" and self._applicable(fact)
            )
            resolved = self._resolve(statuses)
            if (
                resolved.selected and resolved.selected.comparison in {"held", "discontinued"}
                and self._dominates(resolved.selected, previous)
                and not any(
                    self._dominates(previous, status) for status in statuses
                    if status.comparison in {"held", "discontinued"}
                )
            ):
                blockers.append(resolved.selected)
        return tuple(blockers)

    def _resolve(self, facts: tuple[Fact, ...]) -> Resolution:
        current = tuple(fact for fact in facts if self._applicable(fact))
        future = tuple(fact for fact in facts if not self._applicable(fact))
        unanimous = resolve_unanimous(current)
        if not current and future:
            return Resolution(
                evidence=evidence_for(future), ambiguous=True, reason="source_event_after_referral",
            )
        if not unanimous.ambiguous:
            return unanimous
        winners = [
            candidate for candidate in current if candidate.comparison is not None and all(
                previous.comparison == candidate.comparison or self._dominates(candidate, previous)
                for previous in current
            )
        ]
        if not winners or len({fact.comparison for fact in winners}) != 1:
            return unanimous
        excluded = tuple(fact for fact in current if fact.comparison != winners[0].comparison)
        references = list(evidence_for(tuple(winners)))
        for candidate in winners:
            if candidate.supersedes and candidate.supersedes not in references:
                references.append(candidate.supersedes)
        return Resolution(
            selected=winners[0], evidence=tuple(references), superseded=evidence_for(excluded),
        )

    def __call__(self, facts: tuple[Fact, ...]) -> Resolution:
        resolved = self._resolve(facts)
        if not resolved.selected:
            return resolved
        blockers = self._stale_instructions((resolved.selected,))
        if blockers:
            return Resolution(
                evidence=evidence_for(blockers), superseded=evidence_for(facts), ambiguous=True,
                reason="source_status_supersedes_instructions",
            )
        return resolved
