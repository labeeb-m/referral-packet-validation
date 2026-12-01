import { describe, expect, it } from "vitest";
import type { Evidence, Finding, ReviewEvent } from "../lib/review-data";
import { defaultFilters, filterFindings, highlightSegments, latestDecisions } from "../lib/review-view";

const evidence: Evidence = {
  document_id: "synthetic-doc", document_role: "source_record", document_type: "medication_orders",
  field_path: "medications[demo].frequency", effective_at: null, method: "rule",
  quote: "5 mg", location: { page_number: 1, start: 2, end: 6 },
  raw_value: "5 mg", normalized_value: "5 mg", context: null, qualifiers: [],
};

it("highlights a validated Unicode span and leaves an invalid quote unhighlighted", () => {
  const text = "🧪 5 mg daily";
  const bad = { ...evidence, quote: "6 mg" };
  const pieces = highlightSegments(text, [{ evidence: bad, shade: "missing" }, { evidence, shade: "matched", active: true }]);
  expect(pieces.filter((part) => part.shade)).toEqual([{ text: "5 mg", start: 2, shade: "matched", active: true }]);
  expect(pieces.map((part) => part.text).join("")).toBe(text);
});

it("uses a JSON pointer's original token span and gives selected marks precedence", () => {
  const text = '{"x":"5 mg"}';
  const token = { ...evidence, quote: '"5 mg"', location: { pointer: "/x", span: { page_number: 1, start: 5, end: 11 } } };
  const parts = highlightSegments(text, [
    { evidence: token, shade: "matched" }, { evidence: token, shade: "contradicted", active: true },
  ]);
  expect(parts.find((part) => part.shade)).toMatchObject({ text: '"5 mg"', shade: "contradicted" });
});

describe("finding filters", () => {
  const finding: Finding = {
    finding_id: "f1", field_path: "medications[demo].frequency", claim_id: null,
    status: "CONTRADICTED", explanation: "The values differ.", reason_code: "difference",
    method: "deterministic", source_evidence: [evidence], packet_evidence: [],
    superseded_source_evidence: [], review_status: "PENDING", correction: null, suggested_correction: null,
  };

  it("defaults to unresolved issues and retains matched and reviewed findings for explicit filters", () => {
    const matched: Finding = { ...finding, finding_id: "f2", status: "MATCHED" };
    const event = { run_id: "run", finding_id: "f1", decision: "ACCEPTED" } as ReviewEvent;
    expect(filterFindings([finding, matched], defaultFilters, new Map())).toEqual([finding]);
    const decisions = latestDecisions([event], "run");
    expect(filterFindings([finding, matched], defaultFilters, decisions)).toEqual([]);
    expect(filterFindings([finding, matched], { ...defaultFilters, status: "MATCHED" }, decisions)).toEqual([matched]);
    expect(filterFindings([finding], { status: "", category: "medications", method: "rule", review: "ACCEPTED" }, decisions)).toEqual([finding]);
  });
});
