"use client";

import { useState } from "react";
import { GitCompareArrows } from "lucide-react";
import pilot from "@/docs/gemini-pilot.json";
import benchmark from "@/docs/heldout-benchmark.json";
import type { Mode, RunRecord, Status } from "@/lib/review-data";
import { cost, duration, fieldPath, fieldTitle, modes } from "@/lib/review-view";
import { RunLabel, StatusLabel } from "./status";

const benchmarkPercent = new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 1 });

function formatPercent(value: number | null) {
  return value === null ? "Unavailable" : benchmarkPercent.format(value);
}

export type ComparisonEntry = { mode: Mode; record?: RunRecord; error?: string };

export function ComparePanel({ entries, version, busy, available, onRun }: {
  entries: ComparisonEntry[]; version?: number; busy: boolean; available: boolean; onRun: (modes: Mode[]) => void;
}) {
  const [selected, setSelected] = useState<Mode[]>(["v3", "v4"]);
  const [differencesOnly, setDifferencesOnly] = useState(true);
  const fields = [...new Set(entries.flatMap(({ record }) => record?.result.findings.map(fieldPath) ?? []))].sort();
  const resultRows = fields.map((field) => {
    const statuses = entries.map(({ record }) => [...new Set(record?.result.findings
      .filter((finding) => fieldPath(finding) === field).map(({ status }) => status) ?? [])].sort() as Status[]);
    const signatures = statuses.filter((_, index) => entries[index].record).map((value) => value.join(","));
    return { field, statuses, different: new Set(signatures).size > 1 };
  }).filter((entry) => !differencesOnly || entry.different);
  return <section className="wide-panel surface" aria-labelledby="compare-title">
    <div className="pane-heading"><h2 id="compare-title"><GitCompareArrows size={19} aria-hidden="true" /> Architecture comparison</h2>
      {version !== undefined && <span className="mini-tag">Packet v{version}</span>}</div>
    <div className="wide-content">
      <p className="muted">Run multiple modes on the same packet version and compare classifications and reported usage.</p>
      <div className="mode-choice">
        {Object.entries(modes).map(([key, label]) => <label key={key} className="checkbox-label">
          <input type="checkbox" checked={selected.includes(key as Mode)} disabled={busy}
            onChange={(event) => setSelected(event.target.checked ? [...selected, key as Mode] : selected.filter((item) => item !== key))} />{label}
        </label>)}
        <button type="button" className="primary-button" disabled={busy || !available || selected.length < 2}
          onClick={() => onRun(selected)}>{busy ? "Comparing modes…" : "Run comparison"}</button>
      </div>
      {entries.length > 0 ? <>
        <div className="table-wrap"><table className="data-table">
          <caption className="sr-only">Verification metrics by mode</caption>
          <thead><tr><th>Mode</th><th>Outcome</th><th>Runtime</th><th>Requests</th><th>Reported tokens</th><th>Est. cost</th><th>Uncertain</th></tr></thead>
          <tbody>{entries.map(({ mode, record, error }) => {
            const result = record?.result;
            return <tr key={mode}><th scope="row">{modes[mode]}</th>
              <td>{error ? <span className="inline-error">{error}</span> : result ? <><RunLabel status={result.status} />{result.replay && <span className="mini-tag">Precomputed</span>}</> : "Running…"}</td>
              <td>{result ? duration(result.elapsed_ms) : "—"}</td>
              <td>{result ? result.replay ? "0 live" : (result.metrics?.llm_requests ?? result.attempts.length) : "—"}</td>
              <td>{result ? (result.reported_usage.input_tokens + result.reported_usage.output_tokens).toLocaleString()
                + (result.replay ? " recorded" : "") : "—"}</td>
              <td>{result ? cost(result.estimated_cost_usd) : "—"}</td><td>{result?.counts_by_status.UNCERTAIN ?? "—"}</td></tr>;
          })}</tbody>
        </table></div>
        <div className="comparison-title"><h3>Finding classifications</h3>
          <label className="checkbox-label"><input type="checkbox" checked={differencesOnly} onChange={(event) => setDifferencesOnly(event.target.checked)} /> Differences only</label>
        </div>
        {resultRows.length ? <div className="table-wrap"><table className="data-table">
          <caption className="sr-only">Classification differences by field</caption>
          <thead><tr><th>Finding</th>{entries.map(({ mode }) => <th key={mode}>{modes[mode]}</th>)}</tr></thead>
          <tbody>{resultRows.map((row) => <tr key={row.field}><th scope="row">{fieldTitle(row.field)}</th>
            {row.statuses.map((list, index) => <td key={entries[index].mode}>{list.length ?
              list.map((status) => <StatusLabel status={status} key={status} />)
              : entries[index].record ? "No finding" : "—"}</td>)}</tr>)}</tbody>
        </table></div> : <p className="empty-message">No classifications match this view. Uncheck Differences only to see all findings.</p>}
      </> : <p className="empty-message">Select at least two modes to start a comparison.</p>}
      <section className="benchmark-note" aria-labelledby="heldout-title">
        <h3 id="heldout-title">Held-out synthetic benchmark</h3>
        <p>{benchmark.selected.patients} patients, {benchmark.selected.packets} packets, {benchmark.selected.claims.toLocaleString()} labeled claims.
          This is an archived offline benchmark.</p>
        <div className="table-wrap"><table className="data-table" aria-labelledby="heldout-title">
          <thead><tr><th>Mode</th><th>Discrepancy F1</th><th>Strict recall</th><th>Review-trigger recall</th><th>Median runtime</th></tr></thead>
          <tbody>{benchmark.modes.map(({ mode, metrics }) => <tr key={mode}>
            <th scope="row">{mode}</th>
            {metrics ? <>
              <td>{formatPercent(metrics.f1)}</td>
              <td>{formatPercent(metrics.strictRecall)}</td>
              <td>{formatPercent(metrics.reviewRecall)}</td>
              <td>{duration(metrics.medianMs)}</td>
            </> : <td colSpan={4}>Unavailable</td>}
          </tr>)}</tbody>
        </table></div>
      </section>
      <section className="benchmark-note" aria-labelledby="live-pilot-title">
        <h3 id="live-pilot-title">Live Gemini pilot</h3>
        <p>Archived pilot recorded with {pilot.model}. All four modes were evaluated on {pilot.selection.packets} of {pilot.plannedPackets} planned packets,
          covering {pilot.selection.claims} labeled claims and {pilot.goldDiscrepancies} discrepancies. Timings include quota pacing.</p>
        <div className="table-wrap"><table className="data-table" aria-labelledby="live-pilot-title">
          <thead><tr><th>Mode</th><th>Strict detections</th><th>Discrepancy F1</th><th>Review-trigger recall</th><th>Requests</th><th>Median runtime</th></tr></thead>
          <tbody>{pilot.modes.map((mode) => <tr key={mode.mode}>
            <th scope="row">{mode.mode}</th>
            <td>{mode.strictTruePositives}/{pilot.goldDiscrepancies}</td>
            <td>{formatPercent(mode.strictF1)}</td>
            <td>{formatPercent(mode.reviewRecall)}</td>
            <td>{mode.requests}</td>
            <td>{duration(mode.medianMs)}</td>
          </tr>)}</tbody>
        </table></div>
      </section>
    </div>
  </section>;
}
