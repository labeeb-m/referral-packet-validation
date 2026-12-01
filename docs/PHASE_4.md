# Phase 4 hybrid verification

## Executable modes

| Mode | Extraction | Verification |
| --- | --- | --- |
| V1 | Independent model extraction for source records and referral packet | Model-led comparison using the baseline prompts |
| V2 | One model extraction per input document, with the role and canonical category scope explicit | Deterministic alignment, normalization, and comparison |
| V3 | Direct JSON and text rules, with model fallback for unassessed categories | The V2 comparator |
| V4 | The V3 extractor | The V2 comparator with source precedence, selective semantic adjudication, and review-only correction proposals |
| Rules only | Direct JSON and text rules | The V2 comparator, with zero provider requests |

All modes return `VerificationRun` and `VerificationFinding`. V1 remains the CLI and API default. Its prompts and verification behavior are preserved. Stage timings are now available on the V1 run too.

## Run synthetic fixtures

Run from `backend/` using the existing Python environment.

```powershell
.venv/Scripts/python.exe -m referral_verifier.cli syn-001 04 --pipeline v4
.venv/Scripts/python.exe -m referral_verifier.cli syn-001 03 --pipeline rules
.venv/Scripts/python.exe -m uvicorn referral_verifier.api:app --host 127.0.0.1 --port 8000
```

