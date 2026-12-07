# Phase 3 LLM-only baseline

This phase implements V1, the baseline called for in the Phase 3 brief. The original plan describes it under V1 and the evaluation harness.

## What runs

1. A model extracts observations from the source records and the referral packet in separate requests. Each request contains the exact extracted page text, relevant document metadata, the prototype SNF completeness profile, and a structured response schema.
2. The model compares the independent observations. The comparison includes original pages and observations when both fit. The model interprets terminology, units, chronology, and context, assigns finding statuses, and proposes evidence-supported changes to packet wording for human review.
3. The service validates the response and converts it into the shared `VerificationFinding` contract. The model-facing schema uses concise citation candidates. The service supplies run and finding IDs, document provenance, and verified offsets. The same quote anchoring code can be used by future approaches. It checks provenance. Understanding the meaning of a quoted passage remains a model judgment.

| Location | Purpose |
| --- | --- |
| [pipelines/baseline.py](../backend/referral_verifier/pipelines/baseline.py) | Reusable async service and document-level fallback. |
| [pipelines/baseline_prompts.py](../backend/referral_verifier/pipelines/baseline_prompts.py) | Exact system prompts for extraction and comparison. |
| [pipelines/baseline_contracts.py](../backend/referral_verifier/pipelines/baseline_contracts.py) | Structured model response schemas. |
| [providers](../backend/referral_verifier/providers) | Provider adapter, mock, request budgeting, bounded retries, and telemetry. |
| [verification/evidence.py](../backend/referral_verifier/verification/evidence.py) | Shared evidence checks and exact, same-page recovery when a quote uniquely identifies a span. |
| [schemas/run.py](../backend/referral_verifier/schemas/run.py) | Run outcome, findings, counts, coverage, attempts, usage, cost estimate, and limitations. |
| [cli.py](../backend/referral_verifier/cli.py) and [api.py](../backend/referral_verifier/api.py) | CLI and FastAPI access to bundled synthetic cases. |

## Configuration and reproduction

The current prompt version is `v1-baseline-1.1.0` with fingerprint `672bb666a037a9eac5d4405053e03f9ed6e790bfb6c26ec035492ae566f81c06`. Both prompts include the shared canonical field catalog. V1 grounds legacy collection indexes in validated JSON citation spans and resolves the name separately in each cited role. It preserves unresolved paths and their evidence. A finding with unresolved identity remains uncertain and carries no suggested correction. This pass supports the prototype JSON medication, diagnosis, and allergy lists. It keeps distinct products separate by declining to assign a shared name when the records show conflicting identities or multiple occurrences. Results produced under `v1-baseline-1.0.0` retain their original fingerprint `868a214d5088ad8b36f570a81f7ec8dca7a791a47b871da27f7a5f663842c995`. Results record the prompt fingerprint, profile fingerprint, input document IDs, model settings, and model identifiers reported by the provider. Preserve the code revision and fixture selection alongside benchmark output. Choose a deployment's pinned model identifier when available for a reproducible comparison.

| Environment variable | Setting |
| --- | --- |
| `REFERRAL_LLM_MODEL`, `REFERRAL_LLM_CONTEXT_TOKENS` | Required model ID and its context capacity. |
| `REFERRAL_LLM_API_KEY` | Provider credential. `OPENAI_API_KEY` is the fallback. |
| `REFERRAL_LLM_BASE_URL` | Chat Completions base URL. Defaults to `https://api.openai.com/v1`. |
| `REFERRAL_LLM_MODEL_VERSION` | Optional version label. Use the provider-reported version ID if it differs from the requested model and is covered by the configured rate. |
| `REFERRAL_LLM_OUTPUT_MODE` | `strict_schema` by default. Use `json_object` or `text` with deployments that need a schema in the system message. Local validation applies to all modes. |
| `REFERRAL_LLM_MAX_OUTPUT_TOKENS` | 8,192 by default. Configure within the selected model's output and context limits. |
| `REFERRAL_LLM_TOKENIZER`, `REFERRAL_LLM_CONTEXT_RESERVE_TOKENS` | Defaults to a conservative UTF-8 byte estimate and a 256-token overhead allowance. Install the optional `tokenizers` extra and set the matching tiktoken encoding when available. |
| `REFERRAL_LLM_TIMEOUT_SECONDS`, `REFERRAL_LLM_MAX_RETRIES`, `REFERRAL_LLM_MAX_ATTEMPTS_PER_RUN` | Defaults to a 60-second per-attempt timeout, one retry, and a maximum of 36 attempts per run. |
| `REFERRAL_LLM_PRICING` | Optional JSON with `model`, `as_of`, `input_usd_per_million`, and `output_usd_per_million`. An estimate requires matching model identifiers and complete reported usage. The estimate treats all input tokens at the configured standard rate. |

The adapter uses the configured Chat Completions endpoint with no tools and requests `store: false`. Strict schemas and JSON mode depend on provider support. [Chat Completions reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) · [Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs)

## Run a synthetic case

From the repository root in PowerShell, use the existing backend virtual environment or create one first.

```powershell
Set-Location backend
.venv/Scripts/python.exe -m pip install -e ".[test]"
```

Set the required model and credential variables in the current shell. Use case and packet IDs from the bundled `fixtures/inputs` manifests.

```powershell
.venv/Scripts/python.exe -m referral_verifier.cli syn-001 02
.venv/Scripts/python.exe -m uvicorn referral_verifier.api:app --host 127.0.0.1 --port 8000
```

From a second shell with the server running:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/synthetic-cases/syn-001/packets/02/verify"
```

The CLI exits with 0 for complete, 2 for partial, and 1 for failed or invalid selection. The API returns a structured run for all completed attempts, including partial and failed outcomes. Unknown fixtures return 404, invalid documents 422, and missing configuration 503. The reusable service accepts an ingested case whose caller has already established that every input is synthetic. Neither entry point loads expected findings.

## Coverage and failure behavior

- If the records cannot fit as a group, the model extracts by whole document. Before sending each request, the service estimates input size, checks the response budget, and reserves context overhead. Providers can still enforce a different limit. A single oversized document is recorded as unprocessed, and material from readable documents remains available.
- The comparison prefers original pages plus observations. It can use the validated observation ledger alone or original pages alone when the combined prompt does not fit. `comparison_input` records the selected mode. Per-document coverage distinguishes material represented in comparison from original characters supplied directly to that step. An unprocessed document or unreadable page prevents a complete run. If no comparison representation fits, the partial run preserves extraction coverage.
- Invalid JSON and schema violations may be retried within the attempt budget. A fabricated, wrong-role, ambiguous, or missing required citation can downgrade a finding to uncertain and remove its correction. A unique exact quote on the cited page can recover an incorrect or omitted offset. Unsupported claims and omissions established only from incomplete coverage are downgraded. Uncertainty from genuine conflicting clinical documentation can appear in a complete run.
- Usage comes from the provider when reported. Token estimates for context budgeting are separate. An unanswered or unreported request leaves run-level usage incomplete, with known counts retained. Mock results always identify themselves as mocks and carry no estimated cost.

## Verification performed

The full offline backend suite passed with **75 tests**. It exercised structured and fallback requests, malformed JSON and schema violations, fabricated and missing citations, timeout and API errors, usage and cost accounting, context limits, partial verification, CLI and API fixture selection, and role separation for instruction-like text embedded in a synthetic record. The prompt-injection test checks message construction and scripted behavior. A live API credential was absent, so no live-model smoke test or accuracy measurement was performed. Finding counts describe model classifications. Accuracy requires separate ground-truth evaluation.
