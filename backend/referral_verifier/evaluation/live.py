"""Run a smoke-gated, budgeted Gemini pilot on a fixed synthetic selection."""

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from ..pipelines.runner import PipelineMode, run_pipeline, with_ingestion_timing
from ..providers.contracts import OutputMode
from ..replay import ReplayCatalog, ReplayEntry, input_identity
from ..runtime import (
    FixtureSelectionError, SettingsError, model_config_from_env, provider_name, provider_session,
    public_demo_enabled, select_fixture,
)
from ..verification.reconciliation import DEFAULT_SOURCE_POLICY
from .budget import BudgetedProvider, Limits
from .checkpoint import open_checkpoint
from .diagnostics import artifact_redactor, capture
from .smoke import reuse_smoke, smoke_passed as _smoke_passed
from .dataset import DEFAULT_ROOT, digest, generate, selections
from .runner import _csv, _dump, _freeze, _one, _positive, _selected_info, _time
from .summary import markdown, summarize


SMOKE = ("syn-001", "02")
PILOT = (
    ("eval-009", "01"),  # clean control
    ("eval-011", "03"),  # stale medication order
    ("eval-014", "04"),  # conflicting functional evidence and omission
    ("eval-021", "05"),  # long source plus identity and unsupported narrative claims
    ("eval-023", "04"),  # allergy substitution and omission
)
MODES = ("v1", "v2", "v3", "v4")


async def _smoke(args, provider, config, checkpoint):
    start = perf_counter()
    case = select_fixture(*SMOKE)
    ingestion_ms = (perf_counter() - start) * 1000
    diagnostic_id = uuid4().hex
    with capture(checkpoint, diagnostic_id=diagnostic_id, case_id=SMOKE[0], packet_id=SMOKE[1], mode="v1",
                 stage="smoke"):
        result = with_ingestion_timing(
            await run_pipeline(case, PipelineMode.V1, provider=provider, config=config), ingestion_ms,
        )
    smoke = {
        "passed": _smoke_passed(result) and provider.stopped is None,
        "timestamp_utc": _time(), "packet_id": SMOKE[1], "inputs": input_identity(case),
        "result": result.model_dump(mode="json"), "budget": provider.report(), "diagnostic_id": diagnostic_id,
    }
    smoke = artifact_redactor()(smoke)
    checkpoint.put("smoke", smoke)
    print(f"Smoke {'passed' if smoke['passed'] else 'failed'} ({result.status.value}).", flush=True)
    return smoke


def _export_smoke(output: Path, smoke: dict) -> None:
    _dump(output / "smoke.json", smoke)
    if smoke["passed"]:
        entry = ReplayEntry.model_validate({
            "mode": PipelineMode.V1, "recorded_at": smoke["timestamp_utc"],
            "input_sha256": smoke["inputs"]["sha256"], "result": smoke["result"],
        })
        (output / "replays.json").write_text(
            ReplayCatalog(entries=(entry,)).model_dump_json(indent=2) + "\n", encoding="utf-8",
        )


def _key(packet: dict) -> tuple[str, str, str]:
    return packet["case_id"], packet["packet_id"], packet["mode"]


async def _paired(args, selected, provider, config, checkpoint):
    redact = artifact_redactor()
    previous = checkpoint.runs()
    completed = {_key(packet) for complete, packet, _, _ in previous if complete}
    seen_modes = {packet["mode"] for _, packet, _, _ in previous}
    for index, selection in enumerate(selected):
        case_key = selection.case_id, selection.packet_id
        modes = MODES[index % len(MODES):] + MODES[:index % len(MODES)]
        for mode in modes:
            key = (*case_key, mode)
            if key in completed:
                continue
            if provider.stop_reason:
                break
            diagnostic_id = uuid4().hex
            sent_before = provider.requests
            with capture(checkpoint, diagnostic_id=diagnostic_id, case_id=case_key[0], packet_id=case_key[1],
                         mode=mode, stage="paired"):
                item, claims, raw = await _one(
                    args, selection, mode, provider, config, DEFAULT_SOURCE_POLICY,
                    pass_name="first_pass", startup=mode not in seen_modes,
                )
            item["performance"]["llm_requests"] = provider.requests - sent_before
            complete = provider.stopped is None
            checkpoint.add_run(complete, redact(item), redact(claims), redact(raw | {"diagnostic_id": diagnostic_id}))
            seen_modes.add(mode)
            if complete:
                completed.add(key)
        count = sum((*case_key, mode) in completed for mode in modes)
        print(f"Pilot {index + 1}/{len(selected)}: {count} completed modes, {provider.requests} requests reserved.", flush=True)
        if provider.stop_reason:
            break


