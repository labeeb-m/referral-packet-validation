# Evaluation protocol

## Release measurements

The [release snapshot](benchmark-release.json) contains the final offline development and held-out regression runs, the four-packet final Gemini comparison, and historical audit references. The [research report](RESEARCH_REPORT.md) gives denominators, telemetry completeness, semantic routing counts and limitations. The earlier snapshots in this guide remain historical evidence.

Use the local runner with provider access off and a fresh output path to reproduce the final offline settings. From `backend/`, after preparing the dataset:

```powershell
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition development --ablations --output .data/evaluation/repro-dev
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition heldout --ablations --output .data/evaluation/repro-heldout
```

The final live run used `final-live-01` with a 60-request cap, a 3,000,000-token reservation cap, 6 requests per minute, and 200,000 input tokens per minute. The recorded execution used two allowed retries, a 180-second request timeout and a 900-second packet timeout. The exact paired IDs and input digests, model settings, prompt hashes, and frozen protocol hashes are in the release snapshot. Smoke and cap-interrupted work are included in budget accounting. The per-mode comparison uses only the four paired packets. Private model transcripts, detailed predictions, and checkpoint databases stay in the ignored local output directories.

## Questions and frozen design

The primary question is whether hybrid verification preserves or improves discrepancy detection while reducing compute, latency, and human review. The runner records a 0.05 absolute strict F1 margin as a descriptive comparison threshold, without a powered non-inferiority design. Secondary questions concern extraction coverage, support for cited evidence, and which architectural components account for observed changes.

The corpus defines 24 fictional patients and five packet instances per patient. It includes 127 source document instances and 120 packets, or 247 input file instances. Across the corpus there are 116 distinct source file contents and 117 distinct packet file contents by SHA-256. The generator's per-patient distinct source count sums to 124 because some generic notes are shared across patients. Across the full corpus there are 4,427 packet-level field labels and 9,802 document/field extraction labels when repeated sources are included for each paired packet. The 8 development patients contribute 40 packets and 1,481 field labels. The 16 held-out patients contribute 80 packets and 2,946 field labels. Patient identifiers and packet variants stay within one partition. Shared layouts and corruption templates span the two partitions.

The generator writes inference inputs under `inputs/` and labels under `labels/` in its output. The runner passes only loaded documents and the common completeness profile to inference. It loads labels for scoring after the run. Gold labels derive from authored source facts, a separate declaration of each packet operation and expected outcome, and matching source and packet spans. Five explicit fixture checks independently assert labels and replay the corresponding offsets. Full independent double annotation and clinician validation were outside this study. [Corpus definition](../backend/referral_verifier/evaluation/corpus.py) | [Gold and split generator](../backend/referral_verifier/evaluation/dataset.py)

Inputs include UTF-8 notes, native-text PDF, prototype JSON and selected FHIR R4 structures. Cases include clean, single-error, and multi-error packets, multiple identifiers in one record, duplicate and stale records, conflicting source facts, long notes and embedded prompt-like distractors. The operations cover identity, medication dose/units/route/frequency/form/status/omissions, diagnosis context, allergies, functional assistance, duplicates, omissions and supported equivalents. Invalid citations are assessed separately in a controlled probe. Unlabeled optional assertions remain outside the gold denominator.

The runner records the exact corpus hash, engine and evaluator hashes, environment, full selection, mode list, source policy, completeness profile, configured model and pricing provenance in `protocol.json` before inference. It rotates mode order within each packet. The reference experiment used the development split to check the tooling, then froze this configuration before scoring the held-out split. Use `--expect-protocol` to require the same bytes and settings. Run metadata also records prompt identifiers per result. [Protocol implementation](../backend/referral_verifier/evaluation/runner.py)

## Reproduce

Run from `backend/` with the virtual environment installed as described in the [README](../README.md).

```powershell
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner prepare
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition development --output .data/evaluation/development
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition heldout --ablations --repeat-first 8 --output .data/evaluation/heldout
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --mode rules --case eval-009 --limit 2 --output .data/evaluation/subset
```

