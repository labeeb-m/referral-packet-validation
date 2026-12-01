# Phase 2 shared ingestion and schemas

This phase follows the implementation brief, which calls the ingestion, schemas, evidence, and fixture work Phase 2. The approved plan groups this foundation under contracts and ingestion. The backend exposes Python entry points so future pipeline variants can share the same inputs and results.

## What changed

| Location | Implementation |
| --- | --- |
| [backend/pyproject.toml](../backend/pyproject.toml) | Python package with Pydantic, PyMuPDF, and an optional pytest dependency. |
| [backend/referral_verifier/ingestion](../backend/referral_verifier/ingestion) | In-memory document and case ingestion, precise JSON token and page evidence resolution, and an input-only synthetic fixture loader. |
| [backend/referral_verifier/schemas](../backend/referral_verifier/schemas) | Immutable document snapshots, typed observations for the seven clinical categories and individual summary claims, evidence references, finding and run statuses, and the configurable SNF profile. |
| [fixtures/inputs](../fixtures/inputs) and [fixtures/expected](../fixtures/expected) | Three fictional patient cases with 14 packet selections and independently written baseline referrals. An unreadable packet exercises explicit ingestion failure. Expected findings and corruption descriptions live separately from the loader's input tree. |
| [backend/tests](../backend/tests) | Offline tests for parsing, offsets, metadata, limits, schema validation, fixture loading, and source immutability. |

The clinical contracts borrow the distinctions between medication product and dose, condition status and context, and explicit no-known-allergies and missing information. The project uses its own Pydantic schema. [HL7 C-CDA to FHIR mappings](https://www.hl7.org/fhir/us/ccda/en/conceptMaps.html)

## Entry points

- Use `ingest_case(case_id, source_records, referral_packet)` with immutable `DocumentInput` bytes and optional known metadata. `DocumentInput.from_path` performs a bounded file read. Use `ingest_document` when only one role is needed.
- Use `make_evidence(document, location, ...)` to capture a verified quote and `verify_evidence(document, evidence)` to check a reference against a snapshot. PDF and text span offsets count Unicode code points, start at zero, and exclude the end. Pages start at one. Text and JSON have one logical page. JSON locators accept RFC 6901 pointers and resolve to original tokens, including preserved escapes and numeric spelling.
- Import `SNF_PROFILE` from `referral_verifier.schemas.completeness` as the example policy. Pydantic can load another profile from JSON. A conditional field stays conditional when the relevant fact is unknown. This is a prototype profile.
- Each canonical field is a tuple of typed observations. This allows multiple citations for one observation and separate observations when values conflict. Empty tuples mean no observations are present. The state of an observation distinguishes a documented value, explicit absence, unknown, not documented, not applicable, and extraction failure.

## Assumptions and limits

- Each case has at least one source and one referral packet. Known patient or encounter identifiers must agree. Missing identifiers remain unknown. Document IDs are stable for the role, original filename, content hash, and resolved metadata. The original bytes are excluded from serialized snapshots.
- Plain text and JSON are UTF-8, with an optional byte-order mark. Structured JSON accepts an object or an array. For JSON objects, recognized keys in a top-level metadata object can supply document metadata. Caller-supplied metadata can fill gaps. Conflicting JSON and caller metadata raise an error. Text and PDF clinical metadata comes from the caller when available. PDF creation time may come from native metadata. No upload timestamp is treated as a clinical event.
- Defaults are 5 MiB per document, 16 documents per case, 100 pages per PDF, and 5,242,880 extracted characters per document. Limits are configurable. Unsupported, oversized, or unreadable documents raise typed errors. Mixed PDFs retain their page positions and expose pages without text via `pages_without_text`. A PDF with no extractable text raises an explicit error. OCR, table reconstruction, and pixel highlights are deferred. [PyMuPDF text extraction](https://pymupdf.readthedocs.io/en/latest/page.html)
- Evidence checks establish exact location and quotation. Interpretation of whether a quote supports a clinical claim belongs to later verification work. This phase supplies reusable models and in-memory ingestion. It does not persist artifacts or expose an HTTP endpoint.
- Expected findings are fixture labels for future evaluation. The tests validate corpus loading and label shape, so their results measure the foundation rather than verifier accuracy.

## Running the tests

From the repository root on Windows PowerShell:

```powershell
Set-Location backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[test]"
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider
```

Executed the full backend suite on Windows with Python 3.13.1, Pydantic 2.11.10, PyMuPDF 1.28.2, and pytest 9.1.1. **45 tests passed in 2.26 seconds.** The run used only synthetic documents and required no provider credentials.
