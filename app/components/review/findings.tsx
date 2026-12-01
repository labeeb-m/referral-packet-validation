"use client";

import { useState } from "react";
import { ClipboardList, FileText, Filter, PencilLine, SearchCheck } from "lucide-react";
import type { DocumentSnapshot, Evidence, Finding, ReviewEvent, ReviewStatus } from "@/lib/review-data";
import {
  categories, categoryKey, evidenceSpan, fieldPath, fieldTitle, humanize, reviews, statuses, valueText,
  type Filters,
} from "@/lib/review-view";
import { StatusLabel } from "./status";

export type Decision = { decision: ReviewStatus; reviewer: string; note: string; replacement?: string };

function ReviewEditor({ finding, decision, busy, onDecision }: {
  finding: Finding; decision?: ReviewEvent; busy: boolean; onDecision: (decision: Decision) => void;
}) {
  const suggestion = finding.correction?.suggested_replacement ?? finding.suggested_correction;
  const actionable = Boolean(suggestion && finding.source_evidence.length && ["MISSING", "CONTRADICTED"].includes(finding.status));
  const [reviewer, setReviewer] = useState("demo-reviewer");
  const [note, setNote] = useState(decision?.note ?? "");
  const [editing, setEditing] = useState(false);
  const [replacement, setReplacement] = useState(suggestion ?? "");
  const submit = (action: ReviewStatus) => onDecision({
    decision: action, reviewer, note, ...(action === "EDITED" ? { replacement } : {}),
  });
  const applied = decision?.decision === "ACCEPTED" || decision?.decision === "EDITED";
  return (
    <div className="review-editor">
      {actionable && <div className="suggestion">
        <strong><PencilLine size={15} aria-hidden="true" /> Suggested correction</strong>
        <p>{suggestion}</p>
        {finding.status === "MISSING" && <small>Will add the documented field to a new packet draft.</small>}
      </div>}
      {finding.status === "UNCERTAIN" && <p className="manual-note">Record a review note for unresolved or conflicting evidence.</p>}
      <label>Reviewer ID<input value={reviewer} maxLength={60} onChange={(event) => setReviewer(event.target.value)} /></label>
      <label>Review note<textarea value={note} maxLength={2000} onChange={(event) => setNote(event.target.value)} rows={2} placeholder="Optional context for the audit history" /></label>
      {actionable && !applied && <div className="review-actions">
        <button type="button" className="primary-button" onClick={() => submit("ACCEPTED")} disabled={busy || !reviewer.trim()}>Accept correction</button>
        <button type="button" className="secondary-button" onClick={() => submit("REJECTED")} disabled={busy || !reviewer.trim()}>Reject</button>
        <button type="button" className="secondary-button" onClick={() => setEditing(!editing)} aria-expanded={editing} disabled={busy}>Edit suggestion</button>
      </div>}
      {editing && !applied && <div className="edit-box">
        <label>Replacement value<textarea value={replacement} maxLength={1200} onChange={(event) => setReplacement(event.target.value)} rows={2} /></label>
        <button type="button" className="primary-button" disabled={busy || !reviewer.trim() || !replacement.trim()} onClick={() => submit("EDITED")}>Save edited correction</button>
      </div>}
      {applied ? <p className="muted">Applied to a draft version. Reverify the draft to see updated findings.</p> :
        <button type="button" className="text-button" disabled={busy || !reviewer.trim()} onClick={() => submit("PENDING")}>Leave unresolved{note.trim() ? " and save note" : ""}</button>}
    </div>
  );
}

function EvidenceList({ title, entries, documents, onEvidence }: {
  title: string; entries: Evidence[]; documents: DocumentSnapshot[]; onEvidence: (evidence: Evidence) => void;
}) {
  if (!entries.length) return null;
  return <div className="references">
    <h4>{title}</h4>
    {entries.map((entry, index) => {
      const doc = documents.find((document) => document.document_id === entry.document_id);
      const page = evidenceSpan(entry)?.page_number;
      return <button className="reference-button" type="button" key={entry.document_id + ":" + index} onClick={() => onEvidence(entry)}>
        <span><FileText size={14} aria-hidden="true" /> {doc?.original_filename ?? humanize(entry.document_type)}{page ? " · Page " + page : ""}</span>
        <span className="reference-quote">{entry.quote}</span>
      </button>;
    })}
  </div>;
}

