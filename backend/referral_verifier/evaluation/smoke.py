"""Verify provenance and compatibility before reusing a successful synthetic smoke."""

import json
from hashlib import sha256
from pathlib import Path

from ..ingestion.evidence import verify_evidence
from ..pipelines.baseline_input import prompt_fingerprint
from ..pipelines.baseline_prompts import PROMPT_VERSION
from ..pipelines.runner import PipelineMode
from ..replay import input_identity, replayable
from ..schemas.completeness import SNF_PROFILE
from ..schemas.run import VerificationRun


PURPOSES = {"extract_source_record", "extract_referral_packet", "compare"}
_OPERATIONAL_MODEL_SETTINGS = {"timeout_seconds", "max_retries", "max_attempts_per_run"}
_PROTOCOL_CONTEXT = {
    "pilot_limits", "packet_timeout_seconds", "engine_sha256", "evaluation_sha256", "environment",
}


def smoke_passed(result: VerificationRun) -> bool:
    successful = [attempt for attempt in result.attempts if attempt.outcome == "ok"]
    return (
        replayable(result, PipelineMode.V1)
        and PURPOSES <= {attempt.purpose for attempt in successful}
        and all(attempt.usage is not None for attempt in successful)
        and any(finding.source_evidence and finding.packet_evidence for finding in result.findings)
    )


def reuse_smoke(path: Path, protocol: dict, case, packet_id: str) -> tuple[dict, dict]:
    data = path.read_bytes()
    origin_data = path.with_name("protocol.json").read_bytes()
    smoke = json.loads(data)
    origin = json.loads(origin_data)
    try:
        result = VerificationRun.model_validate(smoke["result"])
        recorded_model = result.config.model_dump(mode="json") if result.config else None
        compatible = (
            smoke["passed"] is True and smoke_passed(result)
            and result.case_id == case.case_id and smoke["packet_id"] == packet_id
            and result.provider == "google_gemini"
            and result.schema_version == VerificationRun.model_fields["schema_version"].default
            and result.prompt_version == PROMPT_VERSION and result.prompt_sha256 == prompt_fingerprint()
            and result.profile_sha256 == sha256(SNF_PROFILE.model_dump_json().encode("utf-8")).hexdigest()
            and smoke["inputs"] == input_identity(case)
            and origin["smoke_selection"] == [case.case_id, packet_id]
            and origin["model"] == recorded_model
            and all(origin.get(key) == protocol[key] for key in (
                "dataset_version", "dataset_sha256", "provider", "provider_url", "completeness_profile",
            ))
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError("The smoke artifact or its sibling protocol is invalid.") from None
    if not compatible or recorded_model is None:
        raise ValueError("The smoke artifact does not match the pilot input, dataset, model provider, prompt/schema, or profile.")

    reported_models = {
        attempt.reported_model for attempt in result.attempts if attempt.outcome == "ok" and attempt.reported_model
    }
    if len(reported_models) > 1:
        raise ValueError("The smoke artifact reported more than one provider model revision.")
    target_model = protocol["model"]
    differences = {
        f"model.{key}": {"smoke": recorded_model.get(key), "pilot": target_model.get(key)}
        for key in recorded_model.keys() | target_model.keys()
        if recorded_model.get(key) != target_model.get(key)
    }
    if any(key.removeprefix("model.") not in _OPERATIONAL_MODEL_SETTINGS for key in differences):
        raise ValueError("The smoke artifact used incompatible model or inference settings.")

    documents = {doc.document_id: doc for doc in (*case.source_records, case.referral_packet)}
    try:
        for finding in result.findings:
            for ref in (*finding.source_evidence, *finding.packet_evidence, *finding.superseded_source_evidence):
                verify_evidence(documents[ref.document_id], ref)
    except (KeyError, ValueError, RecursionError, ArithmeticError):
        raise ValueError("The smoke artifact has evidence that does not match the current input.") from None

    for key in sorted(_PROTOCOL_CONTEXT):
        if origin.get(key) != protocol.get(key):
            differences[key] = {"smoke": origin.get(key), "pilot": protocol.get(key)}
    return smoke, {
        "artifact_sha256": sha256(data).hexdigest(), "origin_protocol_sha256": sha256(origin_data).hexdigest(),
        "run_id": result.run_id, "reported_model": next(iter(reported_models), None), "differences": differences,
    }
