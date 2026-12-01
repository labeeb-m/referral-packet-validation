"""Command line for paired synthetic evaluation and portable benchmark exports."""

import argparse
import asyncio
import csv
import json
import os
import platform
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import httpx
import pymupdf
import pydantic

from ..ingestion.documents import IngestionError
from ..pipelines.runner import PipelineMode, run_pipeline, with_ingestion_timing
from ..pipelines.trace import observe_verification
from ..providers.chat import ChatProvider
from ..providers.contracts import ProviderError
from ..runtime import SettingsError, _provider_url, model_config_from_env
from ..schemas.completeness import SNF_PROFILE
from ..verification.reconciliation import DEFAULT_SOURCE_POLICY, SourcePolicy
from .ablations import ABLATIONS, run_ablation
from .dataset import DEFAULT_ROOT, digest, generate, inputs_for, labels_for, selections
from .evidence_probe import run_probe
from .observations import serial_observation, traces
from .scoring import score_packet
from .summary import markdown, summarize


PROTOCOL_VERSION = "paired-synthetic-1"
MODEL_REQUIRED = {"v1", "v2", "v4-no-rules"}
ROOT = Path(__file__).resolve().parents[1]


def _time() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha(files) -> str:
    signature = sha256()
    for path in sorted(files):
        signature.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        signature.update(sha256(path.read_bytes()).digest())
    return signature.hexdigest()


def _dump(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def _csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    keys = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                key: json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, (dict, list)) else value
                for key, value in row.items()
            })


def _freeze(args, dataset: dict, plan: list[str], config, source_policy, selections_to_run) -> dict:
    return {
        "protocol_version": PROTOCOL_VERSION,
        "frozen_at_utc": _time(),
        "dataset_version": dataset["version"],
        "dataset_sha256": dataset["sha256"],
        "engine_sha256": _sha(path for path in ROOT.rglob("*.py") if "evaluation" not in path.parts),
        "evaluation_sha256": _sha((ROOT / "evaluation").glob("*.py")),
        "partition": args.partition,
        "selection": [
            {"case_id": item.case_id, "packet_id": item.packet_id} for item in selections_to_run
        ],
        "architectures": plan,
        "provider_enabled": args.live,
        "provider_url": _provider_url() if config else None,
        "model": config.model_dump(mode="json") if config else None,
        "pricing_source": args.pricing_source if config and config.pricing else None,
        "source_policy": source_policy.model_dump(mode="json"),
        "completeness_profile": SNF_PROFILE.model_dump(mode="json"),
        "packet_timeout_seconds": args.packet_timeout,
        "repeat_first": args.repeat_first,
        "comparable_f1_margin": 0.05,
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "pydantic": pydantic.__version__, "pymupdf": pymupdf.VersionBind,
                        "httpx": httpx.__version__},
    }


async def _evaluate(case, mode, provider, config, policy):
    if mode in ABLATIONS:
        return await run_ablation(case, mode, provider, config, policy)
    return await run_pipeline(case, PipelineMode(mode), provider=provider, config=config, source_policy=policy)


def _counts(result) -> dict:
    timings = result.metrics
    coverage = result.coverage
    return {
        "input_tokens": result.reported_usage.input_tokens, "output_tokens": result.reported_usage.output_tokens,
        "llm_requests": len(result.attempts), "deterministic_extractions": timings.deterministic_extractions,
        "extractions": timings.deterministic_extractions + timings.llm_extractions,
        "deterministic_verifications": timings.deterministic_verifications, "verifications": len(result.findings),
        "processed_characters": sum(doc.extracted_characters for doc in coverage),
        "available_characters": sum(doc.available_characters for doc in coverage),
        "compared_characters": sum(doc.compared_characters for doc in coverage),
        "original_characters_compared": sum(doc.original_characters_compared for doc in coverage),
    }


