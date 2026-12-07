"""Deterministic findings for canonical, aligned clinical observations."""

from collections.abc import Callable
from dataclasses import dataclass

from ..extraction.facts import Category, DocumentFacts, Fact, category_for
from ..schemas.completeness import CompletenessProfile, Requirement
from ..schemas.evidence import FieldEvidence, ValueState
from ..schemas.verification import FindingStatus as Status
from ..schemas.verification import VerificationMethod
from .alignment import AlignedField, align_fields


NARRATIVE = frozenset({
    "functional_status.mobility", "functional_status.activities_of_daily_living",
    "functional_status.qualifiers_and_limitations", "clinical_summary.statement",
    "care_requirements.nursing", "care_requirements.therapy",
    "care_requirements.medical_equipment", "care_requirements.other",
})
QUANTITIES = frozenset({"prescribed_dose", "administered_dose", "strength"})
OPTIONAL = frozenset({
    "age_years", "age_reference_date", "code", "normalized_identifier",
    "formulation", "strength", "administered_dose", "clinical_status",
})


@dataclass(frozen=True, slots=True)
class Resolution:
    selected: Fact | None = None
    evidence: tuple[FieldEvidence, ...] = ()
    ambiguous: bool = False
    superseded: tuple[FieldEvidence, ...] = ()
    reason: str | None = None


def evidence_for(facts: tuple[Fact, ...]) -> tuple[FieldEvidence, ...]:
    refs = {}
    for fact in facts:
        for evidence in fact.observation.evidence:
            refs.setdefault((evidence.document_id, evidence.location, evidence.method), evidence)
    return tuple(refs.values())


def resolve_unanimous(facts: tuple[Fact, ...]) -> Resolution:
    evidence = evidence_for(facts)
    if not facts:
        return Resolution()
    unknown = [fact for fact in facts if fact.comparison is None]
    known = [fact for fact in facts if fact.comparison is not None]
    conflict = len({fact.comparison for fact in known}) > 1
    if conflict or (unknown and not known) or any(
        fact.observation.state in {ValueState.UNKNOWN, ValueState.EXTRACTION_FAILED}
        for fact in unknown
    ):
        return Resolution(evidence=evidence, ambiguous=True)
    return Resolution(known[0] if known else None, evidence)


Resolver = Callable[[tuple[Fact, ...]], Resolution]


@dataclass(frozen=True, slots=True)
class Outcome:
    field: AlignedField
    status: Status
    reason: str
    explanation: str
    source: Resolution = Resolution()
    packet: Resolution = Resolution()
    scope_complete: bool = False
    semantic_candidate: bool = False
    method: VerificationMethod = VerificationMethod.DETERMINISTIC


def complete_scope(inputs: tuple[DocumentFacts, ...], category: Category) -> bool:
    relevant = tuple(doc for doc in inputs if category in doc.scope)
    return bool(relevant) and all(
        category in doc.assessed and not doc.document.pages_without_text for doc in relevant
    )


