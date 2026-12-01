import { CircleAlert, CircleCheck, CircleHelp, CircleMinus, FileWarning, ShieldQuestion } from "lucide-react";
import type { RunStatus, Status } from "@/lib/review-data";
import { statuses } from "@/lib/review-view";

const icons = {
  MATCHED: CircleCheck, CONTRADICTED: CircleAlert, MISSING: FileWarning,
  UNSUPPORTED: ShieldQuestion, UNCERTAIN: CircleHelp, NOT_APPLICABLE: CircleMinus,
};

export function StatusLabel({ status }: { status: Status }) {
  const Icon = icons[status];
  return <span className={"status-pill tone-" + status.toLowerCase()}><Icon size={14} aria-hidden="true" />{statuses[status]}</span>;
}

export function RunLabel({ status }: { status: RunStatus }) {
  const Icon = status === "COMPLETE" ? CircleCheck : status === "PARTIAL" ? CircleAlert : FileWarning;
  const label = status === "COMPLETE" ? "Complete" : status === "PARTIAL" ? "Partial result" : "Failed";
  const shade = status === "COMPLETE" ? "matched" : status === "PARTIAL" ? "uncertain" : "contradicted";
  return <span className={"status-pill tone-" + shade}><Icon size={14} aria-hidden="true" />{label}</span>;
}
