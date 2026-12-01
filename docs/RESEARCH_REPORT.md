# Referral Packet Verification Engine
## Research and engineering report

## Executive summary

This prototype verifies a fictional referral packet against its associated medical records, links its findings to source text, and lets a reviewer revise and recheck a separate packet draft. The evaluation tests whether a hybrid architecture can preserve discrepancy detection while reducing model use and reviewer effort.

On 80 held-out packets from 16 patients, offline V4 caught 32 of 60 gold discrepancies explicitly, compared with 24 for rules-only. Strict F1 rose from 57.1% to 69.6%. Both routed 52 of 60 issues to review. V4 generated more review items and more known claim-level false alarms overall. The offline runs were partial and made zero live requests. A separate live Gemini pilot paired four packets. V4 caught three of five gold discrepancies, and the quota cap left the fifth planned packet unpaired. The data support targeted follow-up on normalization, source precedence, and field alignment. A larger live sample is needed for a comparative performance claim.

## Why the workflow matters

A receiving team reviews a packet to understand the patient’s documented needs. Inconsistent medication instructions, an omitted mobility aid, or an ambiguous history can require a reviewer to search multiple orders and notes to determine what changed. A source-linked workspace can make that investigation easier by putting the claim, applicable evidence, and competing record on the same screen. The experiment measures documentation consistency and review signals. It collected no clinical outcomes. [AHRQ transitional care guide](https://www.ahrq.gov/patient-safety/settings/hospital/resource/guide/index.html)

## Research questions

- **Primary.** Can hybrid verification achieve comparable or better discrepancy detection than LLM-only verification with lower API cost, latency, and reviewer workload?
- **Secondary.** Which stages account for classification differences? How often does an approach extract the right field and cite relevant evidence? When the system cannot decide, does it route meaningful uncertainty to a human without creating excessive alarms?
- **Reliability.** Can the application preserve verified work and identify incomplete processing during a provider or input failure?

## Product and reviewing workflow

The desktop workspace presents original records, referral text, and findings side by side. Selecting a finding navigates to exact spans in the applicable documents. Reviewers can inspect competing evidence, filter discrepancies, record a decision, and apply an evidence-supported proposal to a separate packet draft. Re-verification produces a new run tied to that revision. The SQLite history records the decision, values, note, timestamp, and document version. FastAPI provides genuine verification results. The architecture comparison view displays per-packet differences and usage, with the measured held-out snapshot labeled separately.

The demo selects SYN-001 and packet-04, shows the discrepancy between the earlier and finalized Hydralazine frequency, creates a draft, then re-verifies and opens the audit event. The demonstration and benchmark cases use separate fixture directories. [Demo script](DEMO_SCRIPT.md)

## Technical architecture and rationale

1. **Ingestion and evidence.** Ingest PDF text, UTF-8 text, and JSON with page spans and JSON paths. Preserve exact locations so a reviewer can inspect the evidence in the original document representation. The prototype recognizes a limited set of FHIR R4 structures alongside its own JSON shape. [HL7 FHIR R4 MedicationRequest](https://hl7.org/fhir/R4/medicationrequest.html)
2. **Extraction and alignment.** The models and rules represent findings through common contracts. Hybrid extraction converts observations into typed values, keeps duplicates and competitors for inspection, and requests model extraction for unresolved category scope. The comparator aligns entities before comparing fields such as formulation, strength, prescribed dose, and frequency.
3. **Normalization and source selection.** Explicit synonym and unit mappings prevent literal mismatches. V4 applies source authority, encounter matching, and effective time before comparing, which lets an applicable finalized order supersede a stale instruction. Ambiguous context preserves competing evidence.
4. **Selective model verification.** V4 sends bounded, ranked excerpts to a model for selected uncertain comparisons. The model chooses from known reference IDs. This design makes routing testable and may reduce model work, at the risk of missing an important excerpt or failing to route a hard case.
5. **Integrity and review.** Shared validation checks citations against the document and location. V4 performs additional checks for supported values. A valid span establishes provenance. Correct interpretation and appropriate action remain separate questions. Proposed changes require a human decision. Model and processing failures can leave a run partial or failed.

| Mode | Extraction | Verification |
| --- | --- | --- |
| V1, LLM-only | Model independently reads original source and packet text. Document-level processing preserves reported coverage when context is tight. | Model comparison with schema validation, bounded recovery, and citation integrity checks |
| V2 | Model extraction per document with typed outputs | Deterministic alignment, normalization, and comparison |
| V3 | Structured and text rules with model fallback for unassessed scope | Deterministic comparison |
| V4 | V3 extraction | Deterministic comparison, source precedence, selective model adjudication, review-only proposals |
| Rules only | Structured and text rules | Deterministic comparison with zero model calls |

V1 and V2 need a model provider. V3 and V4 can operate partially without one. These methods share a completeness profile and evidence contract. Input processing differs by design. V1 can reason over combined document excerpts, V2 sends individual documents, and V4 selects snippets for semantic decisions. The run telemetry keeps extraction and comparison coverage available for auditing. [Pipeline interfaces](PHASE_4.md)

## Dataset and study design

The reproducible corpus contains 24 fictional patients, 127 source document instances with 116 distinct byte representations, and 120 packet instances with 117 distinct byte representations. It includes 4,427 labeled packet fields. Each patient has multiple inputs and five packet instances. Eight patients formed the development split. All 80 packets and 2,946 gold claims from the other 16 patients formed the held-out split. The paired comparison gives each runnable architecture identical documents, packets, profile, and gold definitions. Packet variants from a patient always stay together. Repeated runs add observations for variability without adding patients or first-pass accuracy denominators.

Cases include clean and corrupted packets, incorrect patient identifiers and dates, dose and unit errors, discontinued medications, reordered lists, diagnosis context, allergy conflicts, transfer limitations, duplicate and outdated records, long notes, and embedded instruction-like text. Gold labels come from declared patient facts and corruption operations. Labels store expected status and values, reason categories, and exact evidence spans outside inference inputs. Five explicit independent spot checks replay the quoted spans and expected outcomes. Shared synthetic layouts make these cases suitable for measuring behavior on known patterns. Broader clinical documents and independent clinical annotation are needed to estimate generalization.

The evaluator records the configuration and the dataset, engine, and evaluator hashes before inference. It rotates architecture order and keeps repeats separate. Strict discrepancy detection counts contradicted, missing, and unsupported findings. Uncertainty contributes to review-trigger recall but receives strict detection credit only through an explicit discrepancy classification. Exact status correctness includes all gold claims and measures whether the specific class was right. Evidence overlap tests relevance to the gold source locations. Unknown or unlabeled assertions are reported separately. [Full protocol and denominators](EVALUATION.md)

## Measured benchmark

The first pass covered 80 paired packets and 2,946 gold fields per measured mode, including 60 strict discrepancies. Each measured mode also repeated eight packets. This run used Python 3.13.1 on Windows 11, with Pydantic 2.11.10, PyMuPDF 1.28.2 and HTTPX 0.28.1. The result snapshot records the frozen hashes. [Measured snapshot](heldout-benchmark.json)

| Mode | Strict TP / FP / FN | Precision | Strict recall | F1 | Review-trigger recall | Exact status | Median / P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| V1 LLM-only | Unavailable | Unavailable | Unavailable | Unavailable | Unavailable | Unavailable | Unavailable |
| V2 LLM extraction | Unavailable | Unavailable | Unavailable | Unavailable | Unavailable | Unavailable | Unavailable |
| V3 offline | 24 / 0 / 36 | 100.0% | 40.0% | 57.1% | 86.7% | 94.2% | 244 / 863 ms |
| V4 offline | 32 / 0 / 28 | 100.0% | 53.3% | 69.6% | 86.7% | 94.1% | 243 / 988 ms |
| Rules only | 24 / 0 / 36 | 100.0% | 40.0% | 57.1% | 86.7% | 94.2% | 249 / 964 ms |

Most gold claims were routine matches. V4 found 16 of 24 medication problems, eight of eight diagnosis problems, six of ten allergy problems, two of four identity problems, and none of the 12 functional or two narrative issues at the strict threshold. Several of the latter were routed to review. V4 returned 148 uncertain fields (5.0%), identified 14 of 18 gold uncertain fields, and emitted findings for 98.6% of the gold scope. Decisive coverage was 93.6%. Three of the 42 corrupted packets received no review trigger on the actual issue. All 42 had some review trigger elsewhere or on the issue. There were no strict false alarms among labeled clean packets.

| Workload proxy | Rules only / V3 offline | V4 offline |
| --- | ---: | ---: |
| Distinct review fields | 371 (4.6 per packet) | 384 (4.8 per packet) |
| Known false alarms | 101 | 114 |
| Clean packets with a known review false alarm | 20/38 | 14/38 |
| Review fields with valid citations | 367/371 | 380/384 |
| Judged review fields overlapping gold evidence | 127/167 | 110/180 |
| Gold conflicts still classified as uncertain | 14 | 14 |
| Unsupported correction suggestions | 0 | 2 |
| Correction suggestions without a structured gold judgment | 0 | 50 |

V4 produced more field-level alarms overall and fewer clean packets had a known alarm. Review workload also includes 204 unjudged fields in each mode, so the zero observed strict false positives apply to the labeled scope. The high rate of exact status agreement is heavily influenced by routine matches and should be read alongside discrepancy recall.

All measured modes extracted the same 6,432 of 6,550 labeled document-field instances, with two in-scope extractions outside the expected document/field pairs. Extraction precision was 99.97%, recall 98.2%, and F1 99.1%. Exact value agreement on extracted fields was 96.3% and normalized agreement was 98.8% (97.0% across all expected fields). All 6,432 matched extraction identities had evidence overlapping gold. No document with a label yielded zero labeled fields. These results reflect a corpus with many explicit and repeated facts. Correct extraction alone could not resolve incomplete packet coverage, entity alignment, or source applicability.

Every first-pass run in the table was marked partial. There were no failed local runs. Both extraction and verification were 100% deterministic among recorded results. The local stages processed all available extracted text characters. Document-level category coverage still varied. V4 recorded 109,328 cited comparison characters and zero original characters sent for model comparison. The offline modes issued zero requests and reported zero input and output tokens. Live API cost and cost per packet are unavailable. The first V4 observation took 314 ms, and its median on the eight warm repeats was 202 ms. No claim status changed across the 286 repeated fields for any measured mode. This repeat does not estimate model variability, and local timing does not quantify a live latency advantage.

### Component ablations

| Offline V4 condition | Strict F1 | Strict false positives | Review fields | Interpretation |
| --- | ---: | ---: | ---: | --- |
| Reference | 69.6% | 0 | 384 | Includes normalized values and temporal source precedence |
| Lexical values after typed extraction | 44.1% | 46 | 436 | Surface representations diverged. Normalized values suppressed false discrepancies. |
| No temporal reconciliation | 57.1% | 0 | 371 | Eight medication issues lost strict classification and moved to uncertainty. |
| No selective semantic adjudication | 69.6% | 0 | 384 | No provider was available in either condition. |
| No deterministic extraction | Unavailable | Unavailable | Unavailable | The replacement extractor requires live model access. |

The isolated citation probe accepted the good reference and rejected all four malformed citations. Blind acceptance accepted all four. The design supports exact citation checking for document provenance. Gold-span overlap and correct interpretation still require independent evaluation. The measured discrepancies justify keeping normalized value comparison and scoped temporal reconciliation. Efficiency and accuracy relative to live V1 remain unmeasured.

### Live Gemini pilot and public deployment

A separate, quota-bounded Gemini pilot uses a single bundled V1 packet as a structured-output gate. It preselects five held-out packets by case characteristic (clean, stale order, functional conflict, long source, and allergen substitution). All four architectures use the same Gemini model settings. The shared budget counts requests from the smoke and pilot, limits conservatively reserved tokens, and stops on quota exhaustion. Incomplete pairs are retained in the raw export and excluded from paired metrics. Pilot timings include pacing, so the Windows offline timing table above remains a separate experiment.

The initial December 1, 2026 smoke produced two HTTP 400 responses with no reported usage or findings. After key access was verified, Gemini 3.5 Flash-Lite completed the V1 smoke on SYN-001 / 02 in 23.9 seconds. Three requests reported 8,705 input and 6,468 output tokens. The run returned four matches and one dose discrepancy. The replay preserves those findings and their validated citations. [Replay catalog](../fixtures/replays/live.json)

The pilot attempted 18 pipeline runs across five held-out packets. The same model and settings were used throughout. The comparison below includes **four fully paired packets from four patients, 21 source documents and 148 gold claims**, with five gold discrepancies. The request cap interrupted the fifth packet after V1 and V2. It is retained in the archive and excluded from the comparison.

| Mode | Strict detected / gold | Strict F1 | Review-trigger recall | Complete runs | Requests | Reported input / output tokens | Median runtime |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| V1 | 0 / 5 | 0.0% | 20.0% | 0 / 4 | 12 | 100,072 / 31,391 | 32.9 s |
| V2 | 0 / 5 | 0.0% | 20.0% | 0 / 4 | 25 | 67,728 / 57,236 | 69.4 s |
| V3 | 1 / 5 | 33.3% | 100.0% | 2 / 4 | 6 | 38,674 / 2,821 | 9.9 s |
| V4 | 3 / 5 | 75.0% | 100.0% | 3 / 4 | 6 | 38,674 / 3,512 | 10.8 s |

V4 had zero strict false positives and routed both missed discrepancies to review as uncertainty. V1 had one strict false positive. On the stale-order packet, V1 reported a contradiction under an indexed order path that did not align with the gold medication key. The frozen scorer kept that output unjudged. V1 also had evidence validation failures on all four paired packets. V2 often produced unresolved extraction categories, and one request received HTTP 503 with no reported usage. These effects constrain comparisons across architectures. The sample is too small for P95 latency or for estimating generalization.

Across the passing smoke, paired phase, and interrupted fifth packet, the runner sent 60 requests. The provider reported 270,162 input tokens and 118,342 output tokens across 59 requests. No paid rates were configured. Medians include quota pacing. V4 used fewer model calls on these four packets. This pilot cannot establish a production cost or latency advantage. [Measured snapshot](gemini-pilot.json) · [Archived synthetic runs](gemini-pilot-runs.jsonl) · [Pilot protocol](EVALUATION.md#bounded-gemini-pilot)

The public-demo runtime disables the external provider at the backend. It still supports fresh deterministic verification. A recorded result can be replayed only on the original synthetic inputs and is marked as precomputed. Its historical token usage and latency remain available with the replay provenance. Edited drafts use the deterministic path. This keeps deployed LLM cost at zero while retaining the source-linked review workflow.

## Representative findings and failure modes

| Case / packet | Gold issue or control | Offline V4 outcome |
| --- | --- | --- |
| eval-011 / 03 | Packet used stale acetaminophen frequency | Contradicted with the applicable order. Removing temporal reconciliation returned uncertainty. |
| eval-011 / 02 | Equivalent acetaminophen dose representations, 0.5 g and 500 mg | Matched with both citations. |
| eval-014 / 01 | Conflicting transfer-assistance records | Uncertain with both sources linked. |
| eval-015 / 03 | Conflicting statements about allergy absence | No emitted finding for the gold field. |
| eval-010 / 04 | Packet omitted a documented rest-break qualifier | No emitted finding for the omission. |
| eval-013 / 03 | mL was substituted for mg | Uncertain with both values cited. It counted as a review trigger and a strict miss. |
| eval-017 / 03 | Repeat hydralazine entry | No emitted duplicate finding. |

The rules performed best when the facts and context had explicit structure. Formula or strength changes could break product alignment. Functional omissions and narrative assertions often stayed unresolved or went unreported, reflecting gaps in comparison scope and document coverage. [Detailed failure analysis](FAILURE_ANALYSIS.md)

## Reliability

The backend run passed 127 tests and exposed one long-record test setup that exceeded context for both documents. The corrected regression gives the short packet enough capacity and passed in isolation, so all 128 backend tests were exercised across the full and focused runs. All three frontend unit tests passed. The end-to-end browser workflow, ESLint, and the production build passed.

The checks exercise provider outage, rate-limit recovery, timeout bounds, malformed model output, fabricated quotes, missing files, unsupported formats, patient and encounter association, oversized records, duplicates, source conflicts and incomplete processing. In the provider-outage regression the V4 result retains a detected medication dose discrepancy and reports partial. In the context-limit regression an unprocessed long record stays uncovered and the usable packet still produces a partial result. The browser test uses the local backend and database for upload, partial results, source navigation, audit, draft editing, re-verification, and mode comparison. Provider mocks establish behavior under scripted conditions. Resistance to prompt injection by a live model remains unmeasured.

## Operational implications and readiness gaps

The workspace could reduce the steps required to locate supporting text and document a review decision. Its history could make a handoff easier to reconstruct. Measured findings per packet, false alarms and citation coverage are workload proxies. Actual review time, decision quality and hospital outcomes require a study with qualified reviewers.

Use synthetic data only. There is no clinical validation, real EHR integration, or claim of HIPAA compliance. Documentation consistency does not establish medical correctness or discharge readiness. Rondo’s internal verification architecture is unknown. For production readiness, the local audit and reviewer identifier would need real identity and authorization controls, tenant isolation, privacy and retention policies, operational monitoring, recovery, and independent privacy and clinical safety review. Page extraction covers text PDFs. The study did not measure OCR, broad EHR interoperability, or performance on full clinical chart distributions.

## Recommended experiments

1. Improve field alignment and evidence extraction on development cases, then repeat the paired comparison on a larger unseen patient cohort. Keep the model settings and completeness profile fixed and log partial outcomes and usage.
2. Independently author a new patient-held-out corpus with harder narrative, broader document types, and more anomalies. Use multiple reviewers to adjudicate disagreements and cluster uncertainty estimates by patient.
3. Test selective retrieval and review prioritization on missed omissions, allergy conflicts, and out-of-scope narrative claims. Then measure reviewer time and decision agreement in a blinded workflow study.

## Reproduction and references

Use Python 3.11 or newer and Node.js 20.9 or newer. From the root, run `npm ci` followed by `npm run dev`. From the root in a second PowerShell, run the following.

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m uvicorn referral_verifier.api:app --host 127.0.0.1 --port 8000
```

Open http://localhost:3000 for the workspace and http://127.0.0.1:8000/docs for the API. From `backend/`, generate and evaluate the corpus as follows.

```powershell
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner prepare
.\.venv\Scripts\python.exe -B -m referral_verifier.evaluation.runner run --partition heldout --ablations --repeat-first 8 --output .data/evaluation/heldout
```

The result directory stores the frozen protocol, predictions, claim and packet comparisons, mode and category measures, evidence probe, and generated Markdown report. The repository retains a compact [measured benchmark snapshot](heldout-benchmark.json). Use a new output directory for repeat runs. The [evaluation guide](EVALUATION.md) includes provider settings, bounded live commands, and failure and metric definitions. The [README](../README.md) contains installation and test commands. The cited AHRQ guide provides transitional-care context, and the cited HL7 specification describes the supported example resource structure. Neither provides efficacy evidence for this prototype.
