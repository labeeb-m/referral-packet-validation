"use client";

import { useState } from "react";
import { CircleCheck, FileText, FolderInput, Play } from "lucide-react";
import type { CaseOption, Mode, Workspace } from "@/lib/review-data";
import { humanize, modes } from "@/lib/review-view";

type Props = {
  cases: CaseOption[]; caseId: string; packetId: string; mode: Mode; workspace: Workspace | null;
  busy: boolean; loading: boolean; modeVisible: boolean;
  onCase: (id: string) => void; onPacket: (id: string) => void; onMode: (mode: Mode) => void;
  onRun: () => void; onUpload: (data: FormData) => void;
};

export function Intake({ cases, caseId, packetId, mode, workspace, busy, loading, modeVisible, onCase, onPacket, onMode, onRun, onUpload }: Props) {
  const current = cases.find((item) => item.case_id === caseId);
  const [fileError, setFileError] = useState("");
  const [files, setFiles] = useState(false);
  return <section className="intake surface" aria-label="Case and document selection">
    <div className="intake-main">
      <label>Patient case<select value={caseId} onChange={(event) => onCase(event.target.value)} disabled={busy || !cases.length}>
        {!cases.length && <option value="">No cases available</option>}
        {cases.map((item) => <option value={item.case_id} key={item.case_id}>{item.case_id.toUpperCase()} · {item.title}</option>)}
      </select></label>
      <label>Referral packet<select value={packetId} onChange={(event) => onPacket(event.target.value)} disabled={busy || !current}>
        {!current && <option value="">Select a case</option>}
        {current?.packets.map((item) => <option key={item.packet_id} value={item.packet_id}>{item.filename}</option>)}
      </select></label>
      {modeVisible && <label>Verification mode<select value={mode} onChange={(event) => onMode(event.target.value as Mode)} disabled={busy}>
        {Object.entries(modes).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
      </select></label>}
      {modeVisible && <button type="button" className="primary-button run-button" onClick={onRun} disabled={busy || loading || !workspace}>
        <Play size={16} aria-hidden="true" /> {busy ? "Working…" : "Run verification"}
      </button>}
    </div>
    <div className="intake-status">
      {workspace ? <span className="loaded"><CircleCheck size={15} aria-hidden="true" /> {workspace.sources.length} source records and 1 packet loaded</span>
        : <span>{loading ? "Loading case documents…" : "Select a bundled synthetic case to begin."}</span>}
      <button type="button" className="text-button" aria-expanded={files} onClick={() => setFiles(!files)}>
        <FolderInput size={16} aria-hidden="true" /> Documents and uploads
      </button>
    </div>
    {files && <div className="intake-detail">
      {workspace && <ul className="loaded-files" aria-label="Loaded documents">
        {[...workspace.sources, workspace.packet].map((item) =>
          <li key={item.document_id}><FileText size={16} aria-hidden="true" /><strong>{item.original_filename}</strong>
            <span>{humanize(item.metadata.document_type)} · {item.format.toUpperCase()} · {item.pages.length} {item.pages.length === 1 ? "page" : "pages"}</span></li>
        )}
      </ul>}
      <form className="upload-form" key={caseId + ":" + packetId} onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const sources = form.getAll("source_files").filter((entry): entry is File => entry instanceof File && Boolean(entry.name));
        const packet = form.get("packet_file");
        const picked = [...sources, ...(packet instanceof File && packet.name ? [packet] : [])];
        if (!picked.length || sources.length > 15 || picked.some((file) => !/\.(pdf|txt|json)$/i.test(file.name) || !file.size || file.size > 5 * 1024 * 1024)) {
          setFileError("Choose up to 15 source files and one packet in PDF, TXT, or JSON. Each file must be nonempty and at most 5 MiB.");
          return;
        }
        setFileError("");
        const data = new FormData();
        data.set("case_id", caseId);
        data.set("packet_id", packetId);
        for (const item of sources) data.append("source_files", item);
        if (packet instanceof File && packet.name) data.set("packet_file", packet);
        onUpload(data);
      }}>
        <p>Upload unchanged files from this bundled synthetic case. The remaining documents load from the bundle.</p>
        <label>Source files<input type="file" name="source_files" accept=".pdf,.txt,.json" multiple /></label>
        <label>Packet file<input type="file" name="packet_file" accept=".pdf,.txt,.json" /></label>
        <button type="submit" className="secondary-button" disabled={busy || loading || !current}>Load selected files</button>
        {fileError && <p role="alert" className="inline-error">{fileError}</p>}
      </form>
    </div>}
  </section>;
}
