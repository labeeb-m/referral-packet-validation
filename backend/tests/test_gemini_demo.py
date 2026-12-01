import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from referral_verifier.api import create_app
from referral_verifier.evaluation import live
from referral_verifier.evaluation.budget import BudgetedProvider, Limits
from referral_verifier.evaluation.live import PILOT, _smoke_passed
from referral_verifier.pipelines.baseline_contracts import ExtractedObservations
from referral_verifier.pipelines.runner import PipelineMode, run_pipeline
from referral_verifier.providers.chat import ChatProvider
from referral_verifier.providers.contracts import Completion, FailureCode, ModelConfig, ProviderError, TokenUsage
from referral_verifier.providers.execution import ModelExecution, request_for
from referral_verifier.providers.gemini import GeminiProvider
from referral_verifier.providers.mock import MockProvider
from referral_verifier.replay import DEFAULT_REPLAY_FILE, ReplayCatalog, ReplayEntry, find_replay, input_identity, read_catalog
from referral_verifier.review.store import ReviewStore
from referral_verifier.runtime import SettingsError, provider_session, select_fixture
from referral_verifier.schemas.run import ModelAttempt


CONFIG = ModelConfig(model="gemini-3.5-flash-lite", context_tokens=1048576, max_retries=0)
REQUEST = request_for("extract_synthetic", "Return JSON", {"fictional": "Synthetic document"}, ExtractedObservations)


def test_gemini_native_structured_request_and_thinking_usage():
    def handle(request):
        assert request.url.path == "/v1beta/models/gemini-3.5-flash-lite:generateContent"
        assert request.headers["x-goog-api-key"] == "synthetic-key"
        assert not request.url.query
        body = json.loads(request.content)
        generation = body["generationConfig"]
        assert generation["responseMimeType"] == "application/json"
        schema = generation["responseJsonSchema"]
        assert schema["required"] == ["complete", "observations"]
        assert schema["$defs"]["EvidenceCitation"]["additionalProperties"] is False
        assert "quote" in schema["$defs"]["EvidenceCitation"]["required"]
        assert generation["maxOutputTokens"] == CONFIG.max_output_tokens
        assert "thinkingConfig" not in generation
        assert body["systemInstruction"]["parts"][0]["text"] == REQUEST.system
        assert body["contents"][0]["parts"][0]["text"] == REQUEST.user
        return httpx.Response(200, json={
            "modelVersion": CONFIG.model,
            "candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"text": "not user-facing", "thought": True},
                {"text": '{"complete":true,"observations":[]}'},
            ]}}],
            "usageMetadata": {"promptTokenCount": 37, "candidatesTokenCount": 8, "thoughtsTokenCount": 2},
        })

    async def run():
        async with httpx.AsyncClient(
            base_url="https://provider.example/v1beta/", headers={"x-goog-api-key": "synthetic-key"},
            transport=httpx.MockTransport(handle),
        ) as client:
            execution = ModelExecution(GeminiProvider(client), CONFIG)
            result = await execution.parse(REQUEST, ExtractedObservations)
            assert result.complete
            assert execution.attempts[0].reported_model == CONFIG.model
            assert execution.attempts[0].usage == TokenUsage(input_tokens=37, output_tokens=10)

    asyncio.run(run())


