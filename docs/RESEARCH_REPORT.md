# Referral Packet Verification Engine
## Research and engineering report

## Executive summary

This project tests whether a hybrid verification pipeline can detect referral documentation discrepancies with fewer model requests and review alarms than an LLM-only baseline. A source-linked workspace lets a reviewer inspect competing records, revise a separate packet draft, and re-verify it. The system evaluates documentation consistency for fictional patients.

On the final offline regression set of 80 packets, V4 found 30 of 60 labeled discrepancies explicitly, with 66.7% strict F1 and 91.7% review-trigger recall. The prior audited engine found 32 explicitly on the same inputs. The final engine reduced known false review alarms from 114 to 60 and improved evidence attribution among judged review findings from 61.1% to 76.7%. The reduction in strict F1 is a real regression under the frozen scorer.

In the final live four-packet pilot, V4 detected three of five labeled discrepancies with six model requests, versus one of five with 19 requests for V1. All six V4 requests were extraction calls. Four paired packets, unequal processing completeness, and unavailable usage for one V1 request limit the inference. The study establishes neither clinical effectiveness nor a general cost or latency advantage.

## Workflow and research questions

Referral packets condense information from orders, assessments and other notes. A reviewer investigating a stale medication instruction or omitted qualifier needs access to the applicable source and any competing documentation. The three-column workspace shows originals, packet and findings together. A reviewer can accept, reject or edit a suggestion and preserve the decision in versioned SQLite history. The comparison view shows per-packet results and separately presents historical benchmark tables. [Demo script](DEMO_SCRIPT.md) ? [AHRQ care-transition context](https://www.ahrq.gov/patient-safety/settings/hospital/resource/guide/index.html)

1. Can hybrid verification preserve discrepancy detection while using fewer model requests and producing fewer unnecessary review alerts?
2. Which results depend on normalization, source precedence, extraction and semantic adjudication?
3. How well does the engine preserve evidence, uncertainty and completed work under input and provider failures?

## Architecture and engineering decisions

| Mode | Extraction | Verification |
| --- | --- | --- |
| V1 | Independent model extraction from original source and packet documents | Model comparison, structured output, canonical finding identifiers and shared evidence validation |
| V2 | Per-document model extraction into typed observations | Deterministic alignment, normalization and comparison |
| V3 | Structured and text rules with model fallback for unassessed categories | Deterministic comparison |
| V4 | Same as V3 | Deterministic comparison, source precedence, eligible semantic adjudication and review-only corrections |
| Rules only | Structured and text rules | Deterministic comparison with zero model requests |

- **Provenance.** The engine retains immutable input versions and page snapshots. It anchors quotes to exact text spans or JSON pointers. V1 accepts a canonical entity identifier or resolves an indexed path only when the evidence identifies a unique entity. Exact quotation establishes provenance. Interpretation still needs evaluation.
- **Typed comparison.** Pydantic contracts separate the provider citation wire format from typed evidence. Numeric, structured, boolean and list values round-trip through the correct schema. Medication alignment distinguishes product strength, dose and formulation. Transfer assistance and devices are extracted separately from broader mobility statements. Duplicate flags require grounded, distinct packet occurrences.
- **Scoped reconciliation.** V4 uses applicable effective dates, same-encounter source authority and explicit supersession. A finalized PT reassessment can replace an identifiable prior assessment. Competing allergy statements preserve positive and negative evidence and may require abstention. The rules comparator and V3 retain their independent behavior.
- **Bounded semantics.** V4 can send targeted excerpts when an uncertain comparison has enough relevant evidence on each side. The response must cite catalog IDs. Missing context, conflicts, or provider errors can preserve uncertainty.
- **Evaluation infrastructure.** The live runner budgets each dispatched request and reserves tokens before sending. It retries eligible transient failures with bounded backoff, while permanent failures and exhausted quotas stop dispatch. It persists completed work in SQLite, supports resumption, checks prior smoke compatibility and records sanitized provider errors. Synthetic diagnostic capture retains redacted raw model responses and citation decisions locally. Public demo mode disables provider sessions at the backend. [Architecture details](ARCHITECTURE.md) ? [Evaluation protocol](EVALUATION.md)

## Dataset and experimental design

The corpus contains 24 fictional patients, 127 source document instances, 120 packet instances and 4,427 labeled claims. Variants are partitioned by patient. Development includes 8 patients, 40 packets, 42 source document instances and 1,481 claims. Held-out includes 16 patients, 80 packets, 85 source document instances and 2,946 claims, including 60 discrepancies. The latter was inspected during engineering and serves as a regression set. Authored facts and corruption operations generate labels and expected evidence outside the pipeline inputs.

Within each comparison, architectures receive the same source documents, packet and completeness profile. The runner freezes the dataset, engine and evaluator hashes, records model and environment settings, and rotates architecture order. The final live comparison includes only packets with all four mode attempts checkpointed. A checkpointed run can have processing status `PARTIAL`. The per-run status is reported independently.

**Strict detection** counts explicit contradicted, missing, or unsupported findings on labeled field keys. **Review-trigger recall** also gives credit when a labeled discrepancy is routed to review as uncertain. **Field extraction coverage** is the fraction of expected document-field instances extracted. **Gold evidence support** measures location agreement among judged review fields, while mechanical validity checks whether the reference exists. **False review alarms** count review triggers on labeled non-issues. Unjudged output is retained separately. Status agreement is influenced by the many routine matches. [Metrics and denominators](EVALUATION.md#metric-definitions)

## Final offline regression

The prior audits and sprint runs use identical selections within each partition. Before ? after values below come from `audit-dev-01` or `audit-heldout-01` and their corresponding `sprint-*-verified` runs. Every measured offline run was `PARTIAL` with zero model requests. V1, V2 and the rules-disabled ablation required a provider and were unavailable.

| Partition / mode | Strict F1 | Review-trigger recall | Status agreement | Verification coverage | Known false review alarms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development V3 / rules | 70.0% ? 70.0% | 100% ? 100% | 95.3% ? 98.1% | 99.2% ? 100% | 46 ? 16 |
| Development V4 | 81.8% ? 81.8% | 100% ? 100% | 94.9% ? 97.8% | 99.2% ? 100% | 55 ? 25 |
| Held-out V3 / rules | 57.1% ? 53.7% | 86.7% ? 91.7% | 94.2% ? 96.8% | 98.6% ? 99.5% | 101 ? 47 |
| Held-out V4 | 69.6% ? 66.7% | 86.7% ? 91.7% | 94.1% ? 96.7% | 98.6% ? 99.5% | 114 ? 60 |

Strict precision stayed at 100% within labeled scope for V3, V4 and rules. On the 60 held-out discrepancies, V4 strict recall dropped from 53.3% to 50.0%, while review-trigger recall gained three cases. The updated verifier detected the repeat medication entry in eval-017 / 03. Three previously credited allergy findings in eval-023 / 04 and / 05 became uncertain when contradictory allergy assertions made decisive interpretations unsafe. Two omitted limitation qualifiers in eval-010 / 04 and / 05 moved from no finding to a review trigger. Clinical unit or product ambiguity can still prevent a strict classification.

Across the held-out extraction instances, coverage rose from 6,432/6,550 (98.2%) to 6,510/6,550 (99.4%). Extraction F1 rose from 99.1% to 99.7%. V4 review count fell from 384 to 337. Gold-supported evidence among judged V4 reviews rose from 110/180 to 102/133, so the proportion increased while the judged population shrank. Mechanically valid V4 review citations were 380/384 before and 333/337 after. The final V4 median/P95 were 80/391 ms versus 73/295 ms in the prior local audit. Those observations include run-to-run host variability. The earlier [published offline snapshot](heldout-benchmark.json) is a separate historical run with different recorded timing.

### Component ablations

| Final offline V4 condition | Development strict F1 | Held-out strict F1 | Held-out strict FP | Held-out review fields |
| --- | ---: | ---: | ---: | ---: |
| V4 | 81.8% | 66.7% | 0 | 337 |
| Bypass normalized value comparison | 52.9% | 45.3% | 46 | 385 |
| Disable temporal reconciliation | 70.0% | 53.7% | 0 | 324 |
| Disable semantic adjudication | 81.8% | 66.7% | 0 | 337 |
| Disable rules extraction | Unavailable | Unavailable | Unavailable | Unavailable |

Normalization cut false positives in this corpus. Temporal reconciliation accounted for eight additional strict detections in the final V4 held-out run. The semantic ablation had no active model in either arm. A separate citation probe accepted zero of four invalid references with validation and four of four under blind acceptance. [Release snapshot](benchmark-release.json)

## Final paired live pilot

`final-live-01` ran on December 5, 2026 in New York (December 6 UTC) with Gemini 3.5 Flash-Lite, strict structured output, 8,192 maximum output tokens, a 180-second provider timeout and up to two eligible retries. Four packets from four patients (21 source document instances, 148 claims and five discrepancies) are comparable. The fifth packet produced a partial V1 attempt before the request cap and is excluded. The synthetic smoke passed in three requests and is excluded from the paired comparison.

| Mode | Strict TP / FP / FN | Strict F1 | Review recall | Complete / partial / failed | Requests with usage / sent | Reported input / output tokens | Median runtime |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| V1 | 1 / 2 / 4 | 25.0% | 40.0% | 0 / 4 / 0 | 18 / 19 | 150,274 / 65,407 | 41.4 s |
| V2 | 0 / 0 / 5 | 0% | 60.0% | 0 / 4 / 0 | 25 / 25 | 70,221 / 60,613 | 69.1 s |
| V3 | 1 / 0 / 4 | 33.3% | 100% | 3 / 1 / 0 | 6 / 6 | 38,450 / 321 | 8.9 s |
| V4 | 3 / 0 / 2 | 75.0% | 100% | 4 / 0 / 0 | 6 / 6 | 38,450 / 248 | 11.1 s |

Paired extraction F1 was 57.7%, 53.5%, 99.6% and 99.6% for V1 through V4. V4 showed 21 review fields and one known false alarm. V1 showed eight review fields and four known false alarms, with much lower verification coverage (18.9% versus 100%). V1 received one HTTP 503 without usage and one output-limit response with usage. The V4 request count was 68% lower than V1 on these paired inputs. V1?s reported token totals are incomplete. Timing includes quota pacing, P95 is unavailable and no model pricing was configured.

**Semantic routing.** V1?s model comparison is its baseline architecture. V2 and V3 use deterministic comparison. V4 logged **168 skip decisions and zero invocations**. Equivalent values accounted for 143 skips, deterministic omissions for 11, unsupported values for five, and out-of-profile fields for four. The remaining five were two unresolved/conflicting observations, one superseded value, one documented mismatch and one case with insufficient retrieved evidence. All six V4 requests were extraction fallback. The measured live result leaves the value of semantic adjudication unmeasured.

**Budget.** Across smoke, paired work and the interrupted fifth packet, the runner dispatched 60 requests and stopped at the request limit. Fifty-nine requests reported 313,299 input and 147,228 output tokens. The runner reserved about 2.01 million tokens against a 3 million reservation cap. Reservations are a local safety bound. Actual API cost is unavailable. [Per-mode telemetry and frozen settings](benchmark-release.json)

### Citation recovery and historical results

The earlier `pilot-reliable` run covered three paired packets and 111 claims. It recorded 541 citation rejection events across smoke and pilot work, including unpaired runs. Of those, 488 cited a quote that failed snapshot matching and 487 of those included a JSON pointer. An offline replay recovered 303 exact locations among 498 schema-valid locator records. It left 154 pointer mismatches and 41 ambiguous quotes unresolved. Another 35 archived records had incompatible `raw_value` types and eight numeric-grounding rejections were outside the locator test.

The final diagnostics show 558 recovery events and 308 rejection events in the four paired packets. Across all stages the counts were 660 and 355. Across those stages, 342 recoveries used exact context at a JSON pointer, 313 corrected offsets and five used equivalent JSON serialization. Counts are events and can include repeated citations. Neither the raw counts across differently sized pilots nor a recovered exact location establish an improvement in clinical interpretation.

The original four-packet Gemini pilot had 0%, 0%, 33.3% and 75.0% strict F1 for V1?V4. The later historical three-packet reliability pilot had 0%, 0%, 0% and 66.7%. The original pilot used the same four paired inputs, confirmed by input hashes, and the reliability pilot used a three-packet subset. Their configurations differed, so both are reported as separate experiments. The current between-mode comparisons use only the four paired packets of `final-live-01`. The public demo bundles the December 1 V1 smoke from the original pilot as **Precomputed**. It replays the result only on matching original synthetic inputs. The final live pilot is a separate benchmark. [Historical pilot summary](gemini-pilot.json) ? [Historical run archive](gemini-pilot-runs.jsonl) ? [Bundled replay](../fixtures/replays/live.json)

## Reliability and limitations

The release check passed all 186 backend tests, all three frontend unit tests and one local Playwright workflow. The browser test replayed the historical model smoke without a key, then reviewed and re-verified a fresh deterministic packet. The hosted deployment was outside this release check. They cover format and patient validation, long-document context limits, malformed responses, citation rejection and recovery, transient provider failures, budget and resume behavior, typed serialization, and unsupported replay inputs. The public-demo tests exercise exact replay, modified-input rejection, and provider blocking with mocks. Provider traces and local databases stay out of the published release snapshot.

This is a synthetic prototype with no clinical validation, real EHR integration or claim of HIPAA compliance. Clinical correctness and discharge readiness are outside its scope. The benchmark uses shared synthetic layouts and an already inspected regression partition. The live sample is small and contains partial runs. Independent chart layouts, live semantic contribution, clinician time savings, patient outcomes and production cost remain unmeasured. The local audit history would require identity, authorization, privacy, retention and operational controls for production use. Rondo?s internal architecture is unknown.

## Reproduction

Follow the [local setup](../README.md#run-locally). From `backend/`, generate the synthetic corpus and run each partition with a fresh output path.

```powershell
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner prepare
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition development --ablations --output .data/evaluation/repro-dev
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition heldout --ablations --output .data/evaluation/repro-heldout
```

The runner stores predictions, claim and packet CSVs, metrics, protocols and probe results locally. The [sanitized release snapshot](benchmark-release.json) retains aggregate measurements, paired input hashes, frozen protocol settings, versions and prompt digests. The [evaluation guide](EVALUATION.md) explains the historical live-run commands, operational budgets and exact conditions for resumption. The release documentation used the saved artifacts and made zero new live API requests.
