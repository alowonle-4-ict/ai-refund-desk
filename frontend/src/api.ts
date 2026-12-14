// Typed client for the FastAPI backend.

export type Decision = "APPROVED" | "DENIED" | "ESCALATED" | "NEEDS_INFO";

export interface Item {
  sku: string;
  name: string;
  category: string;
  quantity: number;
  unit_price: number;
  final_sale: boolean;
}

export interface Order {
  id: string;
  status: string;
  placed_at: string;
  delivered_at: string | null;
  total: number;
  refund_status: string;
  refunded_amount: number;
  items: Item[];
}

export interface DemoCustomer {
  id: string;
  name: string;
  email: string;
  scenario: string;
  orders: Order[];
}

export interface RefundResponse {
  request_id: number;
  decision: Decision;
  refund_amount: number;
  reply: string;
  created_at: string;
}

export interface RuleHit {
  code: string;
  title: string;
  outcome: string;
  detail: string;
}

export interface AuditStep {
  step: string;
  detail: string;
  ms?: number;
  data?: Record<string, unknown>;
}

export interface RefundRecord {
  id: number;
  created_at: string;
  customer_id: string | null;
  customer_name: string | null;
  order_id: string | null;
  customer_message: string;
  decision: Decision;
  refund_amount: number;
  reason_category: string;
  rules_triggered: RuleHit[];
  risk_flags: string[];
  ai_summary: string;
  ai_extraction: Record<string, unknown>;
  customer_reply: string;
  audit_log: AuditStep[];
  llm_provider: string;
  latency_ms: number;
  review_status: "none" | "pending" | "resolved";
  reviewed_by: string | null;
  reviewer_note: string | null;
  final_decision: "APPROVED" | "DENIED" | null;
  reviewed_at: string | null;
}

export interface Stats {
  total: number;
  by_decision: Record<Decision, number>;
  pending_review: number;
  approved_amount: number;
  flagged: number;
  avg_latency_ms: number;
  llm_provider: string;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}, adminToken?: string): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (adminToken) headers["X-Admin-Token"] = adminToken;
  const res = await fetch(`/api${path}`, { ...init, headers: { ...headers, ...(init.headers as object) } });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* keep statusText */
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string; llm_provider: string }>("/health"),
  policy: () => request<{ markdown: string }>("/policy"),
  demoCustomers: () => request<DemoCustomer[]>("/demo/customers"),
  submitRefund: (email: string, order_id: string, message: string) =>
    request<RefundResponse>("/refunds", { method: "POST", body: JSON.stringify({ email, order_id, message }) }),

  listRequests: (token: string, params: { decision?: string; pending_only?: boolean } = {}) => {
    const q = new URLSearchParams();
    if (params.decision) q.set("decision", params.decision);
    if (params.pending_only) q.set("pending_only", "true");
    return request<RefundRecord[]>(`/admin/requests?${q}`, {}, token);
  },
  stats: (token: string) => request<Stats>("/admin/stats", {}, token),
  review: (token: string, id: number, body: { decision: "APPROVED" | "DENIED"; reviewer: string; note: string }) =>
    request<RefundRecord>(`/admin/requests/${id}/review`, { method: "POST", body: JSON.stringify(body) }, token),
  resetDemo: (token: string) => request<{ status: string }>("/admin/reset-demo", { method: "POST" }, token),
};

export const money = (n: number) =>
  n.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2 });

export const daysAgo = (iso: string | null) => {
  if (!iso) return null;
  return Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
};
