# Referral Packet Verification Engine

A synthetic-data portfolio project that checks an existing hospital-to-skilled-nursing referral packet against its source records. It flags conflicting, missing, unsupported, and uncertain information, then shows the reviewer the exact excerpts behind each finding. Reviewers can revise a separate packet draft and verify it again.

[Public demo](https://rondo-demo-six.vercel.app/) ? [Research report](docs/RESEARCH_REPORT.md) ? [Architecture](docs/ARCHITECTURE.md) ? [Benchmark data](docs/benchmark-release.json)

## Why build this?

A referral condenses several records into one handoff. A reviewer may have to search orders, allergy records, and therapy notes to determine whether a discrepancy reflects a stale value, a missing qualifier, or genuinely conflicting evidence. This project tests whether combining deterministic checks with selective language-model work can improve that review workflow. It is an independent experiment inspired by public discharge-coordination workflows.

## What it does

- Ingests bundled or allowlisted synthetic PDF, UTF-8 text, and JSON files up to 5 MiB each. PDFs use extracted page text.
- Keeps original records and packet versions intact. Findings link to checked text offsets or JSON pointers.
- Shows discrepancies, unknowns, competing records, and processing gaps. Reviewers can accept, reject, or edit a suggestion, re-verify a draft, and inspect its SQLite history.
- Runs independently through the browser workspace, FastAPI, or the backend CLI.

### Two-minute demo

1. Choose **SYN-001**, **packet-04.txt**, and **V4 Full hybrid**. Verify and open **Hydralazine / Frequency**.
2. Inspect the applicable and superseded orders. Accept the documentation correction, choose **Reverify draft**, and check **Matched** and **Audit history**.
3. For a historical LLM replay, select **SYN-001**, **packet-02.txt**, and **V1**. This is the bundled December 1, 2026 Gemini smoke result. The UI labels it **Precomputed** and shows zero live requests.
4. **Compare modes** can compare runs on one packet and shows archived benchmark snapshots. The final release results are in the table below and in the research report.

## Architecture and evolution

Next.js, React, and TypeScript provide a source-linked reviewer workspace. FastAPI owns document ingestion, verification and model credentials. Pydantic defines the result and observation contracts, PyMuPDF extracts text, and SQLite stores runs, review decisions and draft versions.

| Mode | Extraction | Verification |
| --- | --- | --- |
| V1 | Model reads source and packet independently | LLM comparison with a structured response |
| V2 | Model extracts typed observations | Deterministic alignment, normalization and comparison |
| V3 | JSON and text rules, with a model for unassessed scope | Deterministic comparison |
| V4 | Same extraction as V3 | Deterministic comparison with source precedence, bounded semantic adjudication where eligible, and review-only correction proposals |
| Rules only | JSON and text rules | Deterministic comparison without a model |

The engine preserves original values and normalizes comparable terms and units. It uses document authority, effective time and explicit supersession to resolve scoped record conflicts. Citation validation checks provenance for every architecture. Ambiguous identities, contradictory evidence and incomplete coverage can leave a finding uncertain. The evaluation runner freezes input and configuration hashes, tracks provider attempts and token budgets, and checkpoints completed work for resumption. [Technical design](docs/ARCHITECTURE.md) ? [Evaluation protocol](docs/EVALUATION.md)

## Final measured results

The reproducible corpus contains 24 fictional patients, 127 source document instances, 120 packets and 4,427 labeled claims. The offline regression selection included **80 packets from 16 previously inspected patients** and 2,946 claims, with zero model requests. The final Gemini pilot compared all four modes on **four packets from four patients** with 148 claims and five labeled discrepancies.

| Result | Measurement |
| --- | --- |
| Offline V4 strict F1, prior audit to final | 69.6% ? 66.7% |
| Offline V4 review-trigger recall | 86.7% ? 91.7% (52 ? 55 of 60) |
| Offline V4 known false review alarms | 114 ? 60 |
| Offline V4 review evidence judged to overlap gold | 61.1% ? 76.7% |
| Offline extraction field coverage, V3/V4 | 98.2% ? 99.4% |
| Final live strict F1, V1 / V2 / V3 / V4 | 25.0% / 0% / 33.3% / 75.0% |
| Final live V4 model requests on the same four packets | 6 versus 19 for V1. All six were extraction calls. |

V4 caught three of five live discrepancies explicitly and routed all five to review. All four V4 runs completed, while all four V1 runs were partial and one V1 request lacked token usage. In the offline regression, the verifier flagged a newly detected duplicate and kept more conflicted allergy findings uncertain. Strict F1 fell even as false review alarms decreased. These results describe synthetic experiments and workload proxies. Live cost savings, clinical performance, and reviewer time savings remain unmeasured. [Full results and denominators](docs/RESEARCH_REPORT.md)

## Run locally

Use Node.js 20.9+ and Python 3.11+. From the repository root:

```powershell
npm ci
npm run dev
```

In a second PowerShell, start the backend in the same checkout:

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
$env:REFERRAL_PUBLIC_DEMO = "1"
.\.venv\Scripts\python.exe -m uvicorn referral_verifier.api:app --host 127.0.0.1 --port 8000
```

Open **http://localhost:3000/** for the workspace and **http://127.0.0.1:8000/docs** for the API. The frontend uses a server-side proxy with `REFERRAL_API_URL` defaulting to `http://127.0.0.1:8000`. SQLite defaults to `backend/.data/review.sqlite3`. Set `REFERRAL_REVIEW_DB` to override it.

The keyless setup supports fresh Rules, V3 and V4 deterministic work and exact-input historical replay. For a separately authorized synthetic model experiment, use a backend shell with public demo mode disabled and configure the backend-only `REFERRAL_LLM_PROVIDER`, `REFERRAL_LLM_MODEL`, `REFERRAL_LLM_CONTEXT_TOKENS`, and `REFERRAL_LLM_API_KEY` settings described in the [provider and evaluation guide](docs/EVALUATION.md#bounded-gemini-pilot).

### Tests and offline reproduction

From the repository root, run `npm run test:review`, `npm run lint`, or `npm run build`. Install Chromium with `npx playwright install chromium` before `npm run test:e2e`.

From `backend/`, run:

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider
.\.venv\Scripts\python.exe -B -m referral_verifier.cli syn-001 04 --pipeline v4
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner prepare
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition development --ablations --output .data/evaluation/repro-dev
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition heldout --ablations --output .data/evaluation/repro-heldout
```

Use fresh output directories. The final release check passed **186 backend tests**. The evaluation runner and scorer keep detailed exports local. The repository retains [aggregate results and reproducibility metadata](docs/benchmark-release.json).

## Deploy the keyless demo

| Service | Settings |
| --- | --- |
| FastAPI on Render | Use the repository root so `fixtures/` is available. Build with `python -m pip install -e ./backend`. Start with `python -m uvicorn referral_verifier.api:app --host 0.0.0.0 --port $PORT`. Set `REFERRAL_PUBLIC_DEMO=1` and leave provider keys unset. |
| Next.js on Vercel | Use the repository root and set the server-side `REFERRAL_API_URL` to the deployed FastAPI origin. |

Deploy the tracked synthetic fixtures and `fixtures/replays/live.json`. Replay matching includes document content, text, and metadata hashes. Edited drafts use deterministic verification. Deployments with an ephemeral filesystem lose local review state on restart. Use a writable persistent volume and `REFERRAL_REVIEW_DB` if the demo needs to preserve that state. Keep credentials, databases and run scratch directories out of Git.

## Scope

This prototype uses synthetic data only and has no clinical validation, EHR integration, or claim of HIPAA compliance. It checks documentation consistency. Clinical correctness, discharge readiness, and production audit compliance are outside its scope. Rondo?s internal verification architecture is unknown.

[Engineering summary](docs/ENGINEERING_SUMMARY.md) ? [Demo script](docs/DEMO_SCRIPT.md) ? [Failure analysis](docs/FAILURE_ANALYSIS.md)
