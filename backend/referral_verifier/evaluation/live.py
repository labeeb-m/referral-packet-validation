"""Run a smoke-gated, budgeted Gemini pilot on a fixed synthetic selection."""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from time import perf_counter

from ..pipelines.runner import PipelineMode, run_pipeline, with_ingestion_timing
from ..providers.contracts import OutputMode
from ..replay import ReplayCatalog, ReplayEntry, input_identity, replayable
from ..runtime import (
    FixtureSelectionError, SettingsError, model_config_from_env, provider_name, provider_session,
    public_demo_enabled, select_fixture,
)
from ..schemas.verification import RunStatus
from ..verification.reconciliation import DEFAULT_SOURCE_POLICY
from .budget import BudgetedProvider, Limits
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
SMOKE_PURPOSES = {"extract_source_record", "extract_referral_packet", "compare"}


def _smoke_passed(result) -> bool:
    return (
        replayable(result, PipelineMode.V1)
        and result.status is not RunStatus.FAILED
        and result.token_usage_complete
        and SMOKE_PURPOSES <= {attempt.purpose for attempt in result.attempts if attempt.outcome == "ok"}
        and any(finding.source_evidence and finding.packet_evidence for finding in result.findings)
    )


async def _smoke(args, provider, config):
    start = perf_counter()
    case = select_fixture(*SMOKE)
    ingestion_ms = (perf_counter() - start) * 1000
    result = with_ingestion_timing(await run_pipeline(case, PipelineMode.V1, provider=provider, config=config), ingestion_ms)
    now = _time()
    hashes = input_identity(case)
    passed = _smoke_passed(result) and provider.stopped is None
    _dump(args.output / "smoke.json", {
        "passed": passed, "timestamp_utc": now, "packet_id": SMOKE[1],
        "inputs": hashes, "result": result.model_dump(mode="json"), "budget": provider.report(),
    })
    if passed:
        entry = ReplayEntry.model_validate({
            "mode": PipelineMode.V1, "recorded_at": now, "input_sha256": hashes["sha256"], "result": result,
        })
        (args.output / "replays.json").write_text(
            ReplayCatalog(entries=(entry,)).model_dump_json(indent=2) + "\n", encoding="utf-8",
        )
    print(f"Smoke {'passed' if passed else 'failed'} ({result.status.value}).", flush=True)
    return passed


async def _paired(args, selected, provider, config):
    measured, all_claims, paired = [], [], []
    with (args.output / "predictions.jsonl").open("w", encoding="utf-8") as stream:
        for index, selection in enumerate(selected):
            modes = MODES[index % len(MODES):] + MODES[:index % len(MODES)]
            processed = []
            for mode in modes:
                if provider.stop_reason:
                    break
                item, claims, raw = await _one(
                    args, selection, mode, provider, config, DEFAULT_SOURCE_POLICY,
                    pass_name="first_pass", startup=not any(previous["mode"] == mode for previous in measured),
                )
                measured.append(item)
                all_claims.extend(claims)
                processed.append(mode)
                stream.write(json.dumps(raw, ensure_ascii=False, default=str, separators=(",", ":")) + "\n")
                stream.flush()
            if len(processed) == len(MODES) and not provider.stopped:
                paired.append(selection)
            print(f"Pilot {index + 1}/{len(selected)}: {len(processed)} modes, {provider.requests} requests used.", flush=True)
            if provider.stop_reason:
                break
    _csv(args.output / "packets.csv", measured)
    _csv(args.output / "claims.csv", all_claims)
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
            "paired_packets": sorted(pairs), "attempted_runs": len(measured)}


async def run(args) -> dict:
    if public_demo_enabled():
        raise SettingsError("Public demo mode disables external model requests.")
    if provider_name() != "gemini":
        raise SettingsError("Set REFERRAL_LLM_PROVIDER=gemini for the free-tier pilot.")
    if args.max_requests < 3:
        raise ValueError("The smoke test needs a request budget of at least three.")
    config = model_config_from_env().model_copy(update={
        "max_retries": 0, "tokenizer": "utf8_bytes", "pricing": None, "output_mode": OutputMode.STRICT_SCHEMA,
    })
    args.partition, args.repeat_first, args.pricing_source, args.live = "heldout", None, None, True
    if not (args.dataset / "dataset.json").is_file():
        generate(args.dataset)
    index = json.loads((args.dataset / "dataset.json").read_bytes())
    dataset = {"version": index["version"], "counts": index["counts"], "sha256": digest(args.dataset)}
    available = {(item.case_id, item.packet_id): item for item in selections(args.dataset) if item.partition == "heldout"}
    selected = [available[key] for key in PILOT]
    limits = Limits(args.max_requests, args.max_reserved_tokens, args.max_rpm, args.max_input_tpm)
    protocol = _freeze(args, dataset, list(MODES), config, DEFAULT_SOURCE_POLICY, selected)
    protocol.update({"smoke_selection": SMOKE, "free_project_declared": True})
    async with provider_session() as real_provider:
        args.output.mkdir(parents=True, exist_ok=True)
        if any(args.output.iterdir()):
            raise ValueError("Choose a new or empty output folder so previous results stay intact.")
        provider = BudgetedProvider(real_provider, limits)
        protocol["pilot_limits"] = provider.report()["limits"]
        _dump(args.output / "protocol.json", protocol)
        passed = await _smoke(args, provider, config)
        summary = {
            "dataset": dataset, "partition": "heldout pilot", "protocol": protocol, "smoke_passed": passed,
            "planned_packets": len(selected), "attempted_runs": 0, "paired_packets": [],
            "selected": _selected_info(args.dataset, [], []),
            "modes": {mode: {"unavailable_reason": "The paired phase was not started."} for mode in MODES},
        }
        if passed and not args.smoke_only and not provider.stop_reason:
            summary.update(await _paired(args, selected, provider, config))
        summary.update({"budget": provider.report(), "finished_at_utc": _time()})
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
    except KeyError:
        print("The frozen pilot selection is missing from the held-out corpus.", file=sys.stderr)
        return 1
    print(json.dumps({"smoke_passed": result["smoke_passed"], "paired_packets": result["paired_packets"],
                      "budget": result["budget"]}, indent=2))
    return 0 if result["smoke_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