The API accepts a `pipeline=v1|v2|v3|v4|rules` query parameter on the existing verification route. For example, run this from a second shell.

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/synthetic-cases/syn-001/packets/04/verify?pipeline=v4"
```

Set the model ID, context capacity, and credential variables from [Phase 3](PHASE_3.md) to enable live model requests. V1 and V2 require model configuration. V3 and V4 can return deterministic findings without a provider and report incomplete categories. CLI exit codes remain 0 for complete, 2 for partial, and 1 for failed.

## Design and files

| Location | Responsibility |
| --- | --- |
| [extraction](../backend/referral_verifier/extraction) | Canonical typed observations, isolated model extraction, structured and text parsers, and outstanding-category routing. |
| [normalization.py](../backend/referral_verifier/normalization.py) | Explicit terminology tables, decimal measurement conversions, conservative dates, identifiers, routes, and frequencies. |
| [verification](../backend/referral_verifier/verification) | Identity-based collection alignment, scoped comparisons, source reconciliation, bounded semantic retrieval, and correction proposals. |
| [pipelines](../backend/referral_verifier/pipelines) | Independent V1 through V4 and rules-only services behind the common runner. |
| [schemas](../backend/referral_verifier/schemas) | Shared run, coverage, timing, finding, and correction contracts. |
| [api.py](../backend/referral_verifier/api.py), [cli.py](../backend/referral_verifier/cli.py), and [runtime.py](../backend/referral_verifier/runtime.py) | Mode selection, fixture loading and ingestion timing, and environment configuration. |

### Extraction and comparison

- Model extraction uses a flat structured transport. Each result is validated against the matching typed observation in the canonical clinical schema. Raw values, qualifiers, quotations, document IDs, and exact page or JSON locations are retained. Each model extraction receives only one document, so source calls cannot see the referral packet.
- V3 routes outstanding category scope by document type, content cues, recognized sections, and parse results. It retains rule and model observations when they document competing values. A validated interpretation of the same span can recover a failed parse. Coverage records the assessed categories by extraction method. The structured parser covers the prototype JSON shapes and selected representations of Patient, Encounter, Condition, MedicationRequest, AllergyIntolerance, and Bundle. [HL7 FHIR Bundle](https://hl7.org/fhir/R4/bundle.html) · [MedicationRequest](https://hl7.org/fhir/R4/medicationrequest.html) · [AllergyIntolerance](https://hl7.org/fhir/R4/allergyintolerance.html)
- Text extraction uses configurable field and section aliases and known layouts. It preserves repeated values and page offsets. The prototype uses auditable rules for predictable context. medspaCy offers section detection and context analysis for a future evaluation on broader or less predictable notes. [medspaCy project](https://github.com/medspacy/medspacy)
- Amounts use exact decimal arithmetic. Tables cover representative equivalences such as g to mg, APAP and paracetamol to acetaminophen, and BID to twice daily. Ambiguous numeric dates and unknown units remain unresolved. Volume-to-mass conversion is outside the supported mappings. Product strength, prescribed dose, administered dose, and frequency have separate fields.
- Medication candidates align by recognized name and corroborating product or instruction attributes. Simultaneous products are distinguished by an explicit product code or documented formulation and strength when possible. Unresolved alignment produces uncertainty. Positive diagnoses, historical diagnoses, family attribution, and explicit absence stay distinct.
- Required fields and omission decisions use the completeness profile and relevant document coverage. Missing and unsupported findings include document scope IDs. A packet can omit a field without any corresponding packet quote. An incomplete relevant scope produces uncertainty for absence-based findings.

### V4 precedence, evidence, and corrections

The default source precedence policy is a versioned synthetic prototype policy. A finalized medication order can supersede a conflicting earlier observation when the encounter agrees and the effective time or explicit supersession supports the relationship. Source creation time alone does not determine clinical applicability. A packet timestamp can bound which effective events apply to the referral. Equal-authority or incompletely timed conflicts retain competing evidence. A later applicable hold or discontinuation can prevent an apparent dose match to older instructions.

Use `SourcePolicy` through the Python runner or set `REFERRAL_SOURCE_POLICY` to a JSON object for the CLI and API. For example, a synthetic experiment could override `medication_authorities` with `["medication_orders", "progress_note"]`. The policy fingerprint is recorded per V4 run. Field and section aliases are configurable on the V3, V4, and rules-only Python services.

Selective comparison ranks exact excerpts by category, keywords, and entity terms, then limits the evidence sent per role. It can widen the search when no eligible excerpt is found in the expected category. The model selects existing citation IDs and can decide equivalence, contextual contradiction, or missing qualifiers when coverage supports the decision. It can also return uncertainty. Provider or citation failures retain deterministic findings and mark the affected run partial. Existing conflicts in competing source observations remain visible.

V4 checks exact evidence locations and supported numeric or date values where the representation allows. A correction includes the prior packet value when present, a replacement supported by applicable source evidence, an explanation, and a required human review flag. Corrections are proposals for the packet draft. Ambiguous findings carry their available evidence for review.

## Measurements and limitations

Runs report ingestion time when the entry point loads the fixture, extraction and verification time, total runtime, attempts, reported input and output tokens, estimated cost when pricing and usage qualify, method counts, unresolved findings, and document coverage. Extraction counts refer to retained observations. Verification counts attribute each final finding to its deciding method. Hybrid comparison coverage counts unique cited spans from extracted observations. Semantic request telemetry is recorded separately. Inputs are parsed once per run and model-call caching is outside this phase.

Document-type scope and text patterns cover the synthetic prototype. Complex narratives, incomplete text, unfamiliar terminology, and ambiguous identities can produce partial or uncertain results. Case-level grounding checks prove citation integrity and selected scalar compatibility. Clinical interpretation, retrieval recall, and model reliability require separate evaluation. The fixtures and provider mocks exercise behavior and failure paths.

## Results from this phase

The incremental offline suite passed **79 tests after V2**, **85 after V3**, and **102 after the first V4 integration**. The final backend suite passed **107 tests**. It covers the baseline, alternate modes, both execution interfaces, unit and date normalization, medication order and product identity, incomplete coverage, timeouts, and invalid citations.

The following results came from running V4 on bundled cases without a configured provider. Each run was partial and made zero model requests.

| Case | Packet | Checked field | Result |
| --- | --- | --- | --- |
| syn-001 | 02 | Acetaminophen prescribed dose | Contradicted |
| syn-001 | 03 | Acetaminophen dose in equivalent units | Matched |
| syn-001 | 04 | Hydralazine frequency from a superseded order | Contradicted |
| syn-002 | 03 | Transfer assistance count | Uncertain because category coverage was incomplete |
| syn-003 | 03 | Pneumonia negation | Contradicted |
| syn-003 | 05 | Transfer assistance with conflicting source notes | Uncertain with both sources cited |

Model-dependent paths were tested with scripted responses. Benchmark accuracy and efficiency relative to V1 remain unmeasured.
