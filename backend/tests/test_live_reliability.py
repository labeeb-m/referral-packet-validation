import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from referral_verifier.evaluation import budget, live
from referral_verifier.evaluation.budget import BudgetedProvider, Limits
from referral_verifier.evaluation.checkpoint import open_checkpoint
from referral_verifier.evaluation.diagnostics import capture
from referral_verifier.evaluation.smoke import reuse_smoke
from referral_verifier.pipelines.baseline import verify_synthetic_case
from referral_verifier.pipelines.baseline_contracts import ExtractedObservations
from referral_verifier.providers.contracts import Completion, FailureCode, ModelConfig, OutputMode, ProviderError
from referral_verifier.providers.execution import ModelExecution, request_for
from referral_verifier.providers.gemini import GeminiProvider
from referral_verifier.providers.mock import MockProvider
from referral_verifier.replay import input_identity
from referral_verifier.schemas.completeness import SNF_PROFILE
from test_baseline import SOURCE_QUOTE, case_for, citation, extraction, good_steps, run


CONFIG = ModelConfig(model="gemini-fixture", context_tokens=128_000, max_output_tokens=1024, max_retries=3)
REQUEST = request_for("extract_source_record", "Only synthetic inputs.", {}, ExtractedObservations)
OK = Completion('{"complete":true,"observations":[]}')


def test_retryable_provider_failures_are_paced_and_counted(monkeypatch):
    now = [1.0]
    delays = []

    async def advance(seconds):
        delays.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(budget, "time", lambda: now[0])
    monkeypatch.setattr(asyncio, "sleep", advance)
    calls = []

    def transport(request):
        calls.append(now[0])
        if len(calls) == 1:
            return httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}})
        if len(calls) == 2:
            raise httpx.ReadTimeout("synthetic")
        if len(calls) == 3:
            raise httpx.ConnectError("synthetic")
        return httpx.Response(200, json={
            "modelVersion": CONFIG.model, "usageMetadata": {"promptTokenCount": 18, "candidatesTokenCount": 9},
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": OK.text}]}}],
        })

    async def trial():
        async with httpx.AsyncClient(base_url="https://provider.invalid/", transport=httpx.MockTransport(transport)) as client:
            states = []
            wrapper = BudgetedProvider(GeminiProvider(client), Limits(5, 50_000, 30, 80_000), persist=states.append)
            executor = ModelExecution(wrapper, CONFIG)
            assert (await executor.parse(REQUEST, ExtractedObservations)).complete
            assert [attempt.outcome for attempt in executor.attempts] == ["api_error", "timeout", "network_error", "ok"]
            assert wrapper.requests == 4
            assert wrapper.reserved_tokens == 4 * states[0]["tokens_reserved"]
            assert wrapper.usage_responses == 1
            assert delays[::2] == [0.2, 0.4, 0.8]
            assert all(b - a >= 2 for a, b in zip(calls, calls[1:]))

    asyncio.run(trial())


@pytest.mark.parametrize(("failure", "stop"), [
    (ProviderError(FailureCode.API_ERROR, http_status=400), "provider_request_rejected"),
    (ProviderError(FailureCode.AUTH, http_status=401), "provider_access"),
    (ProviderError(FailureCode.RATE_LIMIT, http_status=429, retryable=True), "provider_quota"),
    (ProviderError(FailureCode.API_ERROR, http_status=503, retryable=True), "request_limit"),
])
def test_permanent_errors_and_retry_budget_stop_before_second_dispatch(failure, stop):
    async def trial():
        mock = MockProvider([failure])
        cap = 1 if stop == "request_limit" else 4
        wrapper = BudgetedProvider(mock, Limits(cap, 100_000, 60, 100_000))
        with pytest.raises(ProviderError):
            await ModelExecution(wrapper, CONFIG).parse(REQUEST, ExtractedObservations)
        assert len(mock.requests) == wrapper.requests == 1
        assert wrapper.stop_reason == stop

    asyncio.run(trial())