@pytest.mark.parametrize("adapter,status,payload,expected", [
    (GeminiProvider, 400, {"status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}, "API_KEY_INVALID"),
    (GeminiProvider, 429, {"status": "RESOURCE_EXHAUSTED"}, "RESOURCE_EXHAUSTED"),
    (GeminiProvider, 400, [{"error": {"status": "INVALID_ARGUMENT"}}], "INVALID_ARGUMENT"),
    (ChatProvider, 404, {"code": "model_not_found"}, "model_not_found"),
    (ChatProvider, 400, {"code": "SECRET_WOULD_LEAK"}, None),
])
def test_provider_errors_never_echo_upstream_message(adapter, status, payload, expected):
    body = payload if isinstance(payload, list) else {"error": payload}
    error = body[0]["error"] if isinstance(body, list) else body["error"]
    error["message"] = "SENSITIVE_DOCUMENT_AND_KEY"

    async def run():
        transport = httpx.MockTransport(lambda _: httpx.Response(status, json=body))
        async with httpx.AsyncClient(base_url="https://provider.example/v1/", transport=transport) as client:
            execution = ModelExecution(adapter(client), CONFIG)
            with pytest.raises(ProviderError):
                await execution.parse(REQUEST, ExtractedObservations)
            attempt, = execution.attempts
            assert attempt.http_status == status
            assert attempt.provider_error_code == expected and attempt.action
            assert "SENSITIVE" not in attempt.model_dump_json()
            assert "SECRET_WOULD_LEAK" not in attempt.model_dump_json()

    asyncio.run(run())


def test_budget_blocks_before_an_outbound_request_and_halts_on_quota():
    async def run():
        mock = MockProvider([ProviderError(FailureCode.RATE_LIMIT, http_status=429), Completion("unused")])
        wrapper = BudgetedProvider(mock, Limits(4, 20_000, 60000, 50_000))
        with pytest.raises(ProviderError) as first:
            await wrapper.complete(REQUEST, CONFIG)
        assert first.value.http_status == 429 and wrapper.stop_reason == "provider_quota"
        with pytest.raises(ProviderError, match="evaluation_budget"):
            await wrapper.complete(REQUEST, CONFIG)
        assert len(mock.requests) == wrapper.requests == 1
        blocked = BudgetedProvider(mock, Limits(3, 1, 60000, 50000))
        with pytest.raises(ProviderError, match="evaluation_budget"):
            await blocked.complete(REQUEST, CONFIG)
        assert blocked.requests == 0 and blocked.stop_reason == "token_limit"
        capped = BudgetedProvider(mock, Limits(1, 20_000, 60000, 50_000))
        assert (await capped.complete(REQUEST, CONFIG)).text == "unused"
        assert capped.stop_reason == "request_limit"
        with pytest.raises(ProviderError, match="evaluation_budget"):
            await capped.complete(REQUEST, CONFIG)
        assert len(mock.requests) == 2 and capped.requests == 1
        rejected = BudgetedProvider(
            MockProvider([ProviderError(FailureCode.API_ERROR, http_status=400)]),
            Limits(4, 20_000, 60000, 50_000),
        )
        with pytest.raises(ProviderError):
            await rejected.complete(REQUEST, CONFIG)
        assert rejected.stop_reason == "provider_request_rejected"
        with pytest.raises(ProviderError, match="evaluation_budget"):
            await rejected.complete(REQUEST, CONFIG)
        assert rejected.requests == 1

    asyncio.run(run())


def test_public_demo_replays_only_exact_originals_and_never_constructs_client(tmp_path, monkeypatch):
    case = select_fixture("syn-001", "02")
    recent_case = select_fixture("syn-001", "03")
    base = asyncio.run(run_pipeline(case, PipelineMode.V4))
    result = base.model_copy(update={
        "provider": "google_gemini", "mocked": False, "config": CONFIG,
        "attempts": (ModelAttempt(
            purpose="extract", outcome="ok", request_elapsed_ms=20, estimated_input_tokens=20,
            usage=TokenUsage(input_tokens=18, output_tokens=2),
        ),),
    })
    identity = input_identity(case)["sha256"]
    path = tmp_path / "replay.json"
    entry = ReplayEntry.model_validate({
        "mode": "v4", "recorded_at": "2026-12-01T00:00:00Z", "input_sha256": identity, "result": result,
    })
    path.write_text(ReplayCatalog(entries=(entry,)).model_dump_json(), encoding="utf-8")
    assert find_replay(recent_case, PipelineMode.V4, path) is None
    changed_source = case.source_records[0].model_copy(update={"content_hash": "f" * 64})
    modified = case.model_copy(update={"source_records": (changed_source, *case.source_records[1:])})
    assert find_replay(modified, PipelineMode.V4, path) is None
    draft = case.model_copy(update={"referral_packet": case.referral_packet.model_copy(update={"review_draft": True})})
    assert find_replay(draft, PipelineMode.V4, path) is None

    monkeypatch.setenv("REFERRAL_PUBLIC_DEMO", "1")
    monkeypatch.setenv("REFERRAL_LLM_API_KEY", "synthetic-do-not-use")
    monkeypatch.setenv("REFERRAL_DEMO_REPLAY_FILE", str(path))

    async def blocked():
        async with provider_session():
            pytest.fail("public runtime opened a provider session")

    with pytest.raises(SettingsError, match="disables external"):
        asyncio.run(blocked())

    def deny(*_, **__):
        pytest.fail("public runtime attempted to create an external provider client")

    test_client = TestClient(create_app(review_store=ReviewStore(tmp_path / "review.db")))
    monkeypatch.setattr("referral_verifier.runtime.httpx.AsyncClient", deny)
    with test_client as client:
        direct = "/api/v1/synthetic-cases/syn-001/packets/"
        assert client.post(direct + "03/verify?pipeline=v1").status_code == 503
        fresh = client.post(direct + "03/verify?pipeline=v4").json()
        assert fresh["replay"] is None and not fresh["attempts"]
        root = "/api/v1/review/workspaces"
        workspace = client.post(root, json={"case_id": "syn-001", "packet_id": "02"}).json()
        url = f"{root}/{workspace['workspace_id']}/runs"
        body = {"version_id": workspace["latest_version_id"], "pipeline": "v4"}
        results = [client.post(url, json=body).json()["result"] for _ in range(2)]
        assert len({item["run_id"] for item in results}) == 2
        for replay in results:
            assert replay["replay"]["original_run_id"] == result.run_id
            assert replay["replay"]["input_sha256"] == identity and replay["elapsed_ms"] == result.elapsed_ms
            assert replay["findings"]


def test_smoke_gate_cannot_be_satisfied_by_offline_or_mock_results():
    assert len(PILOT) == len({case for case, _ in PILOT}) == 5
    case = select_fixture("syn-001", "02")
    offline = asyncio.run(run_pipeline(case, PipelineMode.V4))
    assert not _smoke_passed(offline)

def test_smoke_quota_rejection_persists_diagnostics_and_skips_pilot(tmp_path, monkeypatch):
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "dataset.json").write_text('{"version":"tests","counts":{}}', encoding="utf-8")
    output = tmp_path / "output"
    mock = MockProvider([ProviderError(
        FailureCode.RATE_LIMIT, http_status=429, provider_error_code="RESOURCE_EXHAUSTED",
    )])

    @asynccontextmanager
    async def session():
        yield mock

    monkeypatch.delenv("REFERRAL_PUBLIC_DEMO", raising=False)
    monkeypatch.setattr(live, "provider_session", session)
    monkeypatch.setattr(live, "provider_name", lambda: "gemini")
    monkeypatch.setattr(live, "model_config_from_env", lambda: CONFIG)
    monkeypatch.setattr(live, "selections", lambda _: [
        SimpleNamespace(case_id=case, packet_id=packet, partition="heldout") for case, packet in PILOT
    ])
    monkeypatch.setattr(live, "digest", lambda _: "0" * 64)
    result = live.main([
        "--free-project", "--dataset", str(dataset), "--output", str(output), "--max-requests", "4",
        "--max-reserved-tokens", "100000", "--max-rpm", "6", "--max-input-tpm", "100000",
    ])
    smoke = json.loads((output / "smoke.json").read_bytes())
    summary = json.loads((output / "summary.json").read_bytes())
    assert result == 2 and not smoke["passed"] and not summary["paired_packets"]
    assert smoke["budget"]["requests_sent"] == len(mock.requests) == 1
    assert smoke["budget"]["stop_reason"] == "provider_quota"
    assert smoke["result"]["attempts"][0]["provider_error_code"] == "RESOURCE_EXHAUSTED"
    assert not (output / "replays.json").exists()
    assert not (output / "predictions.jsonl").exists()

def test_bundled_gemini_replay_preserves_findings_with_no_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("REFERRAL_PUBLIC_DEMO", "1")
    for name in ("REFERRAL_DEMO_REPLAY_FILE", "REFERRAL_LLM_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "REFERRAL_FIXTURE_ROOT"):
        monkeypatch.delenv(name, raising=False)
    entry, = read_catalog(DEFAULT_REPLAY_FILE).entries
    assert entry.result.provider == "google_gemini"
    assert entry.result.token_usage_complete and len(entry.result.attempts) == 3
    assert entry.result.counts_by_status["CONTRADICTED"] == 1

    def deny(*_, **__):
        pytest.fail("the keyless demo tried to construct a provider client")

    monkeypatch.setattr("referral_verifier.runtime.httpx.AsyncClient", deny)
    with TestClient(create_app(review_store=ReviewStore(tmp_path / "review.db"))) as client:
        root = "/api/v1/review/workspaces"
        workspace = client.post(root, json={"case_id": "syn-001", "packet_id": "02"}).json()
        response = client.post(f"{root}/{workspace['workspace_id']}/runs", json={
            "version_id": workspace["latest_version_id"], "pipeline": "v1",
        })
        assert response.status_code == 200
        result = response.json()["result"]
        assert result["replay"]["original_run_id"] == entry.result.run_id
        assert result["replay"]["input_sha256"] == entry.input_sha256
        assert result["findings"] == entry.result.model_dump(mode="json")["findings"]
        assert result["reported_usage"] == {"input_tokens": 8705, "output_tokens": 6468}
        mismatch = client.post("/api/v1/synthetic-cases/syn-001/packets/04/verify?pipeline=v1")
        assert mismatch.status_code == 503 and "no matching precomputed" in mismatch.json()["detail"]
        fresh = client.post("/api/v1/synthetic-cases/syn-001/packets/04/verify?pipeline=v4").json()
        assert fresh["replay"] is None and fresh["attempts"] == []
