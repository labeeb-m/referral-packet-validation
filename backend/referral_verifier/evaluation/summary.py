"""Aggregate packet outcomes with explicit denominators and missing measurements."""

from collections import Counter, defaultdict
from decimal import Decimal
from statistics import median, quantiles


def ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def verification(rows: list[dict]) -> dict:
    tp = sum(row["strict_trigger"] and row["issue"] for row in rows)
    fp = sum(row["strict_trigger"] and not row["issue"] for row in rows)
    fn = sum(not row["strict_trigger"] and row["issue"] for row in rows)
    confusion = defaultdict(Counter)
    for row in rows:
        confusion[row["expected"]][row["predicted"]] += 1
    return {
        "claims": len(rows), "tp": tp, "fp": fp, "fn": fn,
        "precision": ratio(tp, tp + fp), "strict_recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "status_accuracy": ratio(sum(row["correct"] for row in rows), len(rows)),
        "status_correct": sum(row["correct"] for row in rows),
        "review_trigger_recall": ratio(sum(row["issue"] and row["review_trigger"] for row in rows), tp + fn),
        "uncertain": sum(row["predicted"] == "UNCERTAIN" for row in rows),
        "uncertainty_rate": ratio(sum(row["predicted"] == "UNCERTAIN" for row in rows), len(rows)),
        "uncertainty_recall": ratio(
            confusion["UNCERTAIN"]["UNCERTAIN"], sum(confusion["UNCERTAIN"].values())
        ),
        "verification_coverage": ratio(sum(row["predicted"] != "NO_FINDING" for row in rows), len(rows)),
        "decisive_coverage": ratio(sum(row["predicted"] not in (
            "NO_FINDING", "UNCERTAIN", "AMBIGUOUS_OUTPUT"
        ) for row in rows), len(rows)),
        "false_alarms": sum(row["false_alarm"] for row in rows),
        "confusion_matrix": {expected: dict(actual) for expected, actual in confusion.items() if actual},
    }


def _by(rows: list[dict], key: str) -> dict:
    categories = defaultdict(list)
    for row in rows:
        categories[row[key]].append(row)
    return {name: verification(items) for name, items in sorted(categories.items())}


def _totals(items: list[dict], key: str) -> Counter:
    totals = Counter()
    for item in items:
        totals.update(item[key])
    return totals


def _workload(items: list[dict]) -> dict:
    measured = _totals(items, "workload")
    expected_counts = ("review_fields", "unjudged_review_fields", "unsupported_corrections",
                       "unjudged_corrections", "unresolved_source_conflicts", "duplicate_predictions")
    return {
        **measured,
        **{key: measured[key] for key in expected_counts},
        "review_fields_per_packet": ratio(measured["review_fields"], len(items)),
        "review_valid_evidence_rate": ratio(measured["review_with_valid_evidence"], measured["review_fields"]),
        "judged_review_gold_support_rate": ratio(measured["review_with_gold_support"], measured["review_judged"]),
    }


def _extraction(items: list[dict]) -> dict:
    counts = _totals(items, "extraction")
    tp, fp, fn = (counts[key] for key in ("tp", "fp", "fn"))
    return {
        **counts, "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "exact_value_accuracy_on_extracted": ratio(counts["exact"], tp),
        "normalized_value_accuracy_on_extracted": ratio(counts["normalized"], tp),
        "normalized_value_accuracy_all_expected": ratio(counts["normalized"], counts["expected"]),
        "evidence_attribution_on_extracted": ratio(counts["evidence"], tp),
        "document_extraction_failure_rate": ratio(counts["failed_documents"], counts["labeled_documents"]),
        "field_extraction_coverage": ratio(tp, counts["expected"]),
    }


