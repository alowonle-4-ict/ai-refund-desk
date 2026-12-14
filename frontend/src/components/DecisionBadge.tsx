import type { Decision } from "../api";

const LABELS: Record<Decision, string> = {
  APPROVED: "Approved",
  DENIED: "Denied",
  ESCALATED: "Escalated",
  NEEDS_INFO: "Needs info",
};

export default function DecisionBadge({ decision, small }: { decision: Decision | string; small?: boolean }) {
  const d = decision as Decision;
  return <span className={`badge badge-${d.toLowerCase()} ${small ? "small" : ""}`}>{LABELS[d] ?? decision}</span>;
}
