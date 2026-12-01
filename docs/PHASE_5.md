# Phase 5 review workspace

Referral Verify is a local synthetic-data research prototype. The workspace uses the bundled fictional cases and the existing verification engines through FastAPI.

## Local setup

Install the frontend packages from the repository root.

```powershell
npm ci
```

Start the backend in its own terminal.

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m uvicorn referral_verifier.api:app --host 127.0.0.1 --port 8000
```

Use the existing virtual environment if it is already present. Start Next.js from the repo root in a second terminal.

```powershell
npm run dev
```

Open [the workspace](http://localhost:3000). For a different backend address, set `REFERRAL_API_URL` in the Next.js terminal. The default SQLite database is `backend/.data/review.sqlite3`. Set `REFERRAL_REVIEW_DB` in the backend terminal to use another local file.

Live model modes use the configuration documented in [Phase 3](PHASE_3.md). V3 and V4 can show the deterministic portion of a run with partial coverage when the provider is unavailable. Rules only runs without a provider.

## Try the review flow

1. Select **SYN-001 · Medication reconciliation**, **packet-04.txt**, and **V4 · Full hybrid**. Start verification.
2. Select the **Hydralazine · Frequency** discrepancy. Source and packet viewers open the cited pages and highlight the exact excerpts. The finding also links to the earlier, superseded source order.
3. Accept the correction or edit the proposed value and save it. This creates a new packet draft. Rejection and unresolved notes are recorded as audit events.
4. Select **Reverify draft**. Filter the new run to **Matched** to inspect the updated frequency. Previous runs and packet versions can be opened independently.
5. Open **Audit history** to see the reviewer, note, decision, original and proposed values, run and finding IDs, timestamp, and packet version. Use **Compare modes** to run multiple engines against the displayed packet version.

## Implementation

- The Next.js workspace displays source records, referral text, and findings in three desktop panes with a stacked layout on smaller screens. It uses verification responses for status totals, run warnings, token usage, cost, findings, and exact highlights.
- A same-origin Next.js route forwards review requests to FastAPI. The review API exposes the fixture catalog, bounded upload intake, workspace snapshots, runs, and audit events. The CLI and existing verification endpoint remain available for synthetic fixture runs.
- Uploads accept PDF, UTF-8 TXT, and JSON up to 5 MiB per file through the existing ingestion limits. An uploaded file must match the bytes of an approved file for the selected synthetic case and role. The workspace fills the rest of the input set from its trusted fixture bundle.
- SQLite stores the original extracted-text snapshots, each draft, saved verification runs, and append-only review events. Accepting or editing a suggestion creates a version and records the audit event in one transaction. A stale workspace version or ambiguous text anchor produces a conflict so the reviewer can reopen or reverify the latest draft.
- Evidence highlighting checks the quote against its exact span and translates Python code-point offsets for JavaScript. The review API keeps each run associated with its input version.
- The comparison view reports each mode’s actual classifications, runtime, requests, reported tokens, estimated cost, and uncertain findings. Measured benchmark metrics require the independent evaluation work in Phase 6.

## Limits

PDF viewers use extracted text and page numbers. PDF-derived drafts are text snapshots. JSON edits require an unambiguous scalar or supported dose object. A documented omission can be added as a visible draft field, with deterministic re-reading for supported field shapes. Ambiguous packet anchors and unsupported structured replacements require manual review. The local audit trail uses a demo reviewer identifier supplied in the workspace. Review completion is a documentation activity and does not authorize clinical care or discharge.


## Validation performed

| Check | Result |
| --- | --- |
| Targeted pytest review workflow and existing FastAPI endpoint compatibility | 5 passed |
| Vitest findings filters and exact-span highlighting | 3 passed |
| Playwright with real local Next.js and FastAPI, plus a temporary SQLite database | 1 passed |
| ESLint on the changed frontend source, tests, and test configuration | Passed |
| Next.js production build and TypeScript check | Passed with `NODE_ENV=production` |

The browser journey loaded an approved file, exercised a provider configuration error, displayed a partial V4 run, navigated source and packet highlights, accepted the correction, inspected audit history, reverified the draft, and compared two modes. The revised field was matched. The pytest checks also covered rejection, manual edits, unresolved notes, a supported addition, persistence across app instances, and unapproved uploads. The browser run used the real deterministic backend path with empty model credentials. The omission test used scripted model responses to exercise coverage-dependent behavior.

Run the targeted checks from the appropriate directories.

- From `backend/`, run `.venv/Scripts/python.exe -m pytest -q tests/test_review_workflow.py tests/test_baseline_interfaces.py::test_fastapi_endpoint_runs_the_fixture_baseline_with_offline_provider`.
- From the repo root, run `npm run test:review` and `npm run test:e2e`. Install Chromium with `npx playwright install chromium` if it is absent.
- For a production build from a shell configured for development, set `$env:NODE_ENV = "production"` for the build invocation and run `npm run build`.

Full regression suites, broader browser coverage, live model checks, and benchmarking are deferred to Phase 6. Next.js generated its managed feedback section in AGENTS.md during the local browser check.
