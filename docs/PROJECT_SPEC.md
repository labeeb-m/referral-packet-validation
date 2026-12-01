# Referral Packet Verification Engine

## Motivation

Hospital discharge coordinators send referral packets to potential receiving facilities. The packet summarizes patient history, diagnoses, medications, functional status, and care needs. Packets created by either people or AI can contain omissions, conflicting or stale values, unsupported statements, duplicates, or missing qualifiers. Comparing the packet against its source records gives reviewers a way to find and resolve documentation issues before handoff.

Rondo publicly describes using agents to assemble packets and coordinate handoffs. This is an independent portfolio and research project. Whether Rondo offers comparable verification is unknown. [Rondo's public product description](https://hellorondo.com/)

## Workflow and requirements

1. A reviewer supplies one or more fictional source records and one existing fictional referral packet for the same synthetic patient and admission.
2. The engine independently extracts observations from each input role into a common representation. It normalizes equivalent values while preserving original wording, qualifiers, timing, and provenance. It reconciles source evidence when timing and context support a conclusion.
3. The engine returns matches, discrepancies, omissions, unsupported claims, and uncertainty. It flags stale information, meaningful duplicates, and missing qualifiers where supported. Ingestion and extraction gaps appear in affected document and category coverage. A failed or incomplete run retains any usable partial findings.
4. The reviewer can inspect exact source excerpts and packet excerpts where available. For omissions, show the source fact and packet scope examined. For unsupported claims, show the packet claim and record scope examined.
5. The engine proposes revised documentation when evidence supports specific wording. The reviewer can accept, reject, or manually edit a proposal. Retain original and edited proposal text and an attributed decision history. Preserve original input documents.

## Scope

The initial workflow is hospital-to-skilled-nursing-facility referral verification. Cover patient identity, hospitalization information, active diagnoses, medications, allergies, functional status and mobility, and care and equipment requirements. Start with structured facts and progress to individual factual claims in narrative summaries. Blood group and insurance fields can be considered later.

The engine compares documents. Clinical correctness, treatment, discharge readiness and authorization, packet generation, facility recommendations, outreach, insurance authorization, and real hospital integrations are outside scope.

Use only synthetic patients and fictional documents. Treat documents as untrusted data. Missing evidence cannot establish clinical absence. Require enough evidence to support every suggestion and human review before any proposal is accepted. Keep secrets and document contents out of logs. The project makes no claim of clinical validation or HIPAA compliance.

## Research question

Can a hybrid pipeline match or improve discrepancy detection relative to an LLM-only baseline while reducing model tokens, API cost, latency, unnecessary review, or unsupported findings? Compare independent V1 through V4 runs on the same labeled synthetic cases with a common output format. Include a rules-only comparator where feasible. Treat gains as hypotheses and report regressions and uncertainty.