def test_cancelled_dispatch_reservation_survives_restart(tmp_path):
    async def cancel(*_):
        raise asyncio.CancelledError

    async def trial():
        with open_checkpoint(tmp_path, resume=False) as journal:
            provider = BudgetedProvider(MockProvider([cancel]), Limits(1, 50_000, 60, 50_000),
                                        persist=lambda value: journal.put("budget", value))
            with pytest.raises(asyncio.CancelledError):
                await provider.complete(REQUEST, CONFIG)
        with open_checkpoint(tmp_path, resume=True) as journal:
            provider = BudgetedProvider(MockProvider([]), Limits(1, 50_000, 60, 50_000),
                                        saved=journal.get("budget"))
            assert provider.requests == 1 and provider.reserved_tokens > 0
            assert provider.usage_responses == 0 and provider.stop_reason == "request_limit"

    asyncio.run(trial())


def test_diagnostics_capture_prevalidation_responses_and_rejections_with_redaction(tmp_path, monkeypatch):
    secret = "private-fixture-key-for-redaction"
    monkeypatch.setenv("REFERRAL_LLM_API_KEY", secret)
    with open_checkpoint(tmp_path, resume=False) as journal:
        with capture(journal, stage="smoke", diagnostic_id="regression"):
            result, _ = run(extraction(citation("S1", f"fabricated {secret}")), *good_steps()[1:])
        assert result.status == "PARTIAL"
        path = tmp_path / "diagnostics.jsonl"
        journal.export_diagnostics(path)
        text = path.read_text(encoding="utf-8")
        assert secret not in text
        events = [json.loads(line) for line in text.splitlines()]
        assert events[0]["event"] == "raw_model_response" and "[REDACTED]" in events[0]["text"]
        rejection = events[1]
        assert rejection["event"] == "citation_rejected"
        assert rejection["rejection_code"] == "quote_not_found"
        assert rejection["citation"]["document"] == "S1"
        assert result.findings[0].suggested_correction is None


@pytest.fixture
def smoke_artifact(tmp_path):
    class SimulatedGemini(MockProvider):
        name = "google_gemini"
        is_mock = False

    case = case_for(SOURCE_QUOTE).model_copy(update={"case_id": live.SMOKE[0]})
    model = CONFIG.model_copy(update={"max_retries": 0, "output_mode": OutputMode.STRICT_SCHEMA})
    result = asyncio.run(verify_synthetic_case(case, SimulatedGemini(good_steps()), model))
    original = tmp_path / "original"
    original.mkdir()
    path = original / "smoke.json"
    payload = {
        "passed": True, "packet_id": live.SMOKE[1], "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "inputs": input_identity(case), "result": result.model_dump(mode="json"),
    }
    protocol = {
        "dataset_version": "tests", "dataset_sha256": "frozen-dataset", "provider": "gemini",
        "provider_url": "https://provider.invalid/", "completeness_profile": SNF_PROFILE.model_dump(mode="json"),
        "smoke_selection": list(live.SMOKE), "model": model.model_dump(mode="json"),
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.with_name("protocol.json").write_text(json.dumps(protocol), encoding="utf-8")
    return path, protocol, case


def test_compatible_smoke_accepts_only_operational_model_differences(smoke_artifact):
    path, original, case = smoke_artifact
    config = original["model"] | {"max_retries": 2, "timeout_seconds": 90}
    current = original | {"model": config}
    _, provenance = reuse_smoke(path, current, case, live.SMOKE[1])
    assert set(provenance["differences"]) == {"model.max_retries", "model.timeout_seconds"}
    for incompatible in (current | {"dataset_sha256": "other"}, current | {"model": config | {"model": "other"}}):
        with pytest.raises(ValueError, match="incompatible|does not match"):
            reuse_smoke(path, incompatible, case, live.SMOKE[1])
    payload = json.loads(path.read_bytes())
    payload["result"]["prompt_sha256"] = "0" * 64
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="prompt/schema"):
        reuse_smoke(path, current, case, live.SMOKE[1])