def _export_paired(args, selected, records) -> dict:
    completed = {_key(item) for complete, item, _, _ in records if complete}
    # Use one result per mode and packet. Keep every attempt in the raw export.
    latest = {_key(packet): (packet, claims) for _, packet, claims, _ in records}
    measured = [packet for packet, _ in latest.values()]
    all_claims = [row for _, claims in latest.values() for row in claims]
    if records:
        with (args.output / "predictions.jsonl").open("w", encoding="utf-8") as stream:
            for complete, _, _, raw in records:
                stream.write(json.dumps(raw | {"checkpoint_complete": complete}, ensure_ascii=False,
                                        default=str, separators=(",", ":")) + "\n")
        _csv(args.output / "packets.csv", measured)
        _csv(args.output / "claims.csv", all_claims)

    paired = [selection for selection in selected
              if all((selection.case_id, selection.packet_id, mode) in completed for mode in MODES)]
    pairs = {(item.case_id, item.packet_id) for item in paired}
    matched_claims = [row for row in all_claims if (row["case_id"], row["packet_id"]) in pairs]
    metrics = {}
    for mode in MODES:
        report = {"attempted_packets": sum(item["mode"] == mode for item in measured)}
        mode_items = [item for item in measured if item["mode"] == mode and (item["case_id"], item["packet_id"]) in pairs]
        if mode_items:
            report["first_pass"] = summarize(mode_items, [row for row in matched_claims if row["mode"] == mode])
        else:
            report["unavailable_reason"] = "No packet finished all four mode attempts within the global pilot budget."
        metrics[mode] = report
    return {"modes": metrics, "selected": _selected_info(args.dataset, paired, matched_claims),
            "paired_packets": sorted(pairs), "attempted_runs": len(records)}


def _setup(args, checkpoint, protocol):
    saved = checkpoint.get("setup")
    if args.resume:
        if saved is None:
            raise ValueError("The checkpoint has no frozen protocol.")
        frozen = saved["protocol"]
        ignored = {"frozen_at_utc", "pilot_limits", "smoke_reuse"}
        if any(frozen.get(key) != protocol.get(key) for key in (frozen.keys() | protocol.keys()) - ignored):
            raise ValueError("Resume requires the original dataset, code, model, timeout and pilot selection.")
        return saved
    smoke = None
    if args.reuse_smoke:
        smoke, provenance = reuse_smoke(args.reuse_smoke, protocol, select_fixture(*SMOKE), SMOKE[1])
        smoke = artifact_redactor()(smoke)
        protocol["smoke_reuse"] = artifact_redactor()(provenance)
        print("Reusing the verified V1 smoke result.", flush=True)
    checkpoint.put("setup", {"protocol": protocol, "imported_smoke": smoke})
    return {"protocol": protocol, "imported_smoke": smoke}