Use a new output directory for each execution. `--mode all` is the default. `--case` is repeatable. `--limit` caps the paired packet selections. `--packet-timeout` bounds asynchronous verification per architecture and packet after local ingestion. Run `--help` on either subcommand for the full option list. For a bounded live run, configure all architectures with the same deployment, context capacity, and execution parameters before enabling model calls.

```powershell
$env:REFERRAL_LLM_MODEL = "<provider model ID>"
$env:REFERRAL_LLM_CONTEXT_TOKENS = "<actual context limit>"
# Set REFERRAL_LLM_API_KEY or OPENAI_API_KEY in this shell using your normal secret workflow.
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --live --partition heldout --limit 2 --packet-timeout 180 --output .data/evaluation/live-smoke
```

To record estimates, set `REFERRAL_LLM_PRICING` to the provider's model-specific JSON rates with an `as_of` date and give the runner `--pricing-source` with a direct link or rate-card identifier. The runner records no estimate if rates, their source, or usable provider usage are absent. The CLI's packet cap and provider timeout/retry limits bound the scope of an authorized live study. [Provider configuration](PHASE_3.md)

| Export | Contents |
| --- | --- |
| `protocol.json` | Frozen engine, dataset and run configuration |
| `predictions.jsonl` | Raw results, attempts, timing, coverage, and extraction observations |
| `packets.csv` | Status and costs per run, with workload and extraction counts |
| `claims.csv` | One row per gold field, packet, mode, and pass, with expected and predicted labels, evidence checks, and triage buckets |
| `summary.json` | Aggregate and per-category metrics, confusion matrices, variability, and unavailable modes |
| `report.md` | Overview of the measured comparison |
| `evidence_probe.json` | Citation validation and blind-acceptance control with `--ablations` |

## Bounded Gemini pilot

