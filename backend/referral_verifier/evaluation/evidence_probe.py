"""Controlled evidence ablation. Blind acceptance exists only inside this probe."""

from ..ingestion.evidence import make_evidence, verify_evidence
from ..schemas.evidence import ExtractionMethod, PageLocation


def run_probe(case) -> dict:
    document = case.source_records[0]
    page = next(item for item in document.pages if item.has_text)
    start = next(index for index, character in enumerate(page.text) if not character.isspace())
    end = min(len(page.text), start + 8)
    good = make_evidence(
        document, PageLocation(page_number=page.number, start=start, end=end),
        field_path="synthetic.evidence_probe", raw_value=None, method=ExtractionMethod.MANUAL,
    )
    candidates = [
        ("exact", good, True),
        ("wrong_quote", good.model_copy(update={"quote": "fabricated synthetic quote"}), False),
        ("wrong_offsets", good.model_copy(update={
            "location": PageLocation(page_number=page.number, start=len(page.text), end=len(page.text) + 1)
        }), False),
        ("unknown_document", good.model_copy(update={"document_id": "unmapped-synthetic"}), False),
        ("unknown_page", good.model_copy(update={
            "location": PageLocation(page_number=len(document.pages) + 1, start=start, end=end)
        }), False),
    ]
    rows = []
    for name, ref, expected in candidates:
        try:
            if ref.document_id != document.document_id:
                raise ValueError("document is absent from the input set")
            verify_evidence(document, ref)
            validated = True
        except ValueError:
            validated = False
        rows.append({"case": name, "expected_valid": expected, "validated_acceptance": validated,
                     "blind_acceptance": True})
    return {
        "scope": "Controlled citations with no model and no production verifier changes",
        "candidates": rows,
        "false_acceptances_with_validation": sum(row["validated_acceptance"] and not row["expected_valid"] for row in rows),
        "false_acceptances_without_validation": sum(row["blind_acceptance"] and not row["expected_valid"] for row in rows),
    }
