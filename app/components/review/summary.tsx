import { Activity, CircleAlert, Clock3, Cpu, Layers } from "lucide-react";
import type { Result, Status } from "@/lib/review-data";
import { cost, duration, statuses, warningLabels } from "@/lib/review-view";
import { RunLabel } from "./status";

const summaryStatuses = Object.keys(statuses) as Status[];

export function Summary({ result, unreviewed }: { result: Result | undefined; unreviewed: number }) {
  const diagnostics = [...new Set(result?.attempts.flatMap((attempt) => {
    if (!attempt.action) return [];
    const context = [attempt.http_status && `HTTP ${attempt.http_status}`, attempt.provider_error_code]
      .filter(Boolean).join(" / ");
    return [context ? `${context}. ${attempt.action}` : attempt.action];
  }))];
  return (
    <section className="run-summary surface" aria-label="Verification summary">
      <div className="summary-heading">
        <span className="section-title"><Activity size={17} aria-hidden="true" /> Verification summary</span>
        {result ? <RunLabel status={result.status} /> : <span className="muted">Not run</span>}
        {result?.replay && <span className="mini-tag">Precomputed result</span>}
        {result && <div className="run-telemetry">
          <span><Clock3 size={14} aria-hidden="true" /> {duration(result.elapsed_ms)}</span>
          <span><Cpu size={14} aria-hidden="true" /> {(result.metrics?.llm_requests ?? result.attempts.length).toLocaleString()} {result.replay ? "recorded requests" : "LLM requests"}</span>
          <span><Layers size={14} aria-hidden="true" /> {(result.reported_usage.input_tokens + result.reported_usage.output_tokens).toLocaleString()} reported tokens</span>
          <span>Est. cost {cost(result.estimated_cost_usd)}</span>
        </div>}
      </div>
      {result?.replay && <p className="muted">Recorded on {result.replay.recorded_at.slice(0, 10)} UTC for these exact inputs. This replay made zero live requests. Usage and timing are from the original run.</p>}
      <div className="summary-grid">
        <div className="summary-stat"><strong>{result?.findings.length ?? "—"}</strong><span>Evaluated</span></div>
        {summaryStatuses.map((status) => (
          <div className={"summary-stat tone-" + status.toLowerCase()} key={status}>
            <strong>{result?.counts_by_status[status] ?? "—"}</strong><span>{statuses[status]}</span>
          </div>
        ))}
        <div className="summary-stat"><strong>{result ? unreviewed : "—"}</strong><span>Unreviewed</span></div>
      </div>
      {result && (result.status !== "COMPLETE" || diagnostics.length > 0) && <div className="partial-note">
        <CircleAlert size={17} aria-hidden="true" />
        <div><strong>{result.status === "PARTIAL" ? "Verification is incomplete." :
            result.status === "FAILED" ? "Verification failed." : "A provider request needed attention."}</strong>{" "}
          {result.warnings.map((warning) => warningLabels[warning]).find(Boolean)
            ?? "Inspect processing details for the affected documents or checks."}
          <details><summary>Processing details</summary><ul>{result.warnings.map((warning) => (
            <li key={warning}>{warningLabels[warning] ?? warning.replaceAll("_", " ")}</li>
          ))}{diagnostics.map((diagnostic) => <li key={diagnostic}>{diagnostic}</li>)}</ul>{!result.token_usage_complete && <p>Reported token totals are incomplete.</p>}</details>
        </div>
      </div>}
    </section>
  );
}