type Props = {
  findings: Finding[]; visible: Finding[]; selected: Finding | null; hasRun: boolean;
  filters: Filters; decisions: Map<string, ReviewEvent>; documents: DocumentSnapshot[]; busy: boolean;
  onFilter: (filters: Filters) => void; onSelect: (finding: Finding) => void;
  onEvidence: (evidence: Evidence) => void; onDecision: (decision: Decision) => void;
};

export function FindingsPanel({ findings, visible, selected, hasRun, filters, decisions, documents, busy, onFilter, onSelect, onEvidence, onDecision }: Props) {
  const methodNames = new Set(findings.flatMap((finding) => [
    finding.method, ...[...finding.source_evidence, ...finding.packet_evidence].map((item) => item.method),
  ]));
  const set = (key: keyof Filters, value: string) => onFilter({ ...filters, [key]: value });
  return (
    <section className="findings-pane surface" aria-labelledby="findings-heading">
      <div className="pane-heading"><h2 id="findings-heading"><ClipboardList size={18} aria-hidden="true" /> Findings</h2>
        <span className="mini-tag">{visible.length} of {findings.length}</span></div>
      <div className="filters">
        <div className="filter-title"><Filter size={15} aria-hidden="true" /> Filter findings</div>
        <div className="filter-grid">
          <label>Status<select aria-label="Status" value={filters.status} onChange={(event) => set("status", event.target.value)}>
            <option value="issues">Discrepancies</option><option value="">All statuses</option>
            {Object.entries(statuses).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select></label>
          <label>Category<select aria-label="Category" value={filters.category} onChange={(event) => set("category", event.target.value)}>
            <option value="">All categories</option>
            {Object.entries(categories).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select></label>
          <label>Review<select aria-label="Review" value={filters.review} onChange={(event) => set("review", event.target.value)}>
            <option value="">All decisions</option>
            {Object.entries(reviews).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select></label>
          <label>Method<select aria-label="Method" value={filters.method} onChange={(event) => set("method", event.target.value)}>
            <option value="">All methods</option>
            {[...methodNames].sort().map((method) => <option value={method} key={method}>{humanize(method)}</option>)}
          </select></label>
        </div>
      </div>
      {!hasRun || !visible.length ? <div className="findings-empty">
        <SearchCheck size={25} aria-hidden="true" />
        <strong>{hasRun ? "No findings match these filters" : "No findings yet"}</strong>
        <p>{hasRun ? "Change the filters to see additional findings." : "Run verification to review discrepancies and their evidence."}</p>
      </div> : <div className="findings-list" aria-label="Finding list">
        {visible.map((item) => (
          <button type="button" key={item.finding_id} className="finding-row" aria-pressed={selected?.finding_id === item.finding_id} onClick={() => onSelect(item)}>
            <span className="finding-name"><strong>{fieldTitle(fieldPath(item))}</strong>
              <small>{categories[categoryKey(item)] ?? humanize(categoryKey(item))}</small></span>
            <StatusLabel status={item.status} />
          </button>
        ))}
      </div>}
      {selected && <article className="finding-detail" aria-label="Selected finding">
        <header><div><span className="muted">{categories[categoryKey(selected)] ?? humanize(categoryKey(selected))}</span>
          <h3>{fieldTitle(fieldPath(selected))}</h3></div>
          <StatusLabel status={selected.status} /></header>
        <p className="finding-explanation">{selected.explanation}</p>
        <dl className="value-pair">
          <div><dt>Source value</dt><dd>{valueText(selected.source_evidence[0]?.raw_value)}</dd></div>
          <div><dt>Packet value</dt><dd>{valueText(selected.correction?.original_packet_value ?? selected.packet_evidence[0]?.raw_value)}</dd></div>
        </dl>
        <p className="finding-method">{humanize(selected.method)} verification · {reviews[decisions.get(selected.finding_id)?.decision ?? selected.review_status]}</p>
        <EvidenceList title={selected.status === "UNCERTAIN" && selected.source_evidence.length > 1 ? "Competing source evidence" : "Source evidence"} entries={selected.source_evidence} documents={documents} onEvidence={onEvidence} />
        <EvidenceList title="Superseded source evidence" entries={selected.superseded_source_evidence} documents={documents} onEvidence={onEvidence} />
        <EvidenceList title="Packet evidence" entries={selected.packet_evidence} documents={documents} onEvidence={onEvidence} />
        <ReviewEditor key={selected.finding_id} finding={selected} decision={decisions.get(selected.finding_id)} busy={busy} onDecision={onDecision} />
      </article>}
    </section>
  );
}
