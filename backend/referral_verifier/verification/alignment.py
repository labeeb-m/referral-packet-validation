"""Align collection entries by supported clinical identity before comparison."""

import re
from collections import defaultdict
from dataclasses import dataclass

from ..extraction.facts import ENTITY_NAMES, DocumentFacts, Fact


@dataclass(frozen=True, slots=True)
class Entity:
    group: str
    facts: tuple[Fact, ...]

    def values(self, attribute: str) -> frozenset:
        return frozenset(
            fact.comparison for fact in self.facts
            if fact.attribute == attribute and fact.comparison is not None
        )


@dataclass(frozen=True, slots=True)
class AlignedField:
    path: str
    field: str
    source: tuple[Fact, ...]
    packet: tuple[Fact, ...]
    identity_uncertain: bool = False


def entity_slug(value: object) -> str:
    return re.sub(r"[^\w]+", "_", str(value).casefold()).strip("_") or "unknown"


def _partition(inputs: tuple[DocumentFacts, ...]):
    scalars = defaultdict(list)
    entities = defaultdict(list)
    for document in inputs:
        grouped = defaultdict(list)
        for fact in document.facts:
            if fact.entity is None:
                scalars[fact.field].append(fact)
            else:
                grouped[fact.group, fact.entity].append(fact)
        for (group, _), facts in grouped.items():
            entity = Entity(group, tuple(facts))
            key = entity.values(ENTITY_NAMES[group])
            entities[group, next(iter(key)) if len(key) == 1 else None].append(entity)
    return scalars, entities


def _identity_uncertain(source: list[Entity], packet: list[Entity]) -> bool:
    if not (source and packet):
        return False
    coded_source = frozenset.union(*(item.values("normalized_identifier") for item in source))
    coded_packet = frozenset.union(*(item.values("normalized_identifier") for item in packet))
    if coded_source and coded_packet:
        return len(coded_source) != 1 or coded_source != coded_packet

    # Equal names alone suggest a candidate. Product form or documented instruction
    # context is also required, especially for two entries in the same document.
    source_forms = frozenset.union(*(item.values("formulation") for item in source))
    packet_forms = frozenset.union(*(item.values("formulation") for item in packet))
    source_strengths = frozenset.union(*(item.values("strength") for item in source))
    packet_strengths = frozenset.union(*(item.values("strength") for item in packet))
    if source_strengths and packet_strengths and not (source_strengths & packet_strengths):
        return True
    if source_forms and packet_forms:
        return len(source_forms) != 1 or source_forms != packet_forms
    source_routes = frozenset.union(*(item.values("route") for item in source))
    packet_routes = frozenset.union(*(item.values("route") for item in packet))
    return len(source_routes) != 1 or source_routes != packet_routes


def _by_attribute(items: list[Entity]) -> dict[str, list[Fact]]:
    output = defaultdict(list)
    for item in items:
        for fact in item.facts:
            output[fact.attribute].append(fact)
    return output


def _medications_by_occurrence(items: list[Entity]) -> dict:
    """Record products separately when distinct entries coexist in a document."""
    result = defaultdict(list)
    for entity in items:
        ref = entity.facts[0].observation.evidence[0]
        result[ref.document_id, ref.method].append(entity)
    return result


def _signature(entity: Entity) -> tuple | None:
    def only(key: str):
        values = entity.values(key)
        return next(iter(values)) if len(values) == 1 else None

    identifier = only("normalized_identifier")
    if identifier is not None:
        return ("code", identifier)
    form, strength = only("formulation"), only("strength")
    return ("product", form, strength) if form is not None and strength is not None else None


def _slots(source: list[Entity], packet: list[Entity]):
    simultaneous = any(
        len({_signature(entity) for entity in group}) > 1
        or (len(group) > 1 and any(_signature(entity) is None for entity in group))
        for role in (source, packet) for group in _medications_by_occurrence(role).values()
    )
    if not simultaneous:
        yield "", source, packet, _identity_uncertain(source, packet)
        return
    index = defaultdict(lambda: ([], []))
    for side, members in enumerate((source, packet)):
        for member in members:
            index[_signature(member)][side].append(member)
    for key, (left, right) in sorted(index.items(), key=lambda entry: str(entry[0])):
        key_parts = "-".join(entity_slug(part) for part in key[1:]) if key else "unspecified-product"
        yield f":{key_parts}", left, right, not left or not right


def _medication_duplicates(items: list[Entity]) -> tuple[Fact, ...]:
    repeated = []
    for entries in _medications_by_occurrence(items).values():
        regimens = defaultdict(list)
        for entity in entries:
            signature = _signature(entity)
            if signature is None or not (entity.values("frequency") or entity.values("prescribed_dose")):
                continue
            values = frozenset((fact.attribute, fact.comparison) for fact in entity.facts)
            if any(value is None for _, value in values) or len(values) != len({key for key, _ in values}):
                continue
            # Keep differing instructions or timing in the original text distinct.
            quotes = frozenset(
                (fact.attribute, ref.quote) for fact in entity.facts for ref in fact.observation.evidence
            )
            regimens[signature, values, quotes].append(entity)
        for copies in regimens.values():
            distinct = {}
            for copy in copies:
                for fact in copy.facts:
                    if fact.attribute == "name":
                        name = fact.observation.evidence[0]
                        distinct.setdefault(name.location, fact)
            if len(distinct) > 1:
                repeated.extend(distinct.values())
    return tuple(repeated)


def align_fields(
    sources: tuple[DocumentFacts, ...], packet: tuple[DocumentFacts, ...]
) -> tuple[AlignedField, ...]:
    source_scalars, source_entities = _partition(sources)
    packet_scalars, packet_entities = _partition(packet)
    fields = [
        AlignedField(key, key, tuple(source_scalars[key]), tuple(packet_scalars[key]))
        for key in sorted(source_scalars.keys() | packet_scalars.keys())
    ]
    group_keys = sorted(source_entities.keys() | packet_entities.keys(), key=lambda key: (key[0], str(key[1])))
    for group, key in group_keys:
        source = source_entities[group, key]
        target = packet_entities[group, key]
        slots = _slots(source, target) if group == "medications" else [("", source, target, False)]
        for suffix, left, right, uncertain in slots:
            path = f"{group}[{entity_slug(key)}{suffix}]"
            source_attributes, packet_attributes = _by_attribute(left), _by_attribute(right)
            identity = ENTITY_NAMES[group]
            lhs = tuple(source_attributes[identity])
            rhs = tuple(packet_attributes[identity])
            if group == "medications" and key is not None and (duplicates := _medication_duplicates(right)):
                fields.append(AlignedField(f"{path}.duplicate", "medications.name", (), duplicates))
            if uncertain or key is None:
                fields.append(AlignedField(
                    path, f"{group}.{identity}",
                    tuple(fact for entity in left for fact in entity.facts),
                    tuple(fact for entity in right for fact in entity.facts),
                    identity_uncertain=True,
                ))
                continue
            if not (left and right) and group != "clinical_summary":
                fields.append(AlignedField(path, f"{group}.{identity}", lhs, rhs))
                continue
            for attribute in sorted(source_attributes.keys() | packet_attributes.keys()):
                if attribute in {"dose_unit", "effective_at"}:
                    continue
                fields.append(AlignedField(
                    f"{path}.{attribute}", f"{group}.{attribute}",
                    tuple(source_attributes[attribute]), tuple(packet_attributes[attribute]),
                ))
    return tuple(fields)
