import type { Evidence, Finding, Mode, ReviewEvent, ReviewStatus, Status, Value } from "./review-data";

export const statuses: Record<Status, string> = {
  MATCHED: "Matched", CONTRADICTED: "Contradicted", MISSING: "Missing",
  UNSUPPORTED: "Unsupported", UNCERTAIN: "Uncertain", NOT_APPLICABLE: "Not applicable",
};

export const reviews: Record<ReviewStatus, string> = {
  PENDING: "Unreviewed", ACCEPTED: "Accepted", REJECTED: "Rejected", EDITED: "Edited",
};

export const modes: Record<Mode, string> = {
  v1: "V1 · Model only", v2: "V2 · Model extraction", v3: "V3 · Hybrid extraction",
  v4: "V4 · Full hybrid", rules: "Rules only",
};

export const categories: Record<string, string> = {
  patient_identity: "Patient identity", hospitalization: "Hospitalization", diagnoses: "Diagnoses",
  medications: "Medications", allergies: "Allergies", functional_status: "Functional status",
  care_requirements: "Care requirements", clinical_summary: "Clinical summary",
};

export const warningLabels: Record<string, string> = {
  incomplete_category_coverage: "Some document categories could not be assessed.",
  document_pages_without_extractable_text: "Some pages do not have readable extracted text.",
  llm_extraction_unavailable: "The model provider was unavailable for additional extraction.",
  "semantic:model_unavailable": "The model provider was unavailable for contextual checks.",
  provider_usage_incomplete: "The provider reported incomplete token usage.",
  pricing_model_mismatch: "Estimated cost is unavailable for the reported model.",
};

export type Filters = { status: string; category: string; review: string; method: string };
export const defaultFilters: Filters = { status: "issues", category: "", review: "PENDING", method: "" };
export const isIssue = (status: Status) => status !== "MATCHED" && status !== "NOT_APPLICABLE";
export const fieldPath = (finding: Finding) => finding.field_path ?? finding.claim_id ?? "unidentified_claim";
export const categoryKey = (finding: Finding) => fieldPath(finding).split(/[.[]/)[0];
export const evidenceSpan = (evidence: Evidence) =>
  "span" in evidence.location ? evidence.location.span : evidence.location;

export function humanize(value: string) {
  return value.replace(/[_-]/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function fieldTitle(path: string) {
  const entity = path.match(/\[([^\]]+)\](?:\.(.+))?$/);
  if (entity) return humanize(entity[1]) + (entity[2] ? " · " + humanize(entity[2]) : "");
  return humanize(path.split(".").at(-1) ?? path);
}

export function latestDecisions(events: ReviewEvent[], runId: string) {
  const result = new Map<string, ReviewEvent>();
  for (const event of events) {
    if (event.run_id === runId && !result.has(event.finding_id)) result.set(event.finding_id, event);
  }
  return result;
}

export function filterFindings(findings: Finding[], filters: Filters, decisions: Map<string, ReviewEvent>) {
  const priority: Record<Status, number> = {
    CONTRADICTED: 0, MISSING: 1, UNSUPPORTED: 2, UNCERTAIN: 3, MATCHED: 4, NOT_APPLICABLE: 5,
  };
  return findings.filter((finding) => {
    if (filters.status === "issues" ? !isIssue(finding.status) : filters.status && finding.status !== filters.status) return false;
    if (filters.category && filters.category !== categoryKey(finding)) return false;
    if (filters.review && filters.review !== (decisions.get(finding.finding_id)?.decision ?? finding.review_status)) return false;
    const methods = [finding.method, ...[...finding.source_evidence, ...finding.packet_evidence].map((entry) => entry.method)];
    return !filters.method || methods.includes(filters.method);
  }).sort((left, right) => priority[left.status] - priority[right.status]);
}

export function valueText(value: Value | undefined) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function dateText(value: string | null) {
  if (!value) return "Date unavailable";
  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" })
    .format(new Date(value));
}

export function duration(ms: number) {
  return ms >= 1000 ? (ms / 1000).toFixed(2) + " s" : Math.round(ms) + " ms";
}

export function cost(value: string | null) {
  return value === null ? "—" : "$" + Number(value).toFixed(5);
}

type Highlight = { evidence: Evidence; shade: string; active?: boolean };
export type Segment = { start: number; text: string; shade?: string; active?: boolean };

export function highlightSegments(text: string, highlights: Highlight[]): Segment[] {
  // Python counts Unicode code points. JavaScript string offsets count UTF-16 code units.
  const characters = Array.from(text);
  const spans = highlights.flatMap((item) => {
    const span = evidenceSpan(item.evidence);
    if (!span || span.start < 0 || span.end > characters.length || span.start >= span.end) return [];
    if (characters.slice(span.start, span.end).join("") !== item.evidence.quote) return [];
    return [{ ...item, start: span.start, end: span.end }];
  });
  const points = Array.from(new Set([0, characters.length, ...spans.flatMap(({ start, end }) => [start, end])])).sort((a, b) => a - b);
  return points.slice(0, -1).map((start, index) => {
    const end = points[index + 1];
    const matches = spans.filter((span) => span.start <= start && span.end >= end);
    const selected = matches.find((span) => span.active) ?? matches[0];
    return { start, text: characters.slice(start, end).join(""), shade: selected?.shade, active: selected?.active };
  });
}
