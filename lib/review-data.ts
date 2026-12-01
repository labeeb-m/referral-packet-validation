export type Mode = "v1" | "v2" | "v3" | "v4" | "rules";
export type Status = "MATCHED" | "CONTRADICTED" | "MISSING" | "UNSUPPORTED" | "UNCERTAIN" | "NOT_APPLICABLE";
export type ReviewStatus = "PENDING" | "ACCEPTED" | "REJECTED" | "EDITED";
export type RunStatus = "COMPLETE" | "PARTIAL" | "FAILED";
export type Role = "source_record" | "referral_packet";
export type Value = string | number | boolean | null | Value[] | { [key: string]: Value };

export type PageLocation = { page_number: number; start: number; end: number };
export type Evidence = {
  document_id: string; document_role: Role; document_type: string; field_path: string;
  effective_at: string | null; location: PageLocation | { pointer: string; span: PageLocation | null };
  quote: string; raw_value: Value; normalized_value: Value;
  method: string; context: string | null; qualifiers: string[];
};

export type Finding = {
  finding_id: string; field_path: string | null; claim_id: string | null;
  status: Status; explanation: string; reason_code: string; method: string;
  source_evidence: Evidence[]; packet_evidence: Evidence[]; superseded_source_evidence: Evidence[];
  review_status: ReviewStatus; suggested_correction: string | null;
  correction: { suggested_replacement: string; original_packet_value: Value } | null;
};

export type DocumentSnapshot = {
  document_id: string; original_filename: string; role: Role; format: string;
  review_draft: boolean;
  metadata: { document_type: string; effective_at: string | null; created_at: string | null; patient_id: string | null };
  pages: { number: number; text: string }[];
};

export type CaseOption = {
  case_id: string; title: string; source_filenames: string[];
  packets: { packet_id: string; filename: string }[];
};

export type Version = {
  version_id: string; version_number: number; parent_version_id: string | null;
  document_id: string; created_at: string;
  patch: { field_path: string; old_text: string; new_text: string } | null;
};

export type RunSummary = {
  run_id: string; version_id: string; mode: Mode; status: RunStatus; created_at: string;
};

export type Workspace = {
  workspace_id: string; case_id: string; packet_id: string; title: string;
  latest_version_id: string; version: Version; versions: Version[];
  runs: RunSummary[]; sources: DocumentSnapshot[]; packet: DocumentSnapshot;
};

export type ReviewEvent = {
  event_id: string; run_id: string; finding_id: string; field_path: string;
  decision: ReviewStatus; reviewer: string; note: string;
  previous_value: Value; proposed_value: string | null; applied_value: string | null;
  run_version_id: string; version_id: string; created_at: string;
};

type Coverage = { document_id: string; extracted_pages: number[]; unavailable_pages: number[]; unassessed_categories: string[] };

type ProviderAttempt = {
  http_status?: number | null;
  provider_error_code?: string | null;
  action?: string | null;
};

export type Result = {
  run_id: string; status: RunStatus; provider: string; mocked: boolean;
  findings: Finding[]; coverage: Coverage[]; counts_by_status: Record<Status, number>;
  warnings: string[]; elapsed_ms: number; estimated_cost_usd: string | null;
  reported_usage: { input_tokens: number; output_tokens: number }; token_usage_complete: boolean;
  attempts: ProviderAttempt[]; metrics: { llm_requests: number } | null;
  replay?: { original_run_id: string; recorded_at: string; input_sha256: string } | null;
};

export type RunRecord = {
  workspace_id: string; version_id: string; mode: Mode; created_at: string; result: Result;
};

export async function reviewRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch("/api/review" + path, { cache: "no-store", ...options });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message = typeof detail === "string" ? detail : detail?.message;
    throw new Error(message ?? "The request could not be completed. Check the selection and retry.");
  }
  if (data === null) throw new Error("The verification API returned an unreadable response.");
  return data as T;
}

export function post(body: object): RequestInit {
  return { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) };
}

export function recordsPath(id: string) {
  return "/workspaces/" + encodeURIComponent(id);
}