def test_pilot_resume_keeps_completed_modes_and_spent_requests(tmp_path, monkeypatch, smoke_artifact):
    path, original, case = smoke_artifact
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "dataset.json").write_text('{"version":"tests","counts":{}}', encoding="utf-8")
    mode_calls = []
    mock = MockProvider([OK] * 4)
    selection = SimpleNamespace(case_id=live.PILOT[0][0], packet_id=live.PILOT[0][1], partition="heldout")

    @asynccontextmanager
    async def session():
        yield mock

    async def one(args, chosen, mode, provider, config, policy, *, pass_name, startup):
        mode_calls.append(mode)
        await provider.complete(REQUEST, config)
        packet = {"case_id": chosen.case_id, "packet_id": chosen.packet_id, "mode": mode, "performance": {}}
        return packet, [], dict(packet)

    async def no_smoke(*_):
        pytest.fail("the compatible smoke should not execute again")

    monkeypatch.delenv("REFERRAL_PUBLIC_DEMO", raising=False)
    monkeypatch.setattr(live, "PILOT", (live.PILOT[0],))
    monkeypatch.setattr(live, "selections", lambda _: [selection])
    monkeypatch.setattr(live, "digest", lambda _: "frozen-dataset")
    monkeypatch.setattr(live, "provider_name", lambda: "gemini")
    monkeypatch.setattr(live, "provider_session", session)
    monkeypatch.setattr(live, "model_config_from_env", lambda: CONFIG)
    monkeypatch.setattr(live, "select_fixture", lambda *_: case)
    monkeypatch.setattr(live, "_freeze", lambda args, ds, modes, config, *rest:
                        original | {"model": config.model_dump(mode="json")})
    monkeypatch.setattr(live, "_smoke", no_smoke)
    monkeypatch.setattr(live, "_one", one)
    monkeypatch.setattr(live, "_selected_info", lambda root, selected, rows: {"packets": len(selected)})
    monkeypatch.setattr(live, "summarize", lambda rows, claims: {})
    monkeypatch.setattr(live, "markdown", lambda result: "test\n")
    jump = [100.0]
    monkeypatch.setattr(budget, "time", lambda: jump[0])

    async def advance(seconds):
        jump[0] += seconds

    monkeypatch.setattr(asyncio, "sleep", advance)
    output = tmp_path / "pilot"
    common = ["--free-project", "--dataset", str(dataset), "--output", str(output),
              "--max-reserved-tokens", "100000", "--max-rpm", "60", "--max-input-tpm", "100000"]
    assert live.main([*common, "--max-requests", "2", "--reuse-smoke", str(path)]) == 0
    first = json.loads((output / "summary.json").read_bytes())
    assert first["budget"]["requests_sent"] == 2 and not first["paired_packets"]
    assert live.main([*common, "--max-requests", "4", "--resume"]) == 0
    resumed = json.loads((output / "summary.json").read_bytes())
    assert resumed["budget"]["requests_sent"] == 4
    assert mode_calls == list(live.MODES)
    assert resumed["selected"]["packets"] == 1
    assert len(resumed["protocol"]["sessions"]) == 2
    assert resumed["protocol"]["smoke_reuse"]["differences"]["model.max_retries"]["smoke"] == 0

def test_truncated_gemini_text_is_saved_before_output_limit(tmp_path):
    async def trial(journal):
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
            "modelVersion": CONFIG.model,
            "candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [
                {"text": "internal thought", "thought": True}, {"text": '{"observations":'},
            ]}}],
        }))
        async with httpx.AsyncClient(base_url="https://provider.invalid/", transport=transport) as client:
            with capture(journal, stage="smoke"), pytest.raises(ProviderError, match="output_limit"):
                await ModelExecution(GeminiProvider(client), CONFIG).parse(REQUEST, ExtractedObservations)

    with open_checkpoint(tmp_path, resume=False) as journal:
        asyncio.run(trial(journal))
        path = tmp_path / "diagnostics.jsonl"
        journal.export_diagnostics(path)
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        assert [event["event"] for event in events] == ["raw_model_response", "provider_attempt_failed"]
        assert events[0]["text"] == '{"observations":' and events[0]["finish_reason"] == "MAX_TOKENS"
