"""Score frozen claim identities and exact evidence independently of model judgments."""

import json
from collections import Counter, defaultdict

from ..ingestion.evidence import verify_evidence
from ..schemas.evidence import JsonLocation
from .observations import field_key, normalized, unique


STRICT = {"CONTRADICTED", "MISSING", "UNSUPPORTED"}
REVIEW = STRICT | {"UNCERTAIN"}


def _location(ref):
    return ref.location.span if isinstance(ref.location, JsonLocation) else ref.location


def quote_valid(documents: dict, ref) -> bool:
    try:
        verify_evidence(documents[ref.document_id], ref)
    except (KeyError, ValueError, ArithmeticError, RecursionError):
        return False
    return True


def evidence_overlap(documents: dict, refs, gold: list[dict], *, require_each_document: bool = False) -> bool:
    if not gold:
        return True
    hit = set()
    for ref in refs:
        location = _location(ref)
        if location is None or not quote_valid(documents, ref):
            continue
        name = documents[ref.document_id].original_filename
        if any(
            name == target["document"] and location.page_number == target["page"]
            and max(location.start, target["start"]) < min(location.end, target["end"])
            for target in gold
        ):
            hit.add(name)
    return bool(hit) and (not require_each_document or hit == {target["document"] for target in gold})


def score_extraction(observations, truth: list[dict], documents: dict) -> tuple[dict, dict]:
    gold = {(item["document"], field_key(item["field"])): item for item in truth}
    scope = {key[1] for key in gold}
    groups = defaultdict(list)
    for item in observations:
        if item.state in ("DOCUMENTED", "EXPLICIT_ABSENCE"):
            groups[item.document, item.field].append(item)
    predicted = {key for key in groups if key[1] in scope}
    expected = set(gold)
    pairs = expected & predicted
    comparable = {}
    evidence_correct = 0
    exact_correct = 0
    for key in pairs:
        target = gold[key]
        values = [item.raw for item in groups[key]]
        exact_correct += unique(values) == unique([target["value"]])
        wanted = normalized(key[1], target["value"])
        comparable[key] = wanted is not None and all(
            normalized(key[1], value) == wanted for value in values
        )
        evidence_correct += evidence_overlap(documents, [
            ref for item in groups[key] for ref in item.citations
        ], target["evidence"])
    return {
        "expected": len(expected), "predicted_in_scope": len(predicted),
        "tp": len(pairs), "fp": len(predicted - expected), "fn": len(expected - predicted),
        "unjudged": len(set(groups) - predicted), "exact": exact_correct,
        "normalized": sum(comparable.values()), "evidence": evidence_correct,
        "labeled_documents": len({doc for doc, _ in expected}),
        "failed_documents": len({doc for doc, _ in expected} - {doc for doc, _ in pairs}),
        "failed_observations": sum(item.state == "EXTRACTION_FAILED" for item in observations),
    }, comparable


def _refs(finding):
    return (*finding.source_evidence, *finding.packet_evidence, *finding.superseded_source_evidence)


def _detail(target: dict, found: list, normalized_pairs: dict, documents: dict) -> str:
    if any(not quote_valid(documents, ref) for item in found for ref in _refs(item)):
        return "invalid_evidence_attribution"
    category = target["category"]
    reasons = {item.reason_code for item in found}
    if "invalid_evidence_reference" in reasons:
        return "invalid_evidence_attribution"
    if "ambiguous_entity_identity" in reasons:
        return "entity_alignment"
    if "incompatible_measurement_units" in reasons and target["expected_status"] == "MATCHED":
        return "normalization"
    proof = target["source_evidence"] + target["packet_evidence"]
    keys = [(reference["document"], field_key(target["field"])) for reference in proof]
    # Duplicates are verification-level claims with no independent extraction row.
    if target["field"].endswith(".duplicate"):
        return "deterministic_comparison"
    observed = [normalized_pairs[key] for key in keys if key in normalized_pairs]
    if keys and not observed:
        return "missing_extraction"
    if False in observed:
        return "incorrect_extraction_or_normalization"
    if "coverage" in " ".join(reasons):
        return "incomplete_coverage"
    if "outdated" in category or category in {
        "discontinued_as_active", "conflicting_source_records", "contradictory_allergy_records",
    }:
        return "source_reconciliation"
    if not found and len(observed) < len(keys):
        return "missing_extraction"
    if any(item.method.value == "semantic" for item in found):
        return "semantic_interpretation"
    return "deterministic_comparison" if found else "unemitted_or_unaligned_claim"


