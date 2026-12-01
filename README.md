# Referral Packet Verification Engine

A synthetic-data research prototype for reviewing an existing referral packet against multiple medical records. In a care transition, the receiving team can inherit an outdated medication instruction, a missing assistance requirement, or a diagnosis whose context was lost in the handoff. This workspace links those discrepancies to the relevant text so a reviewer can inspect the records and decide whether to revise the packet. [AHRQ transitional care guide](https://www.ahrq.gov/patient-safety/settings/hospital/resource/guide/index.html)

## Run locally

The project uses Node.js 20.9 or newer and Python 3.11 or newer. From the repository root, install the frontend and start Next.js.

```powershell
npm ci
npm run dev
```

From the repository root in a second terminal, install and start the backend. Reuse an existing virtual environment if one is already set up.

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m uvicorn referral_verifier.api:app --host 127.0.0.1 --port 8000
```

Open the [review workspace](http://localhost:3000) or the [FastAPI docs](http://127.0.0.1:8000/docs). The Next.js proxy uses `http://127.0.0.1:8000` by default. Set `REFERRAL_API_URL` in the frontend shell to change it. Review history and drafts are stored locally at `backend/.data/review.sqlite3`. The backend variable `REFERRAL_REVIEW_DB` overrides that location.

## Deploy the public demo

Deploy Next.js and FastAPI with the bundled synthetic fixtures. In the **FastAPI host**, set `REFERRAL_PUBLIC_DEMO=1` and turn off any configured model secrets. Keep the SQLite review database on a writable volume if review history should survive a restart. Set `REFERRAL_API_URL` on the **Next.js host** to the FastAPI origin. The backend blocks external model requests in public demo mode even if a model key is present.

Visitors can use **Rules only** or run the deterministic portions of **V3** and **V4**. A recorded result is labeled **Precomputed** and retains its original timing and token usage. Replay requires the exact original packet and all source inputs, including their hashes, page text, and metadata. Edited drafts run deterministically. If a V1 or V2 result is unavailable for the selected input, the app offers the deterministic modes.

The repository bundles the verified V1 smoke result for **SYN-001 / packet-02.txt**. In public demo mode, select that packet and run **V1** to see the **Precomputed result** label. Use **SYN-001 / packet-04.txt** with **V4** to try a fresh deterministic correction and draft re-verification. The replay catalog is `fixtures/replays/live.json`, with an optional server-side `REFERRAL_DEMO_REPLAY_FILE` override. Keep API keys and credential scratch files out of the deployment. [Gemini pilot and release instructions](docs/EVALUATION.md#bounded-gemini-pilot)

## Try the workflow

1. Select **SYN-001**, **packet-04.txt**, and **V4 Full hybrid**, then run verification.
2. Open **Hydralazine / Frequency**. The workspace highlights exact excerpts in the orders and referral packet and links to the superseded order.
3. Accept the proposal to create a draft, then select **Reverify draft**. Use the **Matched** filter to check the revised frequency.
4. Open **Audit history** and **Compare modes** to inspect the decision, packet version, and per-mode findings and usage. The comparison screen also shows the measured held-out benchmark in its own section.

Use bundled cases or upload approved synthetic PDF, TXT, or JSON files up to 5 MiB each. Uploads are checked against the selected fixture's approved files. The PDF viewer shows page-level extracted text. Sources and original runs are retained when reviewers accept, reject, or edit proposals. Conflicting evidence stays visible for manual review. [Two-minute demo](docs/DEMO_SCRIPT.md)

## Architecture and experiments

The backend preserves page offsets and structured paths on ingestion. The verification engines share result contracts, completeness profiles, and evidence integrity checks. The hybrid modes use typed extraction, supported unit and terminology normalization, identity alignment, and deterministic comparison. V4 adds a source precedence policy and bounded semantic review. The frontend uses persisted FastAPI responses to show evidence, revisions, and local audit events.

| Mode | Extraction | Verification |
| --- | --- | --- |
| V1 | Independent LLM extraction from the original source and packet documents | LLM comparison with structured findings |
| V2 | LLM extraction per document | Deterministic comparison |
| V3 | Rules with LLM fallback for unassessed categories | Deterministic comparison |
| V4 | V3 extraction | Deterministic comparison with source precedence and selective semantic adjudication |
| Rules only | JSON and text rules | Deterministic comparison |

Outside public demo mode, V1 and V2 require a live model. Set `REFERRAL_LLM_MODEL`, `REFERRAL_LLM_CONTEXT_TOKENS`, and `REFERRAL_LLM_API_KEY` or `OPENAI_API_KEY` in the backend shell. V3 and V4 return partial deterministic results when relevant model-dependent work cannot run. Optional environment settings govern endpoint, output format, tokenizer, retry limits, and dated pricing. [Provider configuration](docs/PHASE_3.md#configuration-and-reproduction)

Run a standalone case or prepare and benchmark the expanded corpus from `backend/`.

```powershell
.\.venv\Scripts\python.exe -m referral_verifier.cli syn-001 04 --pipeline v4
.\.venv\Scripts\python.exe -m referral_verifier.evaluation.runner prepare
.\.venv\Scripts\python.exe -m referral_verifier.evaluation.runner run --partition heldout --ablations --repeat-first 8 --output .data/evaluation/heldout
```

The runner pairs architectures on the same inputs and profile, then scores their results against separately generated labels. It exports raw predictions, CSV comparisons, aggregate and per-category metrics, and the frozen protocol. [Evaluation instructions and metric definitions](docs/EVALUATION.md)

## Measured results

The held-out benchmark covered 16 patients, 80 packets, and 2,946 labeled claims. Offline V4 reached **69.6% discrepancy F1**, compared with **57.1%** for V3 offline and rules-only. All three had **86.7% review-trigger recall**. V4 found more strict discrepancies and generated more field-level review alerts. The offline runs were partial and made zero model requests. [Measured benchmark and failure analysis](docs/RESEARCH_REPORT.md#measured-benchmark)

The live Gemini 3.5 Flash-Lite pilot passed its structured-output smoke. It attempted all four modes on **four held-out packets**, covering **148 labeled claims and five discrepancies**. V4 detected **3/5** strictly, versus **1/5** for V3 and **0/5** for V1 and V2 under the frozen scoring. The cap stopped the fifth packet after two modes. This small sample is useful for diagnosing evidence and field alignment. [Gemini pilot results](docs/RESEARCH_REPORT.md#live-gemini-pilot-and-public-deployment)

## Tests

From the repo root, install Chromium for Playwright, run the frontend suites, and check lint and the production build.

```powershell
npx playwright install chromium
npm run test:review
npm run test:e2e
npm run lint
$env:NODE_ENV = "production"
npm run build
```

From `backend/`, run the full backend suite.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider
```

The browser test uses real local Next.js and FastAPI servers plus a temporary SQLite store. Provider failure tests use mock responses. [Reliability results](docs/RESEARCH_REPORT.md#reliability)

## Limits and next work

Use synthetic data only. The prototype has no clinical validation, no real EHR integration, and no claim of HIPAA compliance. Documentation consistency does not establish medical correctness. The local audit log provides a demo review record. Rondo's internal verification architecture is unknown.

Next studies should pair live architectures against the same frozen held-out cases, broaden independently authored document styles, and measure review quality and effort with qualified reviewers. [Research report](docs/RESEARCH_REPORT.md) | [Failure analysis](docs/FAILURE_ANALYSIS.md) | [Engineering summary](docs/ENGINEERING_SUMMARY.md)
