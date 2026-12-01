# Referral Packet Verification Engine

A hybrid AI verification engine that compares referral packets against original medical records, detects discrepancies and missing information, and proposes evidence-backed corrections for human review.

The project explores whether combining deterministic programming with selective LLM usage can improve documentation reliability while reducing token consumption, latency, and unnecessary manual review during patient handoffs.

**[Live Demo](https://rondo-demo-six.vercel.app/)** | [Research Report](docs/RESEARCH_REPORT.md) | [Engineering Summary](docs/ENGINEERING_SUMMARY.md) | [Evaluation](docs/EVALUATION.md)

> The demo uses synthetic patient data and runs without external LLM calls. The backend is hosted on Render's free tier, so the first request after inactivity may take about a minute.

## Key findings

Two experiments were conducted: a larger offline benchmark and a smaller live pilot using Gemini 3.5 Flash-Lite.

| Metric | Result |
| --- | ---: |
| Held-out referral packets | 80 |
| Synthetic patients in held-out set | 16 |
| Labeled claims in held-out set | 2,946 |
| Offline discrepancy F1 (rules-only vs. V4) | 57.1% → 69.6% |
| Offline V4 review-trigger recall | 86.7% (52/60) |
| Live pilot token reduction (V4 vs. V1) | 67.9% |
| Live pilot API request reduction (V4 vs. V1) | 50% |
| Live V4 review-trigger recall | 100% (5/5) |

The live pilot covered only four fully paired packets. These findings are preliminary and do not establish general superiority over LLM-only verification. The detailed results and limitations are documented below.

## Motivation

During hospital discharge, a receiving facility relies on referral packets to understand a patient's medical history, medications, functional status, and care requirements. Information can be omitted, become outdated, or lose important context when transferred between records.

This project was inspired by my research into [Rondo](https://hellorondo.com/) and its discharge coordination workflow. Rather than recreate referral packet generation or facility placement, I focused on an independent verification step that helps reviewers identify and resolve documentation inconsistencies before a handoff.

The objective is not to make clinical decisions, but to reduce the effort required to locate supporting evidence and review potential errors. See the [AHRQ transitional care guide](https://www.ahrq.gov/patient-safety/settings/hospital/resource/guide/index.html) for background on care transitions.

## Try the live demo

### 1. Verify and correct an outdated medication instruction

1. Open the [live application](https://rondo-demo-six.vercel.app/).
2. Select **SYN-001**, **packet-04.txt**, and **V4 Full hybrid**.
3. Run verification and open **Hydralazine / Frequency**.
4. Inspect the highlighted source and packet excerpts, including the superseded order.
5. Accept the suggested correction to create a separate draft, then select **Reverify draft**.
6. Use the **Matched** filter to inspect the revised frequency. Open **Audit history** to see the recorded decision and packet version.

### 2. Explore a recorded LLM verification

Select **SYN-001**, **packet-02.txt**, and **V1**. This loads a genuine, previously executed Gemini result, clearly labeled **Precomputed**, with its original findings, citations, token usage, and runtime.

### 3. Compare approaches

Open **Compare modes** to inspect per-mode findings and usage, along with the measured held-out benchmark. Live model calls are disabled on the public deployment. Rules-only verification and the deterministic portions of V3 and V4 execute fresh.

## Core functionality

- Independent extraction from multiple source records and an existing referral packet.
- Detection of contradictions, missing information, unsupported claims, and uncertainty.
- Medication identity alignment, unit normalization, terminology matching, and source reconciliation.
- Side-by-side document review with exact supporting text and competing evidence.
- Evidence-backed correction proposals with accept, reject, and edit controls.
- Versioned referral packet drafts, re-verification, and local review history.
- Comparison of five verification approaches through a shared evaluation framework.

Supported inputs include bundled synthetic cases and approved synthetic PDF, TXT, and JSON files up to 5 MiB each. Uploaded files are checked against the selected fixture's approved inputs. Text PDFs are displayed through page-level text extraction.

## Architecture

```mermaid
flowchart TD
    A[Original medical records] --> C[Document ingestion]
    B[Referral packet] --> C
    C --> D[Independent information extraction]
    D --> E[Typed observations and source references]
    E --> F[Normalization and entity alignment]
    F --> G[Deterministic verification and source reconciliation]
    G --> H{Semantic review needed?}
    H -->|Yes, provider enabled| I[Selective LLM verification]
    H -->|No or provider unavailable| J[Findings and coverage status]
    I --> J
    J --> K[Evidence validation]
    K --> L[Human review and draft correction]
```

The diagram summarizes the full hybrid (V4) workflow. Other modes use different extraction and verification strategies. When model-dependent checks cannot run, the system preserves available findings and reports incomplete coverage.

### Verification approaches

| Mode | Extraction | Verification |
| --- | --- | --- |
| **V1: LLM-only** | Independent LLM extraction from source and packet documents | LLM comparison with structured findings |
| **V2** | LLM extraction per document | Deterministic comparison |
| **V3** | Rules with LLM fallback for unassessed categories | Deterministic comparison |
| **V4: Full hybrid** | Same as V3 | Deterministic comparison, source precedence, and selective semantic verification |
| **Rules only** | JSON and text rules | Deterministic comparison without model calls |

All approaches share result contracts, completeness profiles, and evidence integrity checks. V4 uses document authority, encounter information, and effective dates to distinguish applicable records from stale instructions. Unresolved conflicts remain visible to the reviewer.

### Tech stack

| Component | Technology |
| --- | --- |
| Frontend | Next.js, React, TypeScript |
| Backend | Python, FastAPI, Pydantic |
| Document processing | PyMuPDF, text and JSON parsers |
| Local persistence | SQLite |
| LLM providers | Gemini and OpenAI |
| Testing | pytest, frontend unit tests, Playwright |
| Deployment | Vercel (frontend), Render (backend) |

See [Architecture](docs/ARCHITECTURE.md) for more details.

## Evaluation and measured results

The synthetic corpus contains 24 patients, 127 source document instances, and 120 referral packets. Eight patients were used for development and 16 for held-out evaluation. Expected findings were derived from authored source facts and controlled packet changes, stored separately from inference inputs, and spot-checked against source spans. Patient variants stay within the same partition.

### Offline benchmark

The held-out set includes 80 packets, 2,946 labeled claims, and 60 known discrepancies. No live model provider was configured for this experiment, so all measured runs were partial and made zero model requests.

| Metric | Rules only / V3 offline | V4 offline |
| --- | ---: | ---: |
| Explicit discrepancies detected | 24/60 | 32/60 |
| Strict precision (labeled scope) | 100% | 100% |
| Strict recall | 40.0% | 53.3% |
| Strict F1 | 57.1% | **69.6%** |
| Review-trigger recall | 86.7% | 86.7% |
| Review items | 371 | 384 |
| Known review false alarms | 101 | 114 |
| Median local runtime | 249 / 244 ms | 243 ms |

Strict detection requires an explicit discrepancy classification. Review-trigger recall also counts true discrepancies routed to human review through uncertainty.

**What the experiments showed:**

- Source reconciliation identified eight additional medication discrepancies. Disabling it reduced V4 F1 to 57.1%.
- Bypassing normalized value comparison reduced F1 to 44.1% and introduced 46 strict false positives.
- V4 improved strict detection but generated additional review items and false alarms. Reduced reviewer workload has not been established.
- Functional omissions, narrative claims, medication duplicates, and some allergy conflicts remain challenging.

### Live Gemini pilot

A separate experiment used Gemini 3.5 Flash-Lite with the same model settings across V1 through V4. Four held-out packets from four patients, containing 148 labeled claims and five known discrepancies, were fully paired. The configured 60-request cap interrupted the fifth planned packet, which was excluded from the paired comparison.

| Metric | V1 | V2 | V3 | V4 |
| --- | ---: | ---: | ---: | ---: |
| Explicit discrepancies detected | 0/5 | 0/5 | 1/5 | **3/5** |
| Strict F1 | 0% | 0% | 33.3% | **75.0%** |
| Review-trigger recall | 20% | 20% | 100% | 100% |
| API requests | 12 | 25 | 6 | 6 |
| Reported input tokens | 100,072 | 67,728 | 38,674 | 38,674 |
| Reported output tokens | 31,391 | 57,236 | 2,821 | 3,512 |
| Median observed runtime | 32.9 s | 69.4 s | 9.9 s | 10.8 s |
| Complete runs | 0/4 | 0/4 | 2/4 | 3/4 |

On this sample, V4 used 67.9% fewer reported tokens and 50% fewer API requests than V1. It explicitly detected three discrepancies and routed the other two to review through uncertainty.

These results should be interpreted cautiously. V1 had evidence validation and field-key alignment problems, one V2 provider request failed and returned no usage, and timing includes quota pacing. The sample is too small to establish comparative accuracy or a production cost or latency advantage.

[Full research report](docs/RESEARCH_REPORT.md) | [Evaluation protocol](docs/EVALUATION.md) | [Failure analysis](docs/FAILURE_ANALYSIS.md) | [Offline benchmark data](docs/heldout-benchmark.json) | [Live pilot data](docs/gemini-pilot.json)

## Run locally

Requirements: Node.js 20.9 or newer and Python 3.11 or newer.

From the repository root, install and start the frontend:

```powershell
npm ci
npm run dev
```

In a second terminal, start the backend. Reuse your existing virtual environment if available.

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m uvicorn referral_verifier.api:app --host 127.0.0.1 --port 8000
```

- Review workspace: [http://localhost:3000](http://localhost:3000/)
- FastAPI documentation: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

The frontend proxy defaults to `http://127.0.0.1:8000`. Override it with `REFERRAL_API_URL` if needed. Review history and drafts are stored in `backend/.data/review.sqlite3`, with an optional `REFERRAL_REVIEW_DB` override.

### Optional live LLM configuration

Outside public demo mode, V1 and V2 require a configured model. V3 and V4 can return partial deterministic findings when model-dependent checks are unavailable.

Set the following variables in the backend environment:

| Variable | Purpose |
| --- | --- |
| `REFERRAL_LLM_PROVIDER` | Provider selection, such as `gemini` |
| `REFERRAL_LLM_MODEL` | Model identifier |
| `REFERRAL_LLM_CONTEXT_TOKENS` | Model context capacity |
| `REFERRAL_LLM_API_KEY` | Provider API key (`OPENAI_API_KEY` is also supported for OpenAI) |

See [Provider configuration](docs/PHASE_3.md#configuration-and-reproduction) and the [Gemini pilot instructions](docs/EVALUATION.md#bounded-gemini-pilot) for supported options, structured output, and quota controls. Keep credentials out of source control.

## Reproduce the evaluation

From `backend/`, run a standalone synthetic case or generate and evaluate the corpus:

```powershell
.\.venv\Scripts\python.exe -m referral_verifier.cli syn-001 04 --pipeline v4
.\.venv\Scripts\python.exe -m referral_verifier.evaluation.runner prepare
.\.venv\Scripts\python.exe -m referral_verifier.evaluation.runner run --partition heldout --ablations --repeat-first 8 --output .data/evaluation/heldout
```

The runner pairs approaches on identical inputs, scores findings against separately stored labels, and exports raw predictions, CSV comparisons, aggregate metrics, and the frozen evaluation protocol. Use a fresh output directory for each run.

For the quota-bounded live experiment, follow the [Gemini pilot protocol](docs/EVALUATION.md#bounded-gemini-pilot). Live experiments require a provider key and may consume API quota or credits.

## Tests

From the repository root:

```powershell
npx playwright install chromium
npm run test:review
npm run test:e2e
npm run lint
$env:NODE_ENV = "production"
npm run build
```

From `backend/`:

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider
```

Browser tests use local Next.js and FastAPI servers with a temporary SQLite database. Provider failure tests use mocked responses. See the [reliability results](docs/RESEARCH_REPORT.md#reliability).

## Public demo deployment

The public deployment is designed to avoid recurring LLM API costs.

| Service | Configuration |
| --- | --- |
| FastAPI backend (Render) | `REFERRAL_PUBLIC_DEMO=1`, with model credentials unset |
| Next.js frontend (Vercel) | `REFERRAL_API_URL` set to the deployed FastAPI origin |

The backend blocks external model calls in public demo mode, even if a provider key is present. Include the bundled synthetic fixtures and `fixtures/replays/live.json` in the deployment.

Recorded results can only be replayed for exact matching source documents and packet inputs, including hashes, text, and metadata. Modified drafts use fresh deterministic verification. If a recorded V1 or V2 result is unavailable, the application offers deterministic modes instead.

The replay catalog can be overridden using the server-side `REFERRAL_DEMO_REPLAY_FILE` variable. A writable persistent volume is required if SQLite review history needs to survive a host restart. Keep API keys, credential scratch files, and local run directories out of the deployment.

## Limitations and next steps

This is an independent synthetic-data prototype, not a clinically validated system. It has no real EHR integration or claim of HIPAA compliance. Documentation consistency does not establish medical correctness or discharge readiness. The local review history is not a production-grade compliance audit system. Rondo's internal verification architecture is unknown.

The next steps are to improve detection of functional omissions and narrative claims, strengthen medication entity alignment and duplicate reporting, conduct a larger paired live evaluation, and test independently authored document layouts. Evaluation with qualified reviewers would also be necessary to establish whether the system reduces actual review time and improves review quality.

For more detail, see the [research report](docs/RESEARCH_REPORT.md), [engineering summary](docs/ENGINEERING_SUMMARY.md), and [failure analysis](docs/FAILURE_ANALYSIS.md).
