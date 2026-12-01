import json

import pytest

from referral_verifier.evaluation.dataset import generate, inputs_for, labels_for, selections
from referral_verifier.evaluation.evidence_probe import run_probe
from referral_verifier.evaluation.observations import field_key, normalized
from referral_verifier.evaluation.runner import main
from referral_verifier.evaluation.summary import verification


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    path = tmp_path_factory.mktemp("synthetic-corpus")
    report = generate(path)
    return path, report


def test_partitions_are_disjoint_and_dataset_reproduces(dataset):
    root, report = dataset
    assert generate(root) == report
    selected = selections(root)
    development = {item.case_id for item in selected if item.partition == "development"}
    heldout = {item.case_id for item in selected if item.partition == "heldout"}
    assert len(development) == 8 and len(heldout) == 16 and not development & heldout
    assert len(selected) == 120 and report["counts"]["all"]["unique_packet_contents"] >= 100
    assert report["counts"]["all"]["source_documents"] == 127


@pytest.mark.parametrize(("case_id", "packet_id", "field", "expected"), [
    ("eval-001", "03", "patient_identity.medical_record_number", "CONTRADICTED"),
    ("eval-011", "04", "diagnoses[pneumonia].context", "CONTRADICTED"),
    ("eval-014", "03", "functional_status.people_required_for_assistance", "UNCERTAIN"),
    ("eval-019", "02", "medications[acetaminophen].prescribed_dose", "MATCHED"),
    ("eval-024", "04", "patient_identity.age_reference_date", "NOT_APPLICABLE"),
])
def test_manual_frozen_examples_have_exact_declared_quotes(dataset, case_id, packet_id, field, expected):
    root, _ = dataset
    selected = next(item for item in selections(root) if (item.case_id, item.packet_id) == (case_id, packet_id))
    case = inputs_for(root, selected)
    docs = {item.original_filename: item for item in (*case.source_records, case.referral_packet)}
    truth = labels_for(root, selected)
    label = next(item for item in truth["claims"] if item["field"] == field)
    assert label["expected_status"] == expected
    for item in (*label["source_evidence"], *label["packet_evidence"]):
        page = docs[item["document"]].pages[item["page"] - 1]
        assert page.text[item["start"]:item["end"]] == item["quote"]


def test_unknown_outputs_are_review_triggers_and_not_strict_detections():
    rows = [
        {"expected": "CONTRADICTED", "predicted": "UNCERTAIN", "correct": False,
         "strict_trigger": False, "issue": True, "review_trigger": True, "false_alarm": False},
        {"expected": "MATCHED", "predicted": "UNCERTAIN", "correct": False,
         "strict_trigger": False, "issue": False, "review_trigger": True, "false_alarm": True},
    ]
    result = verification(rows)
    assert result["strict_recall"] == 0
    assert result["review_trigger_recall"] == 1
    assert result["status_accuracy"] == result["decisive_coverage"] == 0
    assert result["precision"] is None and result["fn"] == result["false_alarms"] == 1


def test_frozen_aliases_and_unit_equivalence():
    assert field_key("medications[APAP].name") == "medications[acetaminophen]"
    assert normalized("medications[a].prescribed_dose", {"amount": "0.5", "unit": "g"}) == normalized(
        "medications[a].prescribed_dose", {"amount": 500, "unit": "mg"}
    )
    assert normalized("medications[a].prescribed_dose", "500 mL") != normalized(
        "medications[a].prescribed_dose", "500 mg"
    )


def test_runner_retains_first_and_repeat_passes_and_marks_unavailable_modes(dataset, tmp_path):
    root, _ = dataset
    output = tmp_path / "experiment"
    assert main(["run", "--dataset", str(root), "--case", "eval-009", "--limit", "1",
                 "--repeat-first", "1", "--output", str(output)]) == 0
    summary = json.loads((output / "summary.json").read_bytes())
    assert summary["selected"]["patients"] == summary["selected"]["packets"] == 1
    assert "unavailable_reason" in summary["modes"]["v1"]
    assert summary["modes"]["rules"]["first_pass"]["performance"]["llm_requests"] == 0
    assert summary["modes"]["rules"]["repeat_variability"]["changed_statuses"] == 0
    raw = [json.loads(line) for line in (output / "predictions.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {item["pass"] for item in raw} == {"first_pass", "warm_repeat"}
    assert all(item["observations"] and "expected_status" not in item["run"] for item in raw)
    assert (output / "claims.csv").is_file() and (output / "protocol.json").is_file()


def test_isolated_citation_probe_rejects_fabricated_evidence(dataset):
    root, _ = dataset
    result = run_probe(inputs_for(root, selections(root)[0]))
    assert result["false_acceptances_with_validation"] == 0
    assert result["false_acceptances_without_validation"] == 4