def _performance(items: list[dict]) -> dict:
    latencies = [item["elapsed_ms"] for item in items]
    completed = [item for item in items if item["run_status"] != "FAILED"]
    costs = [Decimal(item["cost"]) for item in completed if item["cost"] is not None]
    known_cost = len(costs) == len(items) and bool(items)
    count = _totals(items, "performance")
    statuses = Counter(item["run_status"] for item in items)
    return {
        "packets": len(items), "status_counts": dict(statuses),
        "processing_failure_rate": ratio(statuses["FAILED"], len(items)),
        "incomplete_processing_rate": ratio(statuses["FAILED"] + statuses["PARTIAL"], len(items)),
        "median_ms": median(latencies) if latencies else None,
        "p95_ms": quantiles(latencies, n=100, method="inclusive")[94] if len(latencies) >= 20 else None,
        "startup_sample_ms": next((item["elapsed_ms"] for item in items if item["startup_sample"]), None),
        "input_tokens_reported": count["input_tokens"], "output_tokens_reported": count["output_tokens"],
        "token_usage_complete": all(item["usage_complete"] for item in items),
        "llm_requests": count["llm_requests"],
        "estimated_api_cost_usd": str(sum(costs)) if known_cost else None,
        "cost_per_packet_usd": str(sum(costs) / len(items)) if known_cost else None,
        "deterministic_extraction_fraction": ratio(count["deterministic_extractions"], count["extractions"]),
        "deterministic_verification_fraction": ratio(count["deterministic_verifications"], count["verifications"]),
        "characters_processed_fraction": ratio(count["processed_characters"], count["available_characters"]),
        "compared_characters": count["compared_characters"],
        "original_characters_compared": count["original_characters_compared"],
    }


def summarize(items: list[dict], rows: list[dict]) -> dict:
    clean = [item for item in items if not item["corrupted"]]
    corrupt = [item for item in items if item["corrupted"]]
    correct = verification(rows)
    correct.update({
        "clean_packets": len(clean), "corrupted_packets": len(corrupt),
        "clean_packet_strict_false_alarm_rate": ratio(sum(item["clean_strict_alarm"] for item in clean), len(clean)),
        "clean_packet_review_false_alarm_rate": ratio(sum(item["clean_review_alarm"] for item in clean), len(clean)),
        "corrupted_packets_with_no_review_trigger_rate": ratio(
            sum(not item["any_review"] and item["run_status"] != "FAILED" for item in corrupt), len(corrupt)
        ),
        "corrupted_packets_with_no_issue_trigger_rate": ratio(
            sum(not item["issue_review"] for item in corrupt), len(corrupt)
        ),
    })
    return {
        "verification": correct, "extraction": _extraction(items), "workload": _workload(items),
        "performance": _performance(items), "by_field_category": _by(rows, "field_category"),
        "by_error_category": _by(rows, "error_category"),
        "failure_analysis": dict(Counter(row["failure_stage"] for row in rows if row["failure_stage"])),
    }


def percent(value: float | None) -> str:
    return "Unavailable" if value is None else f"{value:.1%}"


def _time(value: float | None) -> str:
    return "Unavailable" if value is None else f"{value:.1f}"


def markdown(summary: dict) -> str:
    lines = [
        "# Verification benchmark", "",
        f"Dataset {summary['dataset']['version']} ({summary['dataset']['sha256']}).",
        f"Partition {summary['partition']}. First-pass selection {summary['selected']['patients']} patients, "
        f"{summary['selected']['packets']} packets, {summary['selected']['claims']} labeled claims.",
        "", "## First pass", "",
        "| Architecture | Packets | Precision | Strict recall | F1 | Review recall | Status accuracy | Median ms | P95 ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, result in summary["modes"].items():
        metric = result.get("first_pass")
        if metric is None:
            lines.append(f"| {mode} | Unavailable | - | - | - | - | - | - | - |")
            continue
        v, p = metric["verification"], metric["performance"]
        cells = [str(p["packets"]), *(percent(v[key]) for key in (
            "precision", "strict_recall", "f1", "review_trigger_recall", "status_accuracy"
        )), _time(p["median_ms"]), _time(p["p95_ms"])]
        lines.append("| " + " | ".join([mode, *cells]) + " |")
    lines.extend(["", "## Extraction and workload", "",
                  "| Architecture | Field F1 | Normalized value accuracy on extracted | Review fields | Known false alarms | Gold-supported review evidence | LLM requests |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for mode, result in summary["modes"].items():
        if (metric := result.get("first_pass")) is None:
            continue
        e, w, v, p = (metric[key] for key in ("extraction", "workload", "verification", "performance"))
        row = (mode, percent(e["f1"]), percent(e["normalized_value_accuracy_on_extracted"]),
               str(w["review_fields"]), str(v["false_alarms"]),
               percent(w["judged_review_gold_support_rate"]), str(p["llm_requests"]))
        lines.append("| " + " | ".join(row) + " |")
    for mode, result in summary["modes"].items():
        if result.get("unavailable_reason"):
            lines.append(f"\n- {mode} unavailable. {result['unavailable_reason']}")
    lines.extend(["", "Per-category, status, usage, cost, and repeat-pass results are in summary.json. "
                  "The CSV and JSONL exports retain individual outcomes and the frozen protocol."])
    return "\n".join(lines) + "\n"
