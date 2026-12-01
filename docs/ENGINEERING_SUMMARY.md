# Engineering summary

The prototype reviews a fictional referral packet against multiple original records. The reviewer can jump to exact source excerpts, inspect conflicting evidence, apply a proposed correction to a separate packet draft, and re-run verification. FastAPI provides the results, Next.js renders the workspace, and SQLite stores versions and review history.

The verification services expose an LLM-only baseline, LLM extraction with deterministic comparison, hybrid extraction with deterministic comparison, and V4 with source precedence and selective model adjudication. A rules-only path provides an offline reference. Shared schemas and citation checks provide stable outputs and reproducible comparisons.

On 16 held-out patients and 80 packets, offline V4 caught 32 of 60 discrepancies explicitly, compared with 24 for rules-only. F1 was 69.6% versus 57.1%. Both routed 52 of 60 issues to review. V4 produced 384 review fields and 114 known field-level false alarms, compared with 371 review fields and 101 false alarms for rules-only. Bypassing normalized value comparison introduced 46 strict false positives. Bypassing temporal source selection eliminated the V4 gain in strict detection.

All measured runs were partial and made zero model requests. Live V1 and V2 results, API cost comparisons, and human timing remain unavailable. The result supports targeted investment in normalization and scoped source precedence. It leaves the primary hybrid-versus-LLM claim open.

The next decision is whether to fund a bounded paired live evaluation on the frozen dataset and an independently reviewed follow-up cohort. The local browser flow is demonstrated in [two minutes](DEMO_SCRIPT.md). [Complete research report](RESEARCH_REPORT.md)