def _correction_value(field: str, value: str):
    try:
        decoded = json.loads(value)
    except ValueError:
        decoded = value
    return normalized(field, decoded)


def score_packet(run, case, truth: dict, observations: list) -> tuple[dict, list[dict]]:
    documents = {
        doc.document_id: doc for doc in (*case.source_records, case.referral_packet)
    } if case is not None else {}
    extraction, comparable = score_extraction(observations, truth["extraction"], documents)
    reported = defaultdict(list)
    for finding in run.findings:
        reported[field_key(finding.field_path or finding.claim_id or "")].append(finding)
    counters = Counter()
    rows = []
    for target in truth["claims"]:
        key = field_key(target["field"])
        found = reported.pop(key, [])
        statuses = {item.status.value for item in found}
        actual = next(iter(statuses)) if len(statuses) == 1 else (
            "AMBIGUOUS_OUTPUT" if statuses else "NO_FINDING"
        )
        expected = target["expected_status"]
        correct = actual == expected or (target["allow_unemitted"] and not found)
        trigger = bool(statuses & REVIEW)
        strict = actual in STRICT
        issue = expected in STRICT
        refs_present = bool(found) and any(_refs(item) for item in found)
        valid = refs_present and all(quote_valid(documents, ref) for item in found for ref in _refs(item))
        supported = bool(valid and all(
            evidence_overlap(
                documents, side, target[f"{role}_evidence"],
                require_each_document=expected == "UNCERTAIN" and role == "source",
            )
            for role, side in (
                ("source", [ref for item in found for ref in item.source_evidence]),
                ("packet", [ref for item in found for ref in item.packet_evidence]),
            )
        ))
        for item in found:
            if item.suggested_correction is None and item.correction is None:
                continue
            if expected not in {"MISSING", "CONTRADICTED"} or not supported:
                counters["unsupported_corrections"] += 1
            elif item.correction and target["source_value"] is not None:
                replacement = _correction_value(key, item.correction.suggested_replacement)
                desired = normalized(key, target["source_value"])
                if replacement is None or desired is None or item.correction.suggested_replacement.startswith(("No evidence", "Family history")):
                    counters["unjudged_corrections"] += 1
                elif replacement != desired:
                    counters["unsupported_corrections"] += 1
            else:
                counters["unjudged_corrections"] += 1
        rows.append({
            "field": key, "field_category": key.split(".", 1)[0].split("[", 1)[0],
            "error_category": target["category"], "expected": expected, "predicted": actual,
            "correct": correct, "strict_trigger": strict, "review_trigger": trigger,
            "false_alarm": trigger and expected in {"MATCHED", "NOT_APPLICABLE"},
            "issue": issue, "evidence_valid": valid, "evidence_supported": supported,
            "source_value": target["source_value"], "packet_value": target["packet_value"],
            "reason_codes": sorted({item.reason_code for item in found}),
            "failure_stage": None if correct else _detail(target, found, comparable, documents),
        })
    unjudged = tuple(item for group in reported.values() for item in group)
    counters["unjudged_findings"] = len(unjudged)
    counters["unjudged_review_fields"] = sum(
        any(item.status.value in REVIEW for item in group) for group in reported.values()
    )
    counters["unjudged_corrections"] += sum(
        item.suggested_correction is not None or item.correction is not None for item in unjudged
    )
    grouped_review = [
        tuple(items) for items in _review_groups(run.findings).values()
    ]
    counters["review_fields"] = len(grouped_review)
    counters["review_with_valid_evidence"] = sum(
        any(_refs(item) for item in items)
        and all(quote_valid(documents, ref) for item in items for ref in _refs(item))
        for items in grouped_review
    )
    counters["review_with_gold_support"] = sum(row["review_trigger"] and row["evidence_supported"] for row in rows)
    counters["review_judged"] = sum(row["review_trigger"] for row in rows)
    counters["unresolved_source_conflicts"] = sum(
        row["predicted"] == "UNCERTAIN" and row["expected"] == "UNCERTAIN"
        and (("conflict" in row["error_category"]) or row["error_category"] == "contradictory_allergy_records")
        for row in rows
    )
    counters["duplicate_predictions"] = len(run.findings) - len({
        field_key(item.field_path or item.claim_id or "") for item in run.findings
    })
    return {"workload": dict(counters), "extraction": extraction}, rows


def _review_groups(findings) -> dict:
    groups = defaultdict(list)
    for item in findings:
        if item.status.value in REVIEW:
            groups[field_key(item.field_path or item.claim_id or "")].append(item)
    return groups