def _compare_field(
    field: AlignedField,
    source: Resolution,
    packet: Resolution,
    coverage: bool,
    required: bool,
) -> Outcome:
    def result(status: Status, reason: str, message: str, *, semantic: bool = False):
        return Outcome(field, status, reason, message, source, packet, coverage, semantic)

    if field.field == "medications.name" and field.path.endswith(".duplicate"):
        return result(Status.CONTRADICTED, "duplicate_packet_medication_entry",
                      "The packet repeats the same documented medication product and instructions.")
    if field.identity_uncertain:
        return result(Status.UNCERTAIN, "ambiguous_entity_identity",
                      "Product or entity identity could not be established. Review the competing entries.")
    if source.ambiguous or packet.ambiguous:
        if source.reason == "source_status_supersedes_instructions":
            return result(Status.UNCERTAIN, source.reason,
                          "An applicable source order held or discontinued this medication. Review the earlier instructions.")
        can_adjudicate = (
            field.field in NARRATIVE or field.field in {"diagnoses.context", "diagnoses.subject"}
        ) and not source.reason and all(
            len({fact.comparison for fact in entries if fact.comparison is not None}) < 2
            for entries in (field.source, field.packet)
        )
        return result(Status.UNCERTAIN, source.reason or "conflicting_or_unresolved_values",
                      "A role contains conflicting or unresolved observations. Review the cited records.",
                      semantic=can_adjudicate)
    if source.selected and packet.selected:
        lhs, rhs = source.selected.comparison, packet.selected.comparison
        if lhs == rhs:
            return result(Status.MATCHED, "equivalent_documented_values",
                          "The documented values agree after normalization.")
        if field.field in NARRATIVE:
            return result(Status.UNCERTAIN, "narrative_context_requires_review",
                          "The wording differs and requires contextual comparison.", semantic=True)
        if field.field.rsplit(".", 1)[-1] in QUANTITIES and (
            isinstance(lhs, tuple) and isinstance(rhs, tuple) and lhs[0] != rhs[0]
        ):
            return result(Status.UNCERTAIN, "incompatible_measurement_units",
                          "The measurements use different dimensions and require review.")
        if source.superseded:
            return result(Status.CONTRADICTED, "superseded_source_value",
                          "The applicable source differs from the packet. Earlier source evidence is retained.")
        return result(Status.CONTRADICTED, "different_documented_values",
                      "The applicable source and packet document different values.")

    if (source.selected or packet.selected) and field.field in NARRATIVE:
        return result(Status.UNCERTAIN, "narrative_alignment_requires_review",
                      "The available wording requires contextual alignment.", semantic=True)

    if source.selected and packet.selected is None:
        if not coverage:
            return result(Status.UNCERTAIN, "insufficient_packet_or_source_coverage",
                          "Available coverage cannot establish that this source fact is absent from the packet.",
                          semantic=field.field in NARRATIVE)
        return result(Status.MISSING, "source_value_omitted", "The packet omits a documented source value.",
                      semantic=field.field in NARRATIVE)
    if packet.selected and source.selected is None:
        if not coverage:
            return result(Status.UNCERTAIN, "insufficient_packet_or_source_coverage",
                          "Available coverage cannot establish source support for this packet statement.",
                          semantic=field.field in NARRATIVE)
        return result(Status.UNSUPPORTED, "packet_value_unsupported",
                      "The assessed source scope does not support the packet statement.",
                      semantic=field.field in NARRATIVE)
    if required and coverage:
        return result(Status.MISSING, "required_field_not_documented",
                      "The prototype profile requires this field. The assessed inputs omit it.")
    return result(Status.UNCERTAIN, "source_and_packet_values_unavailable",
                  "Verify the field with the source records and the referral packet.")


