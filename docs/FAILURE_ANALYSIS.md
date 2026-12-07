# Failure analysis

## Final release follow-up

The analysis below records the earlier offline benchmark. In the final regression, V4 flagged the repeat Hydralazine entry in eval-017 / 03 and routed the previously unreported qualifier omissions in eval-010 / 04 and / 05 to review as uncertain. Some allergen substitutions and omissions in eval-023 / 04 and / 05 also moved to uncertainty because positive and negative allergy documentation conflicted. This reduced strict V4 F1 from 69.6% to 66.7% on the same selection while raising review-trigger recall from 86.7% to 91.7%. See the [final research report](RESEARCH_REPORT.md) for exact coverage, citation statistics and the live pilot.

## Earlier offline benchmark

## What the held-out results show

Offline V4 explicitly flagged 32 of 60 gold discrepancies. Another 20 triggered review through uncertainty. Eight discrepancies had no issue-level review trigger. Rules-only explicitly flagged 24 and reached the same overall review-trigger recall of 52/60. Rules-only and offline V4 flagged no gold non-issues as strict discrepancies, but produced 101 and 114 known review false alarms, respectively. These numbers exclude unadjudicated extra assertions from the false-alarm denominator. [Evaluation protocol](EVALUATION.md)

| Held-out example | Expected | Offline V4 | What the result shows |
| --- | --- | --- | --- |
| eval-011 / 03, acetaminophen frequency | Contradicted | Contradicted with a superseded source value | The effective finalized order supported twice daily; the packet carried the earlier daily frequency. The same high-level comparison without temporal reconciliation returned uncertainty. |
| eval-011 / 02, acetaminophen dose | Matched | Matched with an exact cited span for each document | Explicit normalization recognized 0.5 g and 500 mg. It retained the separate representations for review. |
| eval-014 / 01, number needed for assistance | Uncertain | Uncertain with both applicable assessments | Competing source values remained visible to the reviewer. |
| eval-015 / 03, allergy absence | Uncertain | No finding | A conflicting source pair did not produce the expected field-level finding for explicit allergy absence. Across the held-out allergy-conflict examples, four such labels were missed. |
| eval-010 / 04, rest-break qualifier | Missing | No finding | The documented qualifier never surfaced as a separate discrepancy when the packet omitted it. |
| eval-012 / 04, hydralazine formulation and strength | Contradicted for both fields | No finding for either | Product differences interfered with making the expected field-level comparisons. This case motivates adjudicating entity-level and attribute-level predictions together. |
| eval-013 / 03, acetaminophen dose unit | Contradicted | Uncertain | The packet used mL where the source specified mg. The system routed the incompatible units to review rather than converting without evidence. |
| eval-017 / 03, duplicate hydralazine | Contradicted | No finding | The extra repeated list entry did not produce the expected duplicate finding. |
| eval-021 / 04, unsupported narrative assertion | Unsupported | Uncertain | The local system requested review for a narrative claim without making a supported deterministic decision. |

## Where failures enter the pipeline

- **Coverage and extraction.** The deterministic path found 6,432 of 6,550 labeled document-field instances. Missing observations, wrong scope, and incorrect extraction or value representation can propagate to comparison. Many missing packet values stay uncertain when the packet category cannot be established as assessed.
- **Alignment and comparison.** Stable entity matching helps with reordered lists and common alias forms. A changed formulation or strength can interrupt attribute comparison for the corresponding product. Repeated claims also need explicit duplicate reporting to remain visible after alignment. The triage export records these diagnostic classes, which can overlap in a particular case.
- **Source reconciliation.** V4 explicitly caught eight additional medication issues. It also generated more uncertainty alerts on otherwise matched fields, and some conflicts remained unresolved. Local chronology handling is strongest for explicit orders with scoped timing. The older functional assessment cases still needed review.
- **Evidence and proposals.** 380 of 384 offline V4 review items carried valid references, while 110 of 180 judged review items overlapped the labeled evidence for all applicable roles. The two metrics reflect different checks. Two proposals failed the gold support check and 50 were unjudged by the structured proposal checks. These results support retaining a human decision and inspecting source precedence and evidence coverage before an edit.
- **Semantic interpretation.** Live selective adjudication, LLM-only comparison and prompt-injection resistance could not be measured. The tests exercise failure reporting and untrusted document boundaries with mocked responses. The offline benchmark establishes only deterministic behavior on this corpus.

## Isolated evidence control

The evidence probe used one exact reference and four malformed references with a fabricated quote, bad offset, unknown document, or unknown page. The shared validator accepted the exact reference and rejected all four malformed references. Blind acceptance accepted all four malformed references. This controlled probe measures citation integrity. Evidence relevance and clinical interpretation require additional checks.

The chronological and normalization comparisons were frozen before held-out scoring. The examples above suggest future work on duplicate reporting, functional scope, and semantic routing. Improvements should be tested on a fresh patient-held-out set. [Research report](RESEARCH_REPORT.md)