async def run(args) -> dict:
    if public_demo_enabled():
        raise SettingsError("Public demo mode disables external model requests.")
    if provider_name() != "gemini":
        raise SettingsError("Set REFERRAL_LLM_PROVIDER=gemini for the free-tier pilot.")
    if not (args.resume or args.reuse_smoke) and args.max_requests < 3:
        raise ValueError("The smoke test needs a request budget of at least three.")
    config = model_config_from_env()
    config = config.model_copy(update={
        "max_retries": args.max_retries, "timeout_seconds": args.request_timeout or config.timeout_seconds,
        "tokenizer": "utf8_bytes", "pricing": None, "output_mode": OutputMode.STRICT_SCHEMA,
    })
    args.partition, args.repeat_first, args.pricing_source, args.live = "heldout", None, None, True
    if not (args.dataset / "dataset.json").is_file():
        if args.resume:
            raise ValueError("The original dataset is required to resume.")
        generate(args.dataset)
    index = json.loads((args.dataset / "dataset.json").read_bytes())
    dataset = {"version": index["version"], "counts": index["counts"], "sha256": digest(args.dataset)}
    available = {(item.case_id, item.packet_id): item for item in selections(args.dataset) if item.partition == "heldout"}
    selected = [available[key] for key in PILOT]
    limits = Limits(args.max_requests, args.max_reserved_tokens, args.max_rpm, args.max_input_tpm)
    protocol = _freeze(args, dataset, list(MODES), config, DEFAULT_SOURCE_POLICY, selected)
    protocol.update({"smoke_selection": list(SMOKE), "free_project_declared": True, "pilot_limits": asdict(limits)})
    # Match the JSON form stored by the journal, including tuples nested in the profile or policy.
    redact = artifact_redactor()
    protocol = redact(json.loads(json.dumps(protocol, default=str)))
    with open_checkpoint(args.output, resume=args.resume) as checkpoint:
        setup = _setup(args, checkpoint, protocol)
        smoke = checkpoint.get("smoke") or setup["imported_smoke"]
        sessions = checkpoint.get("sessions") or []
        sessions.append({"started_at_utc": _time(), "limits": asdict(limits), "smoke_only": args.smoke_only})
        checkpoint.put("sessions", sessions)
        protocol = setup["protocol"] | {"sessions": sessions}
        _dump(args.output / "protocol.json", protocol)
        async with provider_session() as real_provider:
            provider = BudgetedProvider(
                real_provider, limits, saved=checkpoint.get("budget"),
                expected_model=protocol.get("smoke_reuse", {}).get("reported_model"),
                persist=lambda state: checkpoint.put("budget", redact(state)),
            )
            try:
                if smoke is None and not provider.stop_reason:
                    smoke = await _smoke(args, provider, config, checkpoint)
                if smoke is not None:
                    _export_smoke(args.output, smoke)
                if smoke and smoke["passed"] and not args.smoke_only:
                    await _paired(args, selected, provider, config, checkpoint)
            finally:
                summary = {
                    "dataset": dataset, "partition": "heldout pilot", "protocol": protocol,
                    "smoke_passed": bool(smoke and smoke["passed"]), "planned_packets": len(selected),
                    "budget": redact(provider.report()), "finished_at_utc": _time(),
                    **_export_paired(args, selected, checkpoint.runs()),
                }
                checkpoint.export_diagnostics(args.output / "diagnostics.jsonl")
                _dump(args.output / "summary.json", summary)
                (args.output / "report.md").write_text(markdown(summary), encoding="utf-8")
        return summary

def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--dataset", type=Path, default=DEFAULT_ROOT)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--free-project", action="store_true", required=True,
                     help="Confirm that this AI Studio project is on the Free tier and billing is disabled.")
    cli.add_argument("--smoke-only", action="store_true")
    reuse = cli.add_mutually_exclusive_group()
    reuse.add_argument("--reuse-smoke", type=Path, help="reuse a compatible smoke.json and its sibling protocol.json")
    reuse.add_argument("--resume", action="store_true", help="continue from this output directory's checkpoint")
    cli.add_argument("--max-retries", type=int, choices=range(4), default=1,
                     help="additional transient attempts per model request")
    cli.add_argument("--request-timeout", type=int, choices=range(1, 601), metavar="SECONDS",
                     help="per-call deadline after quota pacing, from 1 through 600 seconds")
    cli.add_argument("--max-requests", type=_positive, required=True)
    cli.add_argument("--max-reserved-tokens", type=_positive, required=True)
    cli.add_argument("--max-rpm", type=_positive, required=True)
    cli.add_argument("--max-input-tpm", type=_positive, required=True)
    cli.add_argument("--packet-timeout", type=_positive, default=240)
    try:
        result = asyncio.run(run(cli.parse_args(argv)))
    except (FixtureSelectionError, SettingsError, OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted. Reserved usage and completed results remain in the checkpoint.", file=sys.stderr)
        return 130
    except KeyError:
        print("The frozen pilot selection is missing from the held-out corpus.", file=sys.stderr)
        return 1
    print(json.dumps({"smoke_passed": result["smoke_passed"], "paired_packets": result["paired_packets"],
                      "budget": result["budget"]}, indent=2))
    return 0 if result["smoke_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