async def _one(args, selection, mode, provider, config, policy, *, pass_name: str, startup: bool):
    began = perf_counter()
    case, result = None, None
    stages = {}
    failure = None
    try:
        case = inputs_for(args.dataset, selection)
        ingestion_ms = (perf_counter() - began) * 1000
        with observe_verification(stages.__setitem__):
            result = with_ingestion_timing(await asyncio.wait_for(
                _evaluate(case, mode, provider, config, policy), timeout=args.packet_timeout
            ), ingestion_ms)
    except IngestionError as error:
        failure = f"ingestion:{error.code}"
    except ProviderError as error:
        failure = f"provider:{error.code}"
    except TimeoutError:
        failure = "evaluation_packet_deadline"
    elapsed = (perf_counter() - began) * 1000

    # Labels are loaded after inference. No label object enters a request or pipeline.
    truth = labels_for(args.dataset, selection)
    observations = traces(stages)
    scored, rows = score_packet(result or SimpleNamespace(findings=()), case, truth, observations)
    labels = {"mode": mode, "pass": pass_name, "case_id": selection.case_id, "packet_id": selection.packet_id}
    corrupted = any(row["issue"] for row in rows)
    packet = {
        **labels, **scored, "startup_sample": startup,
        "run_status": result.status.value if result else "FAILED",
        "elapsed_ms": elapsed, "failure": failure,
        "cost": str(result.estimated_cost_usd) if result and result.estimated_cost_usd is not None else None,
        "usage_complete": result.token_usage_complete if result else (provider is None),
        "performance": _counts(result) if result else {},
        "corrupted": corrupted, "any_review": bool(scored["workload"]["review_fields"]),
        "issue_review": any(row["issue"] and row["review_trigger"] for row in rows),
        "clean_strict_alarm": not corrupted and any(
            row["strict_trigger"] and row["expected"] in {"MATCHED", "NOT_APPLICABLE"} for row in rows
        ),
        "clean_review_alarm": not corrupted and any(row["false_alarm"] for row in rows),
    }
    raw = {
        **labels, "failure": failure, "timestamp_utc": _time(),
        "run": result.model_dump(mode="json") if result else None,
        "observations": [serial_observation(item) for item in observations],
    }
    return packet, [{**labels, **row} for row in rows], raw


def _selected_info(dataset_root: Path, selected, rows) -> dict:
    cases = {item.case_id for item in selected}
    files = 0
    for key in cases:
        loaded = json.loads((dataset_root / "inputs" / key / "manifest.json").read_bytes())
        files += len(loaded["source_records"])
    labels = {(row["case_id"], row["packet_id"], row["field"]) for row in rows}
    return {"patients": len(cases), "source_documents": files, "packets": len(selected), "claims": len(labels)}


def _variability(first_rows: list[dict], repeat_rows: list[dict]) -> dict:
    stable = {(row["case_id"], row["packet_id"], row["field"]): row["predicted"] for row in first_rows}
    changed = sum(
        stable[row["case_id"], row["packet_id"], row["field"]] != row["predicted"]
        for row in repeat_rows
    )
    return {"repeated_claims": len(repeat_rows), "changed_statuses": changed}


