import json
from pathlib import Path

import pytest

from referral_verifier.ingestion import IngestionError
from referral_verifier.ingestion.fixtures import load_fixture_case
from referral_verifier.schemas.documents import DocumentFormat
from referral_verifier.schemas.verification import FindingStatus

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def selections():
    for path in sorted((FIXTURES / "expected").glob("*.json")):
        gold = json.loads(path.read_bytes())
        for packet_id, variant in gold["variants"].items():
            yield pytest.param(gold, packet_id, variant, id=f"{gold['case_id']}-{packet_id}")


@pytest.mark.parametrize("gold, packet_id, variant", list(selections()))
def test_fixture_variants_load_without_exposing_labels(gold, packet_id, variant):
    case_id = gold["case_id"]
    assert gold["synthetic"] is True
    assert variant["description"]
    for expected in variant["expected_findings"]:
        assert FindingStatus(expected["status"])
    if expected_error := variant.get("expected_ingestion_error"):
        with pytest.raises(IngestionError) as error:
            load_fixture_case(FIXTURES / "inputs", case_id, packet_id)
        assert error.value.code == expected_error
        return

    case = load_fixture_case(FIXTURES / "inputs", case_id, packet_id)
    assert case.case_id == case_id
    assert len(case.source_records) >= 2
    assert case.referral_packet.metadata.patient_id.startswith("SYN-P")
    payload = case.model_dump_json()
    assert "expected_findings" not in payload
    assert variant["description"] not in payload
    if case_id == "syn-002":
        therapy = next(doc for doc in case.source_records if doc.format is DocumentFormat.PDF)
        assert len(therapy.pages) == 2
        assert "gait belt" in therapy.pages[0].text


def test_fixture_loader_rejects_unknown_and_unsafe_selection():
    with pytest.raises(ValueError, match="unknown fixture"):
        load_fixture_case(FIXTURES / "inputs", "syn-001", "does-not-exist")
    with pytest.raises(ValueError, match="invalid fixture case ID"):
        load_fixture_case(FIXTURES / "inputs", "../expected", "01")
