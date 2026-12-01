# Implementation plan

Implementation begins after the project owner reviews this plan.

| Phase | Work | Acceptance criteria |
| --- | --- | --- |
| 0. Plan review | Document the scaffold, scope, architecture, and milestones. Review the proposed decisions. | All four planning documents are available. The generated Next block is intact. Application work awaits review. |
| 1. Contracts and ingestion | Establish FastAPI, Pydantic, pytest, a synthetic case manifest, an initial labeled fixture set, and text and PDF ingestion. | One or more records and exactly one packet ingest with distinct roles, stable versions, and verifiable page text spans. Oversized, corrupt, or unreadable inputs produce explicit errors or coverage gaps. The offline suite runs without provider credentials. |
| 2. V1 and evaluation harness | Add a configurable provider and offline fake, independent per-role extraction, model verification, a shared CLI, scoring, and telemetry. | V1 runs directly and yields valid results and exact evidence refs. Tests exercise input isolation, provider errors, invalid output, timeouts, and gold label isolation. |
| 3. V2 comparison | Normalize structured model output and compare it deterministically across the seven initial categories. | Fixtures cover every finding type, equivalent values, missing qualifiers, duplicates, stale values, and explicit negation. V1 and V2 run independently on identical inputs. |
| 4. Reviewer workflow | Add the Next.js intake, run, findings, and evidence views. Persist decisions in SQLite. | Playwright covers an end-to-end synthetic run, evidence inspection, accept/reject/edit, and history after reload. Vitest covers interactive state. API and storage tests exercise partial results, stale revisions, retries, and immutable originals. |
| 5. V3 and rules-only | Add parsers, dictionaries, and declared model fallback rules. | Both variants run independently and produce the common result. Rules-only makes zero provider calls. V3 records each fallback and tests cover supported layouts and unresolved fields. |
| 6. V4 verification | Add targeted semantic checks and source reconciliation, including summary claims and explicit uncertainty. | V4 runs independently. Fixtures exercise conflicting or stale sources, wrong patients or episodes, misleading exact quotes, uncertainty, and unsupported narrative claims. Inadequate evidence yields no proposed wording. |
| 7. Controlled benchmark | Freeze the held-out corpus, scoring, model configuration, and metric targets. Run variants and report findings. | Report actual runs with configuration, corpus version, sample size, coverage, failures, quality and efficiency metrics, and trade-offs. Report uncertainty and any conclusions the data cannot support. |

## Benchmark protocol

- Label clean cases, single changes, and multi-issue cases with expected findings, acceptable evidence spans, and coverage. Keep related fixture families together when separating development and held-out cases.
- Use identical inputs and scoring across variants. Record available model versions, prompts, inference parameters, cache conditions, failures, and retries. Use repeated runs to assess variance where feasible.
- Measure precision, recall, and F1 by category and finding type under a predeclared matching rule. Track span validity, whether cited evidence supports the claim, abstentions, incomplete runs, and unsupported findings. Count misses alongside coverage so abstention cannot hide them.
- Measure model calls, token usage, API cost estimates based on recorded pricing and its date, end-to-end latency, and a declared unnecessary-review proxy such as false-positive findings routed to review. Report actual reviewer effort only if independently measured. Compare paired cases and report sample limitations.
- Agree on acceptable detection margins and efficiency targets before held-out runs. Confirm the fixture intake policy, initial required fields and qualifiers, reviewer edit flow, provider and budget, and labeling rubric at the relevant phase.