def _live_settings(args):
    if not args.live:
        return None, None
    api_key = (os.environ.get("REFERRAL_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise SettingsError("Live evaluation requires REFERRAL_LLM_API_KEY or OPENAI_API_KEY.")
    config = model_config_from_env()
    if config.pricing and not args.pricing_source:
        config = config.model_copy(update={"pricing": None})
        print("Price source unspecified. The live report will use token counts without estimated cost.")
    return config, api_key


async def _experiment(args, selected, plan, dataset, protocol, provider, config, policy) -> dict:
    raw_path = args.output / "predictions.jsonl"
    measured, all_rows = [], []
    runnable = [mode for mode in plan if provider or mode not in MODEL_REQUIRED]
    seen = set()
    passes = [("first_pass", selected)]
    if args.repeat_first:
        passes.append(("warm_repeat", selected[:args.repeat_first]))
    with raw_path.open("w", encoding="utf-8", newline="\n") as stream:
        for pass_name, packets in passes:
            for index, selection in enumerate(packets):
                # Rotate order to reduce systematic position effects within each packet.
                offset = index % len(runnable)
                for mode in runnable[offset:] + runnable[:offset]:
                    packet, rows, raw = await _one(
                        args, selection, mode, provider, config, policy,
                        pass_name=pass_name, startup=mode not in seen,
                    )
                    seen.add(mode)
                    measured.append(packet)
                    all_rows.extend(rows)
                    stream.write(json.dumps(raw, ensure_ascii=False, default=str, separators=(",", ":")) + "\n")
                if (index + 1) % 20 == 0:
                    print(f"{pass_name}: {index + 1}/{len(packets)} packets", flush=True)
    mode_results = {}
    for mode in plan:
        record = {}
        for pass_name, _ in passes:
            items = [item for item in measured if item["mode"] == mode and item["pass"] == pass_name]
            if items:
                rows = [row for row in all_rows if row["mode"] == mode and row["pass"] == pass_name]
                record[pass_name] = summarize(items, rows)
        if not record:
            record["unavailable_reason"] = "This architecture or ablation requires live model extraction."
        if record.get("warm_repeat"):
            record["repeat_variability"] = _variability(
                [row for row in all_rows if row["mode"] == mode and row["pass"] == "first_pass"],
                [row for row in all_rows if row["mode"] == mode and row["pass"] == "warm_repeat"],
            )
        mode_results[mode] = record
    _csv(args.output / "packets.csv", measured)
    _csv(args.output / "claims.csv", all_rows)
    first = [row for row in all_rows if row["pass"] == "first_pass"]
    probe = run_probe(inputs_for(args.dataset, selected[0])) if args.ablations else None
    if probe:
        _dump(args.output / "evidence_probe.json", probe)
    return {
        "dataset": dataset, "partition": args.partition, "protocol": protocol,
        "finished_at_utc": _time(), "selected": _selected_info(args.dataset, selected, first),
        "modes": mode_results, "evidence_probe": probe,
    }


async def run(args) -> dict:
    index = json.loads((args.dataset / "dataset.json").read_bytes())
    dataset = {"version": index["version"], "counts": index["counts"], "sha256": digest(args.dataset)}
    selected = [item for item in selections(args.dataset)
                if args.partition in ("all", item.partition)
                and (not args.case or item.case_id in args.case)]
    if args.limit:
        selected = selected[:args.limit]
    if not selected:
        raise ValueError("No packets match the requested evaluation selection.")
    plan = [mode.value for mode in PipelineMode] if args.mode == "all" else [args.mode]
    if args.ablations:
        plan = list(dict.fromkeys([*plan, *ABLATIONS]))
    config, api_key = _live_settings(args)
    if not config and all(mode in MODEL_REQUIRED for mode in plan):
        raise ValueError("The selected mode requires a configured live provider. Use --live or select a local mode.")
    policy = SourcePolicy.model_validate_json(args.source_policy.read_bytes()) if args.source_policy else DEFAULT_SOURCE_POLICY
    protocol = _freeze(args, dataset, plan, config, policy, selected)
    if args.expect_protocol:
        frozen = json.loads(args.expect_protocol.read_bytes())
        keys = set(protocol) - {"frozen_at_utc"}
        if any(frozen.get(key) != protocol[key] for key in keys):
            raise ValueError("The selected inputs, engine, environment, or settings differ from the frozen protocol.")
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        raise ValueError("Use a new or empty output directory to preserve existing benchmark records.")
    _dump(args.output / "protocol.json", protocol)
    if config:
        async with httpx.AsyncClient(
            base_url=_provider_url(), headers={"Authorization": f"Bearer {api_key}"}, follow_redirects=False
        ) as client:
            summary = await _experiment(args, selected, plan, dataset, protocol, ChatProvider(client), config, policy)
    else:
        summary = await _experiment(args, selected, plan, dataset, protocol, None, None, policy)
    _dump(args.output / "summary.json", summary)
    (args.output / "report.md").write_text(markdown(summary), encoding="utf-8")
    return summary


def _positive(raw: str) -> int:
    number = int(raw)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("--dataset", type=Path, default=DEFAULT_ROOT)
    benchmark = commands.add_parser("run")
    benchmark.add_argument("--dataset", type=Path, default=DEFAULT_ROOT)
    benchmark.add_argument("--output", type=Path, required=True)
    benchmark.add_argument("--mode", choices=["all", *PipelineMode, *ABLATIONS], default="all")
    benchmark.add_argument("--partition", choices=("heldout", "development", "all"), default="heldout")
    benchmark.add_argument("--case", action="append")
    benchmark.add_argument("--limit", type=_positive, help="maximum paired packet selections")
    benchmark.add_argument("--packet-timeout", type=_positive, default=120)
    benchmark.add_argument("--repeat-first", type=_positive, help="repeat the first N selections separately")
    benchmark.add_argument("--ablations", action="store_true")
    benchmark.add_argument("--live", action="store_true")
    benchmark.add_argument("--pricing-source")
    benchmark.add_argument("--source-policy", type=Path)
    benchmark.add_argument("--expect-protocol", type=Path)
    args = cli.parse_args(argv)
    try:
        if args.command == "prepare":
            print(json.dumps(generate(args.dataset), indent=2))
        else:
            summary = asyncio.run(run(args))
            print(json.dumps({"selected": summary["selected"], "output": str(args.output)}, indent=2))
    except (OSError, ValueError, SettingsError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