def compare_documents(
    sources: tuple[DocumentFacts, ...],
    packet: tuple[DocumentFacts, ...],
    profile: CompletenessProfile,
    *,
    source_resolver: Resolver = resolve_unanimous,
) -> tuple[Outcome, ...]:
    results = []
    rules = {rule.field_path: rule for rule in profile.rules}
    scoped = {
        category: complete_scope(sources, category) and complete_scope(packet, category)
        for category in Category
    }
    aligned = align_fields(sources, packet)
    observed = {item.path for item in aligned}
    explicit_source_absence = Resolution()
    explicit_packet_absence = Resolution()
    absence_field = next((item for item in aligned if item.path == "allergies.no_known_allergies"), None)
    if absence_field is not None:
        explicit_source_absence = source_resolver(absence_field.source)
        explicit_packet_absence = resolve_unanimous(absence_field.packet)
    source_allergies = tuple(
        fact for item in aligned if item.field == "allergies.entries.allergen"
        if (resolved := source_resolver(item.source)).reason != "source_event_after_referral"
        for fact in item.source
        if fact.observation.state is ValueState.DOCUMENTED and fact.observation.evidence[0] in resolved.evidence
    )
    packet_allergies = tuple(
        fact for item in aligned if item.field == "allergies.entries.allergen"
        for fact in item.packet if fact.observation.state is ValueState.DOCUMENTED
    )
    def conflict_evidence(
        absence: Resolution, absence_facts: tuple[Fact, ...], entries: tuple[Fact, ...],
    ) -> tuple[FieldEvidence, ...]:
        if entries and absence.reason != "source_event_after_referral" and any(
            fact.comparison is True and fact.observation.evidence[0] in absence.evidence for fact in absence_facts
        ):
            return evidence_for(entries)
        return ()

    source_conflict = conflict_evidence(
        explicit_source_absence, absence_field.source, source_allergies,
    ) if absence_field else ()
    packet_conflict = conflict_evidence(
        explicit_packet_absence, absence_field.packet, packet_allergies,
    ) if absence_field else ()
    for field in aligned:
        category = category_for(field.field)
        attribute = field.field.rsplit(".", 1)[-1]
        is_optional = attribute in OPTIONAL
        if is_optional and not field.identity_uncertain and not (field.source and field.packet):
            continue
        source = source_resolver(field.source)
        target = resolve_unanimous(field.packet)
        if field.path == "allergies.no_known_allergies" and (source_conflict or packet_conflict):
            results.append(Outcome(
                field, Status.UNCERTAIN, "conflicting_allergy_documentation",
                "The records for one role document allergies and also explicitly state there are no known allergies.",
                Resolution(evidence=source.evidence + source_conflict, ambiguous=bool(source_conflict)),
                Resolution(evidence=target.evidence + packet_conflict, ambiguous=bool(packet_conflict)),
                scoped[category],
            ))
            continue
        if field.path == "allergies.no_known_allergies" and (
            (source.selected and source.selected.comparison is True and packet_allergies)
            or (target.selected and target.selected.comparison is True and source_allergies)
        ):
            # The entries produce the direct contradiction with the explicit absence.
            continue
        if field.field == "allergies.entries.allergen":
            if not field.source:
                if source_conflict:
                    source = Resolution(evidence=explicit_source_absence.evidence + source_conflict, ambiguous=True)
                elif explicit_source_absence.selected and explicit_source_absence.selected.comparison is True:
                    source = explicit_source_absence
            if not field.packet:
                if packet_conflict:
                    target = Resolution(evidence=explicit_packet_absence.evidence + packet_conflict, ambiguous=True)
                elif explicit_packet_absence.selected and explicit_packet_absence.selected.comparison is True:
                    target = explicit_packet_absence
        if (rule := rules.get(field.path)) and rule.requirement is Requirement.NOT_APPLICABLE:
            result = Outcome(field, Status.NOT_APPLICABLE, "outside_completeness_profile", rule.rationale,
                             source, target, scoped[category])
        else:
            result = _compare_field(field, source, target, scoped[category], False)
        results.append(result)

    def occurrence(fact: Fact) -> tuple:
        ref = fact.observation.evidence[0]
        return ref.document_id, ref.method, fact.entity

    # Medication dose can be required even when the packet lists an unaligned entity.
    packet_doses = {
        occurrence(fact) for item in packet for fact in item.facts
        if fact.field == "medications.prescribed_dose"
    }
    medication_roots = {
        item.path.removesuffix(".name") for item in aligned
        if item.field == "medications.name" and item.packet and not item.identity_uncertain
        and all(occurrence(fact) not in packet_doses for fact in item.packet)
    }
    for rule in profile.rules:
        if rule.field_path in observed:
            continue
        if rule.requirement is Requirement.NOT_APPLICABLE:
            results.append(Outcome(
                AlignedField(rule.field_path, rule.field_path, (), ()), Status.NOT_APPLICABLE,
                "outside_completeness_profile", rule.rationale,
            ))
        elif rule.requirement is Requirement.REQUIRED:
            category = category_for(rule.field_path)
            field = AlignedField(rule.field_path, rule.field_path, (), ())
            if rule.field_path == "allergies":
                if not source_allergies and explicit_source_absence.selected is None:
                    results.append(Outcome(
                        field, Status.UNCERTAIN, "source_allergy_information_unavailable",
                        "Reliable allergy documentation was not established. Review the source records.",
                        explicit_source_absence, explicit_packet_absence, scoped[category],
                    ))
                continue
            results.append(_compare_field(field, Resolution(), Resolution(), scoped[category], True))
        elif rule.required_when == "relevant_medication_listed":
            for root in sorted(medication_roots):
                path = root + ".prescribed_dose"
                if path not in observed:
                    field = AlignedField(path, "medications.prescribed_dose", (), ())
                    results.append(_compare_field(field, Resolution(), Resolution(), scoped[Category.MEDICATIONS], True))
        elif rule.required_when == "discharge_date_finalized":
            if any(
                fact.field == "hospitalization.discharge_or_transfer_status"
                and fact.comparison in {"discharged", "transferred", "finalized"}
                for document in sources + packet for fact in document.facts
            ):
                field = AlignedField(rule.field_path, rule.field_path, (), ())
                results.append(_compare_field(field, Resolution(), Resolution(), scoped[Category.ENCOUNTER], True))
    return tuple(results)