Use a Google AI Studio project on the Free tier with billing disabled. The pilot uses only bundled synthetic records. Google lists free-tier input and output for Gemini 3.5 Flash-Lite. The project dashboard determines the current model-specific request and token quotas. [Model and context](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite) · [Pricing](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) · [Rate limits](https://aistudio.google.com/docs/rate-limits)

From `backend/` in PowerShell, use the hidden prompt to set the key for this terminal. Choose caps at or below the available project quota. Use a fresh output directory on each explicitly authorized run.

```powershell
$env:REFERRAL_LLM_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Gemini API key" -AsSecureString)).Password
$env:REFERRAL_LLM_PROVIDER = "gemini"
$env:REFERRAL_LLM_MODEL = "gemini-3.5-flash-lite"
$env:REFERRAL_LLM_CONTEXT_TOKENS = "1048576"
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.live --free-project --output .data/evaluation/gemini-pilot --max-requests 60 --max-reserved-tokens 3000000 --max-rpm 6 --max-input-tpm 200000
```

For a smoke-only run add `--smoke-only`. The smoke uses `syn-001 / 02` and requires structured source extraction, packet extraction, comparison, complete usage reporting, and at least one finding with both source and packet evidence. Source interpretation can still be uncertain. Gemini uses `generateContent` with a JSON Schema and validates the returned object with the same local schemas as OpenAI. [Gemini structured output](https://aistudio.google.com/docs/structured-output)

The five held-out packets were selected by fixture characteristics before live model results. Architectures are rotated within each packet.

| Packet | Selection characteristic |
| --- | --- |
| eval-009 / 01 | Clean control |
| eval-011 / 03 | Stale medication order |
| eval-014 / 04 | Conflicting functional evidence and omission |
| eval-021 / 05 | Long source, identity discrepancy, and unsupported narrative |
| eval-023 / 04 | Allergen substitution and omission |

The budget covers both phases. The runner reserves estimated input plus the full output cap before each request and paces provider dispatch against configured RPM and input TPM. Reservations use UTF-8 bytes plus context overhead as a conservative local estimate. The runner reconciles actual usage when returned and halts if it exceeds a reservation. A quota or access error, or a non-retryable HTTP 400 or 422 provider request rejection, stops further live requests. Output reservations exclude unsent attempts. Packet timing includes client-side pacing and cannot be interpreted as unthrottled model latency.

Outputs include the frozen protocol, `smoke.json`, raw predictions and exact input hashes, packet and claim CSVs, and the aggregate report. Paired metrics use packets where all four mode attempts fit within the budget. Interrupted attempts still appear in the raw export. The report records requests sent separately from attempts blocked before dispatch and whether the provider supplied usage. The pilot uses no configured paid token rates. A fixed five-packet pilot can demonstrate compatibility and expose failure modes. Its sample cannot establish comparative accuracy.

The December 1, 2026 run in `backend/.data/evaluation/gemini-pilot-02` passed the smoke with three Gemini requests. It saved 18 held-out mode attempts, of which 16 covered four complete V1–V4 pairs with 148 labeled claims and five discrepancies. The fifth packet contributed two attempts before the 60-request cap. One HTTP 503 left V2 token usage incomplete. The measured summary and the smoke plus all 18 mode attempts are bundled in portable files. The detailed CSVs and extraction traces remain in the local run directory. [Measured snapshot and protocol](gemini-pilot.json) · [Run archive](gemini-pilot-runs.jsonl)

Set `REFERRAL_PUBLIC_DEMO=1` for keyless deployment. The included `fixtures/replays/live.json` contains the passing V1 smoke. The release check matched the original input and per-document hashes and verified every stored citation against its referenced source or packet. Edited drafts and different packets cannot reuse that run. Keep the broader local output directory and all provider keys out of the deployment.

### Retry and resume a live pilot

The pilot allows one transient retry per model request by default. Set `--max-retries 0` to disable retries or choose up to three. The delay starts at 0.2 seconds and doubles for each additional retry. Each dispatch reserves another request and estimated input plus maximum output tokens and passes through the same RPM and input TPM checks. The pilot stops on provider quota, credential, and invalid-request errors. `--request-timeout SECONDS` sets the per-call deadline after pacing. `--packet-timeout` bounds a paired mode run, including retry delays and quota waits.

Start a new pilot from `backend/` with the Gemini configuration above.

```powershell
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.live --free-project --output .data/evaluation/pilot-reliable --max-requests 60 --max-reserved-tokens 3000000 --max-rpm 6 --max-input-tpm 200000 --max-retries 2 --request-timeout 90 --packet-timeout 420
```

To start paired evaluation in a new directory with a compatible smoke from another run, pass its `smoke.json`. Keep that file alongside the original `protocol.json`.

```powershell
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.live --free-project --output .data/evaluation/pilot-reused --reuse-smoke .data/evaluation/prior-run/smoke.json --max-requests 60 --max-reserved-tokens 3000000 --max-rpm 6 --max-input-tpm 200000 --max-retries 2 --request-timeout 90 --packet-timeout 420
```

Reuse checks the exact smoke inputs, dataset hash, provider and model configuration, V1 prompt and response schema fingerprint, completeness profile, and all stored evidence anchors. The protocol records the source artifact and protocol digests and permitted differences such as retry count, timeout, or budget. The reused smoke consumes no requests from the new run's budget.

To resume the first example after interruption, use the same output folder and settings with `--resume`.

```powershell
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.live --free-project --output .data/evaluation/pilot-reliable --resume --max-requests 60 --max-reserved-tokens 3000000 --max-rpm 6 --max-input-tpm 200000 --max-retries 2 --request-timeout 90 --packet-timeout 420
```

The checkpoint retains completed packet/mode results, smoke-gate decisions, recent dispatch times, and all spent reservations. A mode interrupted in flight can start over, and the original reservation still counts even when usage is unavailable. Failed or partial modes whose execution finished under the configured policy remain part of the experiment. Explicit changes to the request, token, and rate ceilings are recorded per invocation. The provider quota, access, and request rejection stops stay recorded on resume. Earlier runs without a checkpoint can supply a compatible smoke artifact.

The pilot saves model output text before schema or citation validation and records citation rejections in `checkpoint.sqlite3`. On an orderly exit it also exports them to `diagnostics.jsonl`, linked to predictions by diagnostic ID. The records include model output and citation details for synthetic material. They omit API headers, prompts, hidden reasoning, and provider HTTP error bodies. Configured API keys and recognized key formats are redacted before persistence. An abrupt process exit can leave the JSONL export stale. The journal is the resume source.

## Metric definitions

- **Verification.** Join predictions to stable field and entity keys. Collapse duplicate predictions. Conflicting predicted statuses become `AMBIGUOUS_OUTPUT`, with a review trigger if any of the emitted statuses would trigger review. A missing emission becomes `NO_FINDING`. Gold explicitly allows silence on designated optional or inapplicable fields for exact status scoring. Such fields still count in coverage.
- **Discrepancies.** Contradicted, missing and unsupported count as strict positives. Exact class agreement contributes separately to status accuracy over all gold fields. Precision is strict TP divided by strict TP plus strict FP. Strict recall is TP divided by all gold issues. F1 combines those values. Review-trigger recall also credits explicitly uncertain outputs for gold issues, without granting strict detection credit. Abstention rate is uncertain predictions divided by all gold fields. Also report the fraction of gold uncertain fields correctly identified, and explicit and decisive coverage.
- **Packet metrics.** A clean packet has no gold strict issue. A known clean-packet review false alarm is a review trigger on at least one gold matched or inapplicable claim. A correctly uncertain field can require review on a clean packet. The quiet-corrupted rate counts corrupted packets with a non-failed run and no emitted review trigger. A separate issue-level packet rate detects whether any true issue was routed to review and includes failed runs in its denominator.
- **Extraction.** Join assessment by document and canonical field. A labeled field emitted as a fact counts for presence precision, recall, and F1. A labeled field missing from extraction counts as a false negative. Claims outside the labeled field scope are counted separately. Exact and normalized value agreement require the extracted values for a field to agree with the independently authored value. Value and evidence accuracy on extracted fields divide by the number of matched field identities. Document extraction failure means a labeled document yielded none of its labeled fields. These are extraction measures even when a later stage changes the final finding.
- **Evidence and workload.** Evidence integrity checks exact quotes and locations. Attribution requires valid overlapping gold spans in the relevant source and packet where those gold spans exist. For recorded source conflicts the match requires all gold source documents. Count one review item per distinct field, including out-of-scope fields in workload totals. Count false alarms and unsupported correction suggestions where gold supports a judgment. These are workload proxies. The experiment did not time people.
- **Failure attribution.** Reasons and extraction outcomes identify diagnostic buckets for missing or incorrect extraction, normalization, alignment, source reconciliation, deterministic comparison, semantic adjudication, or invalid attribution. These buckets guide review and may combine interacting causes.
- **Timing and usage.** Local elapsed time includes ingestion and inference and excludes scoring, ground-truth loading and JSON/CSV writes. Median uses all first-pass observations. The inclusive P95 requires 20 or more observations. Startup is the first observation for each mode within one process. Warm repeats are reported separately, with no verifier cache enabled and no assumed provider cache control. Report actual usage, retained attempts, deterministic fractions, and processing failure and incomplete rates. A benchmark-level deadline can cancel requests before run telemetry is returned, so request totals are a lower bound when a deadline is hit. Pricing is explicitly unavailable when a comparable live rate cannot be determined.

## Ablations and scope

The lexical comparison ablation bypasses value normalization after typed extraction. It retains normalized identities, typed status, and effective-time parsing. The temporal ablation bypasses source precedence. The semantic ablation bypasses selective model adjudication while retaining the other V4 stages. Replacing rules with model-only extraction requires a live provider. The citation control passes valid and malformed references to the shared integrity check and compares acceptance against a blind control. Its bypass is confined to the probe. [Measured findings and limitations](RESEARCH_REPORT.md)
