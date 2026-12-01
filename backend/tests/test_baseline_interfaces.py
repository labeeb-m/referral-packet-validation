import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from referral_verifier import cli
from referral_verifier.api import create_app
from referral_verifier.pipelines.baseline import verify_synthetic_case
from referral_verifier.pipelines.baseline_contracts import FindingsDraft
from referral_verifier.providers.chat import ChatProvider
from referral_verifier.providers.contracts import (
    Completion, FailureCode, ModelConfig, OutputMode, ProviderError, TokenUsage,
)
from referral_verifier.providers.execution import request_for
from referral_verifier.providers.mock import MockProvider
from referral_verifier.runtime import SettingsError, model_config_from_env, verify_with_environment


ROUTE = "/api/v1/synthetic-cases/syn-001/packets/02/verify"


def _config(**changes):
    return ModelConfig(**({"model": "adapter-test", "context_tokens": 32_000} | changes))


def _call(config, handler):
    async def run():
        async with httpx.AsyncClient(
            base_url="https://mock-provider.test/v1/", transport=httpx.MockTransport(handler)
        ) as client:
            request = request_for("compare", "Compare documents.", {"synthetic": True}, FindingsDraft)
            return await ChatProvider(client).complete(request, config)

    return asyncio.run(run())


@pytest.mark.parametrize("mode", list(OutputMode))
def test_chat_adapter_transmits_structured_settings_and_parses_usage(mode):
    def transport(request):
        body = json.loads(request.content)
        assert str(request.url) == "https://mock-provider.test/v1/chat/completions"
        assert body["model"] == "adapter-test"
        assert body["store"] is False and "tools" not in body
        assert [message["role"] for message in body["messages"]] == ["system", "user"]
        assert json.loads(body["messages"][1]["content"]) == {"synthetic": True}
        if mode is OutputMode.STRICT_SCHEMA:
            schema = body["response_format"]["json_schema"]
            assert schema["strict"] is True
            assert schema["schema"]["type"] == "object"
            for definition in [schema["schema"], *schema["schema"]["$defs"].values()]:
                if definition["type"] == "object":
                    assert definition["additionalProperties"] is False
                    assert set(definition["required"]) == definition["properties"].keys()
        else:
            assert "Required JSON schema:" in body["messages"][0]["content"]
            if mode is OutputMode.JSON_OBJECT:
                assert body["response_format"] == {"type": "json_object"}
            else:
                assert "response_format" not in body
        return httpx.Response(200, json={
            "model": "adapter-test-2026-01-01",
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
            "usage": {"prompt_tokens": 123, "completion_tokens": 45},
        })

    result = _call(_config(output_mode=mode), transport)
    assert result.text == "{}"
    assert result.reported_model == "adapter-test-2026-01-01"
    assert result.usage == TokenUsage(input_tokens=123, output_tokens=45)


@pytest.mark.parametrize(
    ("status", "provider_code", "error_code", "retryable"),
    [
        (401, "invalid_api_key", FailureCode.AUTH, False),
        (400, "context_length_exceeded", FailureCode.CONTEXT, False),
        (429, None, FailureCode.RATE_LIMIT, True),
        (503, None, FailureCode.API_ERROR, True),
        (504, None, FailureCode.TIMEOUT, True),
    ],
)
def test_chat_error_classification_hides_provider_message(status, provider_code, error_code, retryable):
    with pytest.raises(ProviderError) as caught:
        _call(_config(), lambda _: httpx.Response(status, json={
            "error": {"code": provider_code, "message": "body must never enter run diagnostics"}
        }))
    assert caught.value.code is error_code
    assert caught.value.retryable is retryable
    assert str(caught.value) == error_code.value


def test_chat_limit_keeps_usage_even_when_output_is_unusable():
    response = {
        "model": "adapter-test",
        "choices": [{"finish_reason": "length", "message": {"content": "partial"}}],
        "usage": {"prompt_tokens": 42, "completion_tokens": 100},
    }
    with pytest.raises(ProviderError) as error:
        _call(_config(), lambda _: httpx.Response(200, json=response))
    assert error.value.code is FailureCode.OUTPUT_LIMIT
    assert error.value.usage.output_tokens == 100


async def _offline(case):
    empty = Completion('{"complete":true,"observations":[]}')
    result = Completion(json.dumps({"complete": True, "findings": [{
        "field_path": "patient_identity.blood_group", "claim_id": None,
        "status": "NOT_APPLICABLE", "reason_code": "out_of_profile",
        "explanation": "Outside the prototype profile.",
        "source_evidence": [], "packet_evidence": [], "suggested_correction": None,
    }]}))
    return await verify_synthetic_case(case, MockProvider([empty, empty, result]), _config())


def test_fastapi_endpoint_runs_the_fixture_baseline_with_offline_provider():
    with TestClient(create_app(_offline)) as client:
        response = client.post(ROUTE)
        assert response.status_code == 200
        data = response.json()
        assert data["case_id"] == "syn-001"
        assert data["status"] == "COMPLETE"
        assert data["mocked"] is True and data["estimated_cost_usd"] is None
        assert data["counts_by_status"]["NOT_APPLICABLE"] == 1
        assert "expected_findings" not in response.text
        assert client.post(ROUTE.replace("syn-001", "absent")).status_code == 404
        invalid = client.post(ROUTE.replace("syn-001", "syn-003").replace("/02/", "/06/"))
        assert invalid.status_code == 422 and invalid.json()["detail"]["code"] == "invalid_document"


def test_cli_serializes_the_same_fixture_result(monkeypatch, capsys):
    monkeypatch.setattr(cli, "verify_with_environment", _offline)
    assert cli.main(["syn-001", "02"]) == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "COMPLETE" and data["mocked"] is True
    assert captured.err == ""
    assert cli.main(["syn-003", "06"]) == 1
    assert "invalid_document" in capsys.readouterr().err


def test_runtime_config_uses_env_and_missing_key_is_reported(monkeypatch):
    monkeypatch.setenv("REFERRAL_LLM_MODEL", "adapter-test")
    monkeypatch.setenv("REFERRAL_LLM_CONTEXT_TOKENS", "32000")
    monkeypatch.setenv("REFERRAL_LLM_MODEL_VERSION", "snapshot-test")
    monkeypatch.delenv("REFERRAL_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    config = model_config_from_env()
    assert config.model == "adapter-test" and config.model_version == "snapshot-test"
    with pytest.raises(SettingsError, match="API_KEY"):
        asyncio.run(verify_with_environment(None))
    with TestClient(create_app()) as client:
        assert client.post(ROUTE).status_code == 503
