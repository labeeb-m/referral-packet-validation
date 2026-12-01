import json
from itertools import repeat
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from referral_verifier.api import create_app
from referral_verifier.pipelines.runner import PipelineMode, run_pipeline
from referral_verifier.providers.contracts import Completion, ModelConfig
from referral_verifier.providers.mock import MockProvider
from referral_verifier.review.store import ReviewStore


BASE = "/api/v1/review"
INPUTS = Path(__file__).resolve().parents[2] / "fixtures" / "inputs"


def open_case(client, case="syn-001", packet="04"):
    response = client.post(BASE + "/workspaces", json={"case_id": case, "packet_id": packet})
    assert response.status_code == 200, response.text
    workspace = response.json()
    return BASE + "/workspaces/" + workspace["workspace_id"], workspace


def verify(client, route, workspace):
    response = client.post(route + "/runs", json={"version_id": workspace["latest_version_id"], "pipeline": "v4"})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def decision(run, field, workspace, action="ACCEPTED", **extra):
    finding = next(item for item in run["findings"] if item["field_path"] == field)
    return {
        "request_id": uuid4().hex, "run_id": run["run_id"], "finding_id": finding["finding_id"],
        "expected_version_id": workspace["latest_version_id"], "decision": action,
        "reviewer": "synthetic-reviewer", "note": "Checked the documented order.",
    } | extra


def test_persist_accepted_patch_and_reverify_while_retaining_original(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("REFERRAL_LLM_API_KEY", raising=False)
    db = tmp_path / "review.sqlite3"
    field = "medications[hydralazine].frequency"
    with TestClient(create_app(review_store=ReviewStore(db))) as client:
        catalog = client.get(BASE + "/cases").json()
        assert [item["case_id"] for item in catalog] == ["syn-001", "syn-002", "syn-003"]
        route, first = open_case(client)
        run = verify(client, route, first)
        assert run["status"] == "PARTIAL"
        original = next(item for item in run["findings"] if item["field_path"] == field)
        assert original["status"] == "CONTRADICTED"
        payload = decision(run, field, first)
        response = client.post(route + "/reviews", json=payload)
        assert response.status_code == 200, response.text
        event = response.json()
        assert event["previous_value"] == "three times daily"
        assert event["applied_value"] == "twice daily"
        assert client.post(route + "/reviews", json=payload).json() == event
        assert client.post(route + "/reviews", json=payload | {"request_id": uuid4().hex}).status_code == 409

    with TestClient(create_app(review_store=ReviewStore(db))) as client:
        saved = client.get(route).json()
        assert saved["version"]["version_number"] == 1
        assert client.get(route + "/history").json() == [event]
        old = client.get(route, params={"version_id": first["version"]["version_id"]}).json()
        assert old["packet"] == first["packet"]
        assert old["sources"] == saved["sources"]
        assert "25 mg by mouth twice daily." in saved["packet"]["pages"][0]["text"]
        assert "25 mg by mouth three times daily." in old["packet"]["pages"][0]["text"]
        updated = verify(client, route, saved)
        assert updated["run_id"] != run["run_id"]
        assert next(item for item in updated["findings"] if item["field_path"] == field)["status"] == "MATCHED"
        assert client.get(route + "/runs/" + run["run_id"]).json()["result"] == run


def test_reject_note_and_manual_edit(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("REFERRAL_LLM_API_KEY", raising=False)
    with TestClient(create_app(review_store=ReviewStore(tmp_path / "review.sqlite3"))) as client:
        route, workspace = open_case(client, packet="02")
        run = verify(client, route, workspace)
        field = "medications[acetaminophen].prescribed_dose"
        rejected = client.post(route + "/reviews", json=decision(run, field, workspace, "REJECTED"))
        assert rejected.status_code == 200
        assert client.get(route).json()["version"]["version_number"] == 0
        note = client.post(route + "/reviews", json=decision(run, field, workspace, "PENDING", note="Need second review."))
        assert note.status_code == 200
        edited = client.post(route + "/reviews", json=decision(run, field, workspace, "EDITED", replacement="0.5 g"))
        assert edited.status_code == 200, edited.text
        assert edited.json()["applied_value"] == "0.5 g"
        assert client.get(route + "/history").json()[1]["note"] == "Need second review."
        saved = client.get(route).json()
        assert "0.5 g by mouth" in saved["packet"]["pages"][0]["text"]


def test_documented_omission_is_added_to_draft_and_seen_on_rerun(tmp_path):
    async def reply(request, _):
        if request.purpose == "semantic_verify":
            body = {"status": "UNCERTAIN", "explanation": "Scripted for coverage.",
                    "source_ids": [], "packet_ids": []}
        else:
            body = {"complete": True, "facts": [], "assessed_categories": json.loads(request.user)["categories"]}
        return Completion(json.dumps(body))

    async def verifier(case, *, pipeline=PipelineMode.V4):
        return await run_pipeline(case, pipeline, provider=MockProvider(repeat(reply)),
                                  config=ModelConfig(model="offline-test", context_tokens=100_000))

    with TestClient(create_app(verifier, review_store=ReviewStore(tmp_path / "review.sqlite3"))) as client:
        route, workspace = open_case(client, case="syn-002", packet="02")
        run = verify(client, route, workspace)
        response = client.post(route + "/reviews", json=decision(run, "allergies.entries[penicillin]", workspace))
        assert response.status_code == 200, response.text
        saved = client.get(route).json()
        assert "Reviewed addition:" in saved["packet"]["pages"][0]["text"]
        updated = verify(client, route, saved)
        assert next(item for item in updated["findings"]
                    if item["field_path"] == "allergies.entries[penicillin].allergen")["status"] == "MATCHED"


def test_only_approved_synthetic_uploads_and_actionable_format_errors(tmp_path):
    with TestClient(create_app(review_store=ReviewStore(tmp_path / "review.sqlite3"))) as client:
        data = {"case_id": "syn-001", "packet_id": "04"}
        real_fixture = (INPUTS / "syn-001" / "admission.txt").read_bytes()
        path = BASE + "/workspaces/upload"
        approved = client.post(path, data=data, files={"source_files": ("admission.txt", real_fixture)})
        assert approved.status_code == 200, approved.text
        changed = client.post(path, data=data, files={"source_files": ("admission.txt", b"SYNTHETIC changed bytes")})
        assert changed.status_code == 422 and "approved bundled file" in changed.text
        unsupported = client.post(path, data=data, files={"source_files": ("wrong.png", b"invalid")})
        assert unsupported.status_code == 422 and "unsupported_format" in unsupported.text
        corrupt = client.post(BASE + "/workspaces", json={"case_id": "syn-003", "packet_id": "06"})
        assert corrupt.status_code == 422 and "PDF" in corrupt.json()["detail"]["message"]
