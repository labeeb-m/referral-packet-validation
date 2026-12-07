# Engineering summary

The Referral Packet Verification Engine compares a fictional hospital-to-skilled-nursing referral against its source records. Reviewers can inspect exact evidence and conflicting documents, apply an evidence-supported edit to a separate draft, and re-verify it. Next.js renders the workbench, FastAPI runs verification, and SQLite stores revisions and decisions.

The engine exposes four independently runnable approaches plus rules-only. V1 uses model extraction and comparison. V2 replaces comparison with deterministic logic. V3 adds structured and text extraction with model fallback. V4 adds source precedence, targeted semantic adjudication when eligible, and review-only proposals. Shared evidence validation, typed contracts, and canonical entity IDs keep findings traceable. The evaluation runner freezes configuration and input hashes, budgets attempts and tokens, and checkpoints completed work.

On 80 previously inspected held-out packets from 16 synthetic patients, final offline V4 routed 55 of 60 discrepancies to review, up from 52. Known false review alarms fell from 114 to 60. Gold evidence support among judged review fields rose from 61.1% to 76.7%, and extraction field coverage rose from 98.2% to 99.4%. Strict F1 fell from 69.6% to 66.7% as some conflicting allergy findings became uncertain. Removing temporal reconciliation reduced final V4 F1 to 53.7%.

The final live Gemini pilot paired four packets and 148 claims. V4 caught three of five labeled discrepancies and completed with six extraction requests. V1 caught one of five, used 19 requests, and had incomplete token telemetry. V4 executed zero semantic comparisons on this sample. The result is too small to support a general advantage, and no clinical validation or reviewer timing was conducted.

The keyless public demo blocks external model calls. It runs deterministic verification fresh and shows the earlier V1 smoke as a historical precomputed replay for the exact same synthetic inputs. The local review history is a demonstration of traceability. [Two-minute demo](DEMO_SCRIPT.md) ? [Research report](RESEARCH_REPORT.md) ? [Sanitized benchmark snapshot](benchmark-release.json)
