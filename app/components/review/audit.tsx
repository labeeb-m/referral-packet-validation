import { History } from "lucide-react";
import type { ReviewEvent, Version } from "@/lib/review-data";
import { fieldTitle, reviews, valueText } from "@/lib/review-view";

export function AuditPanel({ events, versions, onRun }: {
  events: ReviewEvent[]; versions: Version[]; onRun: (runId: string, findingId: string) => void;
}) {
  const byId = new Map(versions.map((item) => [item.version_id, item.version_number]));
  return <section className="wide-panel surface" aria-labelledby="audit-title">
    <div className="pane-heading"><h2 id="audit-title"><History size={19} aria-hidden="true" /> Audit history</h2>
      <span className="mini-tag">{events.length} {events.length === 1 ? "event" : "events"}</span></div>
    <div className="wide-content">
      <p className="muted">Local review decisions and the packet versions they produced.</p>
      {events.length ? <div className="table-wrap"><table className="data-table audit-table">
        <caption className="sr-only">Review events for this workspace</caption>
        <thead><tr><th>Finding and run</th><th>Decision</th><th>Values</th><th>Reviewer and note</th><th>Packet version</th><th>Recorded</th></tr></thead>
        <tbody>{events.map((event) => <tr key={event.event_id}>
          <th scope="row"><button type="button" className="text-button" onClick={() => onRun(event.run_id, event.finding_id)}>{fieldTitle(event.field_path)}</button>
            <small className="audit-id">Run {event.run_id}</small><small className="audit-id">Finding {event.finding_id}</small></th>
          <td><strong>{event.decision === "PENDING" ? "Left unresolved" : reviews[event.decision]}</strong></td>
          <td><div>Previous · {valueText(event.previous_value)}</div><div>Proposed · {event.proposed_value ?? "—"}</div>
            {event.applied_value && <div>Applied · {event.applied_value}</div>}</td>
          <td><strong>{event.reviewer}</strong><p>{event.note || "—"}</p></td>
          <td>v{byId.get(event.run_version_id) ?? "?"} reviewed · v{byId.get(event.version_id) ?? "?"} recorded</td>
          <td>{new Date(event.created_at).toLocaleString()}</td>
        </tr>)}</tbody>
      </table></div> : <p className="empty-message">Review decisions will appear here after you save them.</p>}
      <p className="benchmark-note">This local history is for the synthetic prototype and reviewer traceability.</p>
    </div>
  </section>;
}
