"use client";

import { useEffect, useMemo, useState } from "react";
import { ClipboardCheck, FlaskConical, GitCompareArrows, History, LayoutGrid, RefreshCw } from "lucide-react";
import {
  type CaseOption, type Evidence, type Finding, type Mode, type ReviewEvent, type RunRecord,
  type Workspace, post, recordsPath, reviewRequest,
} from "@/lib/review-data";
import { defaultFilters, evidenceSpan, filterFindings, latestDecisions, modes, reviews } from "@/lib/review-view";
import { AuditPanel } from "./audit";
import { ComparePanel, type ComparisonEntry } from "./compare";
import { DocumentViewer } from "./document-viewer";
import { type Decision, FindingsPanel } from "./findings";
import { Intake } from "./intake";
import { Summary } from "./summary";

type Tab = "review" | "compare" | "audit";
const selectionKey = "referral-verify-selection";
const tabs = [
  { key: "review", label: "Review workspace", Icon: LayoutGrid },
  { key: "compare", label: "Compare modes", Icon: GitCompareArrows },
  { key: "audit", label: "Audit history", Icon: History },
] as const;

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "Something went wrong. Retry the request.";
}

export function ReviewWorkspace() {
  const [cases, setCases] = useState<CaseOption[]>([]);
  const [selection, setSelection] = useState({ caseId: "", packetId: "" });
  const [retry, setRetry] = useState(0);
  const [loading, setLoading] = useState(true);
  const [operation, setOperation] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [tab, setTab] = useState<Tab>("review");
  const [mode, setMode] = useState<Mode>("v4");
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [record, setRecord] = useState<RunRecord | null>(null);
  const [events, setEvents] = useState<ReviewEvent[]>([]);
  const [filters, setFilters] = useState(defaultFilters);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [sourceId, setSourceId] = useState("");
  const [sourcePage, setSourcePage] = useState(1);
  const [packetPage, setPacketPage] = useState(1);
  const [focusedEvidence, setFocusedEvidence] = useState<Evidence | null>(null);
  const [comparison, setComparison] = useState<ComparisonEntry[]>([]);
  const [comparisonVersion, setComparisonVersion] = useState<number>();

  const { caseId, packetId } = selection;
  const busy = operation !== null;
  const result = record?.result;
  const decisions = useMemo(() => latestDecisions(events, result?.run_id ?? ""), [events, result?.run_id]);
  const visible = result ? filterFindings(result.findings, filters, decisions) : [];
  const selected = result?.findings.find((item) => item.finding_id === selectedId) ?? null;
  const source = workspace?.sources.find((item) => item.document_id === sourceId) ?? workspace?.sources[0];
  const readingRunVersion = record?.version_id === workspace?.version.version_id;
  const latest = workspace?.versions.find((item) => item.version_id === workspace.latest_version_id);
  const unreviewed = result?.findings.filter((item) =>
    (decisions.get(item.finding_id)?.decision ?? item.review_status) === "PENDING").length ?? 0;

  useEffect(() => {
    if (caseId) return;
    const controller = new AbortController();
    reviewRequest<CaseOption[]>("/cases", { signal: controller.signal }).then((options) => {
      setCases(options);
      let saved: { caseId?: string; packetId?: string } | null = null;
      try {
        saved = JSON.parse(localStorage.getItem(selectionKey) ?? "null");
      } catch {
        // A blocked storage policy or an invalid value still allows bundled selection.
      }
      const first = options.find((item) => item.case_id === saved?.caseId) ?? options[0];
      const packet = first?.packets.find((item) => item.packet_id === saved?.packetId) ?? first?.packets[0];
      if (first && packet) setSelection({ caseId: first.case_id, packetId: packet.packet_id });
      else setLoading(false);
    }).catch((failure) => {
      if (!controller.signal.aborted) {
        setError(errorMessage(failure));
        setLoading(false);
      }
    });
    return () => controller.abort();
  }, [caseId, retry]);

  useEffect(() => {
    if (!caseId || !packetId) return;
    const controller = new AbortController();
    const open = async () => {
      try {
        const data = await reviewRequest<Workspace>("/workspaces", {
          ...post({ case_id: caseId, packet_id: packetId }), signal: controller.signal,
        });
        const history = await reviewRequest<ReviewEvent[]>(recordsPath(data.workspace_id) + "/history", { signal: controller.signal });
        if (controller.signal.aborted) return;
        setWorkspace(data);
        setEvents(history);
        try {
          localStorage.setItem(selectionKey, JSON.stringify({ caseId, packetId }));
        } catch {
          // Review decisions are stored on the server regardless of browser preferences.
        }
        setSourceId(data.sources[0]?.document_id ?? "");
        setSourcePage(1);
        setPacketPage(1);
      } catch (failure) {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    void open();
    return () => controller.abort();
  }, [caseId, packetId, retry]);

  function choose(nextCase: string, nextPacket: string) {
    if (nextCase === caseId && nextPacket === packetId) return;
    setSelection({ caseId: nextCase, packetId: nextPacket });
    setWorkspace(null);
    setRecord(null);
    setEvents([]);
    setComparison([]);
    setComparisonVersion(undefined);
    setSelectedId(null);
    setFocusedEvidence(null);
    setFilters(defaultFilters);
    setLoading(true);
    setError("");
    setConfirmation("");
  }

  async function perform(label: string, action: () => Promise<void>) {
    setOperation(label);
    setError("");
    setConfirmation("");
    try {
      await action();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setOperation(null);
    }
  }

  function move(evidence: Evidence) {
    const span = evidenceSpan(evidence);
    if (!span) return;
    if (evidence.document_role === "source_record") {
      setSourceId(evidence.document_id);
      setSourcePage(span.page_number);
    } else {
      setPacketPage(span.page_number);
    }
    setFocusedEvidence(evidence);
  }

  function selectFinding(finding: Finding) {
    setSelectedId(finding.finding_id);
    setFocusedEvidence(null);
    const sourceEvidence = finding.source_evidence[0] ?? finding.superseded_source_evidence[0];
    const packetEvidence = finding.packet_evidence[0];
    if (sourceEvidence) move(sourceEvidence);
    if (packetEvidence) {
      setPacketPage(evidenceSpan(packetEvidence)?.page_number ?? 1);
      if (!sourceEvidence) setFocusedEvidence(packetEvidence);
    }
    if (workspace && record && !readingRunVersion) {
      void perform("Opening the run’s packet version…", async () => {
        setWorkspace(await reviewRequest<Workspace>(recordsPath(workspace.workspace_id) + "?version_id=" + record.version_id));
      });
    }
  }

  function showRecord(next: RunRecord, findingId?: string) {
    setRecord(next);
    setFocusedEvidence(null);
    setTab("review");
    const nextFilters = findingId ? { status: "", category: "", review: "", method: "" } : defaultFilters;
    setFilters(nextFilters);
    const finding = findingId ? next.result.findings.find((item) => item.finding_id === findingId) :
      filterFindings(next.result.findings, nextFilters, new Map())[0];
    setSelectedId(finding?.finding_id ?? null);
    const sourceEvidence = finding?.source_evidence[0] ?? finding?.superseded_source_evidence[0];
    const packetEvidence = finding?.packet_evidence[0];
    setSourcePage(1);
    setPacketPage(packetEvidence ? evidenceSpan(packetEvidence)?.page_number ?? 1 : 1);
    if (sourceEvidence) move(sourceEvidence);
    else if (packetEvidence) setFocusedEvidence(packetEvidence);
  }

  function verify() {
    if (!workspace) return;
    void perform("Verifying the latest packet version…", async () => {
      const base = recordsPath(workspace.workspace_id);
      const next = await reviewRequest<RunRecord>(base + "/runs", post({ version_id: workspace.latest_version_id, pipeline: mode }));
      setWorkspace(await reviewRequest<Workspace>(base + "?version_id=" + next.version_id));
      showRecord(next);
      setConfirmation("Verification saved for the selected packet version.");
    });
  }

  function openRun(runId: string, findingId?: string) {
    if (!workspace || !runId) return;
    void perform("Opening verification run…", async () => {
      const base = recordsPath(workspace.workspace_id);
      const next = await reviewRequest<RunRecord>(base + "/runs/" + runId);
      setWorkspace(await reviewRequest<Workspace>(base + "?version_id=" + next.version_id));
      setMode(next.mode);
      showRecord(next, findingId);
    });
  }

  function viewVersion(versionId: string, evidence?: Evidence) {
    if (!workspace) return;
    void perform("Opening packet version…", async () => {
      setWorkspace(await reviewRequest<Workspace>(recordsPath(workspace.workspace_id) + "?version_id=" + versionId));
      setPacketPage(1);
      setFocusedEvidence(null);
      if (evidence) move(evidence);
    });
  }

  function openEvidence(entry: Evidence) {
    if (entry.document_role === "referral_packet" && record && !readingRunVersion) {
      viewVersion(record.version_id, entry);
    } else {
      move(entry);
    }
  }

  function review(decision: Decision) {
    if (!workspace || !record || !selected) return;
    void perform("Saving review decision…", async () => {
      const base = recordsPath(workspace.workspace_id);
      const event = await reviewRequest<ReviewEvent>(base + "/reviews", post({
        ...decision, request_id: crypto.randomUUID(), run_id: record.result.run_id,
        finding_id: selected.finding_id, expected_version_id: workspace.latest_version_id,
      }));
      setEvents((existing) => [event, ...existing.filter((item) => item.event_id !== event.event_id)]);
      setConfirmation(event.applied_value ? "Correction saved to a new packet draft." :
        event.decision === "PENDING" ? "Finding left unresolved. Review saved to audit history." :
          reviews[event.decision] + " decision saved to audit history.");
      setWorkspace(await reviewRequest<Workspace>(base + "?version_id=" + workspace.version.version_id));
    });
  }

  function upload(data: FormData) {
    void perform("Checking bundled synthetic files…", async () => {
      const loaded = await reviewRequest<Workspace>("/workspaces/upload", { method: "POST", body: data });
      setWorkspace(loaded);
      setSourceId(loaded.sources[0]?.document_id ?? "");
      setSourcePage(1);
      setPacketPage(1);
      setEvents(await reviewRequest<ReviewEvent[]>(recordsPath(loaded.workspace_id) + "/history"));
      setConfirmation("Approved synthetic files loaded.");
    });
  }

  function compare(selectedModes: Mode[]) {
    if (!workspace) return;
    void perform("Running the selected verification modes…", async () => {
      setComparisonVersion(workspace.version.version_number);
      setComparison(selectedModes.map((key) => ({ mode: key })));
      const base = recordsPath(workspace.workspace_id);
      for (const key of selectedModes) {
        let item: ComparisonEntry;
        try {
          const compared = await reviewRequest<RunRecord>(base + "/runs", post({ version_id: workspace.version.version_id, pipeline: key }));
          item = { mode: key, record: compared };
        } catch (failure) {
          item = { mode: key, error: errorMessage(failure) };
        }
        setComparison((existing) => existing.map((entry) => entry.mode === key ? item : entry));
      }
      setWorkspace(await reviewRequest<Workspace>(base + "?version_id=" + workspace.version.version_id));
    });
  }

  const sourceMarks = selected ? [...selected.source_evidence, ...selected.superseded_source_evidence]
    .map((evidence) => ({ evidence, shade: selected.status.toLowerCase(), active: focusedEvidence === evidence })) : [];
  const activePacketEvidence = focusedEvidence?.document_role === "referral_packet"
    ? focusedEvidence : selected?.packet_evidence[0];
  const packetMarks = readingRunVersion ? (result?.findings ?? []).flatMap((finding) => finding.packet_evidence
    .map((evidence) => ({ evidence, shade: finding.status.toLowerCase(), active: activePacketEvidence === evidence }))) : [];

  return <>
    <a className="skip-link" href="#content">Skip to workspace</a>
    <header className="masthead">
      <div className="masthead-inner">
        <div className="brand"><span className="brand-icon"><ClipboardCheck size={23} aria-hidden="true" /></span>
          <div><strong>Referral Verify</strong><span>Packet verification workspace</span></div></div>
        <nav aria-label="Workspace views">
          {tabs.map(({ key, label, Icon }) => <button type="button" key={key} aria-current={tab === key ? "page" : undefined}
            onClick={() => setTab(key)} disabled={busy}><Icon size={16} aria-hidden="true" />{label}</button>)}
        </nav>
        <div className="synthetic-badge"><FlaskConical size={15} aria-hidden="true" /> Synthetic data only</div>
      </div>
    </header>
    <main id="content" className="workspace-shell">
      <div className="workspace-intro">
        <div><h1>{tab === "review" ? "Referral packet review" : tab === "compare" ? "Compare verification modes" : "Review activity"}</h1>
          <p>{tab === "review" ? "Inspect discrepancies and trace every finding back to the record."
            : tab === "compare" ? "Compare how each verification mode processes the same synthetic packet."
            : "Trace reviewer decisions to the original run and the resulting draft."}</p></div>
        <span className="prototype-label">Research prototype</span>
      </div>
      <Intake cases={cases} caseId={caseId} packetId={packetId} mode={mode} workspace={workspace} busy={busy}
        loading={loading} modeVisible={tab === "review"}
        onCase={(id) => choose(id, cases.find((item) => item.case_id === id)?.packets[0]?.packet_id ?? "")}
        onPacket={(id) => choose(caseId, id)} onMode={setMode} onRun={verify} onUpload={upload} />
      {operation && <p className="work-notice" role="status">{operation}</p>}
      {error && <div className="work-error" role="alert"><strong>{error}</strong>
        {!workspace ? <button type="button" className="secondary-button" onClick={() => { setError(""); setLoading(true); setRetry(retry + 1); }}>Retry loading</button>
          : <button type="button" className="secondary-button" onClick={() => setError("")}>Dismiss</button>}
      </div>}
      {confirmation && <p className="work-confirmation" role="status">{confirmation}</p>}
      {tab === "review" ? <>
        <Summary result={result} unreviewed={unreviewed} />
        {workspace && <section className="revision-toolbar" aria-label="Packet versions and verification runs">
          <div><strong>{workspace.version.version_number === 0 ? "Original packet" : "Draft v" + workspace.version.version_number}</strong>
            <span>{record ? " · " + modes[record.mode] + " results for v" + (workspace.versions.find((item) => item.version_id === record.version_id)?.version_number ?? "?") : " · Select a mode to verify"}</span></div>
          <div className="revision-actions">
            {workspace.runs.length > 0 && <label className="inline-select">Previous runs<select aria-label="Previous runs" value={record?.result.run_id ?? ""}
              disabled={busy} onChange={(event) => openRun(event.target.value)}>
              <option value="">Select a run</option>
              {workspace.runs.map((run) => <option key={run.run_id} value={run.run_id}>{modes[run.mode]} · v{workspace.versions.find((item) => item.version_id === run.version_id)?.version_number ?? "?"} · {new Date(run.created_at).toLocaleTimeString()}</option>)}
            </select></label>}
            {workspace.versions.length > 1 && <label className="inline-select">Packet version
              <select value={workspace.version.version_id} disabled={busy} onChange={(event) => viewVersion(event.target.value)}>
                {workspace.versions.map((item) => <option value={item.version_id} key={item.version_id}>
                  {item.version_number === 0 ? "Original v0" : "Draft v" + item.version_number}
                </option>)}
              </select>
            </label>}
            {record && !readingRunVersion &&
              <button type="button" className="secondary-button" disabled={busy} onClick={() => viewVersion(record.version_id)}>View run packet</button>}
            {latest && latest.version_number > 0 && <button type="button" className="secondary-button" disabled={busy} onClick={verify}>
              <RefreshCw size={15} aria-hidden="true" /> Reverify draft</button>}
          </div>
        </section>}
        <div className="review-grid">
          <DocumentViewer title="Source records" document={source} documents={workspace?.sources ?? []}
            page={sourcePage} onPage={setSourcePage} onDocument={(id) => { setSourceId(id); setSourcePage(1); setFocusedEvidence(null); }}
            marks={sourceMarks} result={result} />
          <DocumentViewer title="Referral packet" document={workspace?.packet} page={packetPage} onPage={setPacketPage}
            marks={packetMarks} result={readingRunVersion ? result : undefined} version={workspace?.version.version_number}
            omitted={readingRunVersion && selected?.status === "MISSING" && !selected.packet_evidence.length}
            unsupported={readingRunVersion && selected?.status === "UNSUPPORTED"} />
          <FindingsPanel findings={result?.findings ?? []} visible={visible} selected={selected} hasRun={Boolean(result)}
            filters={filters} decisions={decisions} documents={workspace ? [...workspace.sources, workspace.packet] : []} busy={busy}
            onFilter={(next) => { setFilters(next); setSelectedId(null); setFocusedEvidence(null); }}
            onSelect={selectFinding} onEvidence={openEvidence} onDecision={review} />
        </div>
      </> : tab === "compare" ? <ComparePanel entries={comparison} version={comparisonVersion ?? workspace?.version.version_number}
        busy={busy} available={Boolean(workspace)} onRun={compare} />
        : <AuditPanel events={events} versions={workspace?.versions ?? []} onRun={openRun} />}
      <footer>Documentation consistency review for synthetic cases. Review completion does not authorize clinical care or discharge.</footer>
    </main>
  </>;
}
