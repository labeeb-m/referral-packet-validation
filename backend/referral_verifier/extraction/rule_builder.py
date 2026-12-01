"""Build canonical rule observations with exact locations."""

from ..schemas.documents import IngestedDocument
from ..schemas.evidence import ExtractionMethod, ValueState
from ..verification.evidence import EvidenceCitation
from .facts import Category, DocumentFacts, Fact, FactDraft, category_for, needed_categories, raw_json
from .facts import validated_fact


def citation(quote: str, *, page: int = 1, start: int | None = None,
             pointer: str | None = None) -> EvidenceCitation:
    return EvidenceCitation(
        document="D", page=page, quote=quote, start=start, json_pointer=pointer,
        raw_value=None, normalized_value=None, qualifiers=(),
    )


class RuleBuilder:
    def __init__(self, document: IngestedDocument, method: ExtractionMethod) -> None:
        self.document = document
        self.method = method
        self.facts: list[Fact] = []
        self.seen: set[Category] = set()
        self.unresolved: set[Category] = set()

    def add(
        self, field: str, value: object, reference: EvidenceCitation, *,
        entity: str | None = None, unit: str | None = None,
        state: ValueState = ValueState.DOCUMENTED, supersedes: EvidenceCitation | None = None,
    ) -> None:
        category = category_for(field)
        self.seen.add(category)
        row = FactDraft(
            field=field, entity=entity, state=state, value_json=raw_json(value), unit=unit,
            evidence=(reference,), supersedes=supersedes,
        )
        try:
            fact, valid = validated_fact(row, self.document, alias="D", method=self.method)
        except (ValueError, KeyError, TypeError, ArithmeticError, RecursionError):
            valid = False
        else:
            self.facts.append(fact)
        if not valid or state is ValueState.EXTRACTION_FAILED:
            self.unresolved.add(category)

    def finish(self) -> DocumentFacts:
        seen = frozenset(self.seen)
        return DocumentFacts(
            document=self.document, facts=tuple(self.facts),
            assessed=seen - self.unresolved, methods=frozenset({self.method}),
            warnings=tuple(f"rules:unresolved_{item.value}" for item in sorted(self.unresolved)),
            scope=needed_categories(self.document) | seen | self.unresolved,
            method_categories=((self.method, seen - self.unresolved),),
        )
