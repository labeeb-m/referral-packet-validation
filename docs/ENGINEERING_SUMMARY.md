# Engineering summary

The prototype reviews a fictional referral packet against multiple original records. The reviewer can jump to exact source excerpts, inspect conflicting evidence, apply a proposed correction to a separate packet draft, and re-run verification. FastAPI provides the results, Next.js renders the workspace, and SQLite stores versions and review history.

The verification services expose an LLM-only baseline, LLM extraction with deterministic comparison, hybrid extraction with deterministic comparison, and V4 with source precedence and selective model adjudication. A rules-only path provides an offline reference. Shared schemas and citation checks provide stable outputs and reproducible comparisons.

On 16 held-out patients and 80 packets, offline V4 caught 32 of 60 discrepancies explicitly, compared with 24 for rules-only. F1 was 69.6% versus 57.1%. Both routed 52 of 60 issues to review. V4 produced 384 review fields and 114 known field-level false alarms, compared with 371 review fields and 101 false alarms for rules-only. Bypassing normalized value comparison introduced 46 strict false positives. Bypassing temporal source selection eliminated the V4 gain in strict detection.

All measured offline runs were partial and made zero model requests. The offline study leaves live cost and human timing unmeasured. The result supports targeted investment in normalization and scoped source precedence. It leaves the primary hybrid-versus-LLM claim open.

The Gemini smoke completed with three requests and five findings. The quota-bounded pilot paired four held-out packets, with 148 labels and five discrepancies. V4 detected three strictly against one for V3 and zero for V1 and V2 under frozen scoring. V4 used six requests on the paired sample versus 12 for V1. All 60 requests included the smoke and a fifth packet interrupted by the cap. V1 evidence failures and field-key mismatches, plus one V2 provider error, limit the comparison.

The public demo disables model calls at the backend. It bundles the V1 smoke as a labeled replay for the exact original SYN-001 packet-02 and runs deterministic verification fresh on other inputs. Draft review and correction remain available at zero LLM cost. [Pilot and deployment instructions](EVALUATION.md#bounded-gemini-pilot)

 The local browser flow is demonstrated in [two minutes](DEMO_SCRIPT.md). [Complete research report](RESEARCH_REPORT.md)
