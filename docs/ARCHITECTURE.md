# Architecture

The repository has one Next.js App Router frontend and one FastAPI backend. The browser uses a same-origin Next.js proxy. FastAPI owns verification, document versions, review state and model credentials. This keeps parsing and evaluation independent of the UI.

| Location | Responsibility |
| --- | --- |
| `app/page.tsx`, `app/components/review/` | Main reviewer workspace, source and packet viewers, findings, drafts, comparison and audit history |
| `app/api/review/[...segments]/route.ts`, `lib/` | Server-side HTTP forwarding and typed frontend client |
| `backend/referral_verifier/api.py`, `review/` | FastAPI entry point, review routes, SQLite persistence and draft handling |
| `backend/referral_verifier/ingestion/`, `schemas/` | Synthetic input validation, exact page snapshots, JSON pointers and Pydantic contracts |
| `backend/referral_verifier/extraction/`, `normalization.py` | Structured/text rules, model extraction, typed observations and value normalization |
| `backend/referral_verifier/verification/` | Entity alignment, comparison, reconciliation, semantic routing, citation integrity and suggestions |
| `backend/referral_verifier/pipelines/`, `providers/` | V1?V4 and rules runner, model adapters, structured responses, timeout and retry handling |
| `backend/referral_verifier/evaluation/` | Corpus generator, frozen run protocol, scoring, ablations, budget and resume support |
| `backend/tests/`, `tests/` | Backend pytest suite, Vitest utilities and Playwright workflow |
| `fixtures/inputs/`, `fixtures/expected/`, `fixtures/replays/` | Synthetic inputs, separate expected development findings and exact-input historical replays |
| `docs/` | Design, research report, compact release benchmark and historical snapshots |

## Verification path

1. Ingestion checks format, size, readability, patient/encounter association where available, and the allowlisted inputs for the review workflow. It preserves the original bytes and page text. Supported formats are UTF-8 text, JSON, and PDFs with extractable text. Incomplete extraction remains visible.
2. V1 reads original documents with model extraction and comparison. V2 uses model extraction followed by deterministic comparison. V3 adds structured and text rules with model fallback for unassessed scope. V4 adds scoped source reconciliation, eligible semantic adjudication and evidence-backed draft proposals. Rules-only provides a deterministic comparator.
3. The comparator aligns stable entities and normalizes compatible terms and units. V4 considers effective time, reviewed source authority and explicit supersession. Product identity, conflicting evidence and missing coverage can block a decisive classification.
4. All architectures validate evidence against immutable text. Quotation recovery requires a unique grounded location. V4 may call a model with bounded evidence excerpts, and the response references catalog IDs. The shared result has status, coverage, warnings, provenance, model configuration and attempt telemetry.
5. The reviewer inspects the finding, records a decision and optionally edits a separate packet revision. Re-verification creates a distinct run and gives the reviewer a way to inspect the original findings and review events.

## Deployment and research boundaries

The browser proxy reads the server-side `REFERRAL_API_URL`. Set `REFERRAL_PUBLIC_DEMO=1` on the backend to block provider access. V3, V4 and rules can execute fresh deterministic work. V1 or V2 replay requires an exact synthetic input and a matching catalog entry. The shipped replay is a historical V1 smoke, and modified drafts cannot use it.

Evaluation labels stay separate from inference inputs. The offline runner and the budgeted live runner retain frozen metadata, detailed results and diagnostics in ignored local directories. Only compact aggregates and synthetic digests are published as the release snapshot. Prior benchmark files and the demo replay retain their original provenance.

[Setup](../README.md#run-locally) ? [Engineering summary](ENGINEERING_SUMMARY.md) ? [Research report](RESEARCH_REPORT.md)
