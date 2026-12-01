"use client";

import { useEffect, useRef } from "react";
import { BookOpenText, FileText } from "lucide-react";
import type { DocumentSnapshot, Evidence, Result } from "@/lib/review-data";
import { dateText, evidenceSpan, highlightSegments, humanize } from "@/lib/review-view";

type Mark = { evidence: Evidence; shade: string; active?: boolean };
type Props = {
  title: string;
  document?: DocumentSnapshot;
  documents?: DocumentSnapshot[];
  page: number;
  onPage: (page: number) => void;
  onDocument?: (id: string) => void;
  marks: Mark[];
  omitted?: boolean;
  unsupported?: boolean;
  result?: Result;
  version?: number;
};

export function DocumentViewer({ title, document, documents, page, onPage, onDocument, marks, omitted, unsupported, result, version }: Props) {
  const viewer = useRef<HTMLDivElement>(null);
  const text = document?.pages.find((item) => item.number === page)?.text ?? "";
  const visible = marks.filter(({ evidence }) => evidence.document_id === document?.document_id && evidenceSpan(evidence)?.page_number === page);
  const active = visible.find((item) => item.active)?.evidence;
  const segments = highlightSegments(text, visible);
  useEffect(() => {
    const container = viewer.current;
    if (!container) return;
    const selected = container.querySelector("[data-active='true']");
    if (selected) {
      container.scrollTop += selected.getBoundingClientRect().top - container.getBoundingClientRect().top - 30;
    } else {
      container.scrollTop = 0;
    }
  }, [active, document?.document_id, page]);

  const coverage = result?.coverage.find((entry) => entry.document_id === document?.document_id);
  const Icon = documents ? BookOpenText : FileText;
  const id = documents ? "source-document" : "packet";
  return (
    <section className="viewer-pane surface" aria-labelledby={id + "-heading"}>
      <div className="pane-heading">
        <h2 id={id + "-heading"}><Icon size={18} aria-hidden="true" />{title}</h2>
        <span className="mini-tag">{documents ? documents.length + " records" : version === undefined ? "Packet" : version === 0 ? "Original" : "Draft v" + version}</span>
      </div>
      {document ? <>
        <div className="viewer-toolbar">
          {documents ? <>
            <label className="sr-only" htmlFor="source-document">Source document</label>
            <select id="source-document" value={document.document_id} onChange={(event) => onDocument?.(event.target.value)}>
              {documents.map((item) => <option key={item.document_id} value={item.document_id}>{item.original_filename}</option>)}
            </select>
          </> : <strong className="packet-filename">{document.original_filename}</strong>}
          <div className="document-meta">
            <span>{humanize(document.metadata.document_type)}</span>
            <span>{document.metadata.effective_at ? "Effective " : document.metadata.created_at ? "Created " : ""}
              {dateText(document.metadata.effective_at ?? document.metadata.created_at)}</span>
          </div>
          <div className="page-controls">
            <button type="button" className="small-button" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</button>
            <span aria-live="polite">Page {page} of {document.pages.length}</span>
            <button type="button" className="small-button" disabled={page >= document.pages.length} onClick={() => onPage(page + 1)}>Next</button>
          </div>
          {coverage && (coverage.unavailable_pages.length > 0 || coverage.unassessed_categories.length > 0) &&
            <p className="document-coverage">Partial document coverage</p>}
          {omitted && <p className="omission">Missing field · No corresponding packet text</p>}
          {unsupported && <p className="omission unsupported-note">Unsupported claim: No support found in the assessed source scope</p>}
        </div>
        <div className="document-text" ref={viewer} aria-label={title + " text"} tabIndex={0}>
          {text.trim() ? <pre data-testid={documents ? "source-text" : "packet-text"}>{segments.map((segment) => (
            segment.shade ? <mark key={segment.start} className={"mark-" + segment.shade} data-active={segment.active || undefined}>{segment.text}</mark>
              : <span key={segment.start}>{segment.text}</span>
          ))}</pre> : <p className="empty-message">This page has no readable extracted text.</p>}
        </div>
      </> : <p className="empty-message">Load a synthetic case to inspect its documents.</p>}
    </section>
  );
}
