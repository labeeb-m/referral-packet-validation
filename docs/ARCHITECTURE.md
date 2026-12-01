# Architecture

## Current repository

The project is a Create Next App scaffold. The root App Router uses app/page.tsx, app/layout.tsx, and app/globals.css. The layout loads Geist and Geist Mono with next/font. TypeScript is strict with an @/* root alias and generated Next.js types. ESLint uses a flat configuration with Next Core Web Vitals and TypeScript rules. The npm scripts are dev, build, start, and lint.

Installed packages include Next.js 16.4.6, React and React DOM 19.3.0, Tailwind CSS and its Turbopack loader 4.3.3, TypeScript 5.9.3, and ESLint 9.39.5. The project uses package-lock.json. Local tools reported Node 24.13.0, npm 11.6.2, and Python 3.13.1. The Next config enables Cache Components, partial prefetching, experimental agent feedback, and a Turbopack CSS rule. The scaffold has no backend, persistence, API, fixtures, or test harness. The installed Next guides establish App Router and default Server Component conventions. Consult the applicable installed guides before implementing routing, caching, and tests. Keep the generated AGENTS.md block intact.

## Proposed layout

    app/                        Next.js routes and reviewer UI
    lib/                        Typed frontend client
    tests/                      Vitest and Playwright
    backend/
      pyproject.toml            Python and test dependencies
      referral_verifier/
        api/                    FastAPI endpoints
        schemas/                Pydantic contracts
        ingestion/              Validate files and extract page text
        extraction/             Rules and model-based extraction
        normalization/          Canonical representations
        reconciliation/         Evidence timing and conflicts
        verification/           Findings, evidence checks, and suggestions
        pipelines/              Independently runnable variants
        providers/              Configurable model adapter
        storage/                SQLite and immutable local artifacts
        evaluation/             Dataset runner, scoring, and reporting
      tests/                    pytest unit and integration tests
    fixtures/                   Synthetic case manifests and separate gold labels
    docs/                       Product, architecture, and phase documentation

Keep Next.js at the root and run one local FastAPI application. FastAPI owns domain logic, persisted state, and model credentials. The front end consumes a typed HTTP contract derived from Pydantic/OpenAPI and uses interactive client components for uploads and decisions. Prefer same-origin forwarding for the local browser UI if it handles multipart bodies and timeouts on the installed Next.js version. Keep run and document responses out of shared caches. Start with bounded synchronous execution. Revisit background processing if measured request times warrant it. A vector store, separate worker service, and authentication infrastructure are outside the initial design.

## Pipeline and result

| Stage | Responsibility |
| --- | --- |
| Ingestion | Validate file type, size, count, and readability. Assign immutable versions and roles. Support UTF-8 text and text PDFs through PyMuPDF. Report encrypted, corrupt, and image-only input as failures or coverage gaps. |
| Extraction | Process source and packet roles independently. Emit observations with category, field or claim, original value, qualifiers, timing, and evidence. Track extraction coverage. |
| Normalization | Apply conservative aliases and formats for comparable values. Keep original wording and flag ambiguous dates, names, and units. |
| Reconciliation | Group observations by patient, episode, and claim. Keep observation time distinct from document time. Apply narrow source and field precedence rules and retain unresolved competing evidence. |
| Verification | Produce findings, assess evidence, and propose wording only when the evidence supports it. An assessed record that provides no support can yield an unsupported finding. A coverage gap yields uncertainty about the affected claim. |
| Evaluation | Run a selected variant on fixed inputs. Score the common results against gold labels unavailable to the pipelines. |

| Variant | Approach |
| --- | --- |
| V1 | Model-based extraction for each role, followed by model-led interpretation, normalization, and verification. |
| V2 | Model-based structured extraction for each role with deterministic normalization and comparison. |
| V3 | Rules, parsers, and dictionaries extract predictable observations. A model handles declared gaps or narrative inputs. Comparison is deterministic. |
| V4 | Hybrid extraction and deterministic comparison with targeted semantic checks, evidence validation, temporal and source reconciliation, and explicit uncertainty. |
| Rules-only | Rules extraction and deterministic comparison with zero model calls wherever supported. |

The API and evaluation CLI call a shared runner with a selected variant. Every variant owns its run and provider calls. A versioned result records the case, input versions, variant and configuration, status, coverage, diagnostics, findings, and telemetry. Findings include an ID, category, field or claim, outcome, reason, observations, evidence, and optional proposed wording. Distinguish match, discrepancy, omission, unsupported, and uncertain. Use reasons for stale values, duplicates, and lost qualifiers.

Reference immutable page text by document version, one-based page or logical text page, and character range. Validate matching text spans mechanically for every variant and record rejected references. V4 adds targeted checks that the quote supports the claim in context, including subject, negation, qualifiers, and timing. Keep competing excerpts visible. Patient or episode ambiguity blocks affected comparisons and suggestions.

Use SQLite for run metadata, validated results, and append-only review events. Keep immutable bytes and page snapshots in an ignored local data directory outside the static tree. Finalize run state and results consistently. Use idempotency keys and expected decision revisions for safe retries and concurrent edits. Record run and finding IDs, local reviewer label, event time, action, proposal snapshot, and edited wording or optional reason when supplied.

## Risks and assumptions

- PDF reading order and table structure can degrade extraction. Test representative fixtures and surface partial coverage. Defer OCR and pixel-level highlighting while measuring the effect of those gaps.
- Terminology and source timing can make equivalent statements appear contradictory. Version normalization and precedence rules, preserve originals, and abstain on ambiguous values. Validate which document types and effective dates can supersede earlier observations.
- Models can invent facts, misread qualifiers, or follow document instructions. Pass document content as data, give models no tools, validate structured outputs, and limit requests and retries. Keep provider keys and raw document text out of telemetry.
- Rules may lower cost while increasing misses across layouts. Measure coverage, errors, cost, latency, and review burden together. Record provider failures and usage from attempts where available.
- Validate whether to begin with bundled synthetic fixtures before accepting custom fictional uploads. Agree on required fields and qualifiers, reportable omissions, representative PDF layouts, attribution and retention, and upload/runtime limits. Check Windows wheels and Next multipart behavior before committing to tooling. Confirm model budget and evaluation targets before paid or held-out runs.
