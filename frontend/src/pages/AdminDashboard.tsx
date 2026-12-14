import { useCallback, useEffect, useState } from "react";
import { api, ApiError, money, type RefundRecord, type Stats } from "../api";
import DecisionBadge from "../components/DecisionBadge";

const TOKEN_KEY = "refund-desk-admin-token";
const FILTERS = ["ALL", "PENDING", "APPROVED", "DENIED", "ESCALATED", "NEEDS_INFO"] as const;
type Filter = (typeof FILTERS)[number];

const fmtTime = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

function Login({ onLogin }: { onLogin: (t: string) => void }) {
  const [token, setToken] = useState("");
  return (
    <div className="panel login">
      <h2>Support dashboard</h2>
      <p className="muted">
        Enter the admin token (<code>ADMIN_TOKEN</code> in <code>.env</code>; the demo default is{" "}
        <code>admin-demo-token</code>).
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onLogin(token.trim());
        }}
      >
        <input type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="Admin token" autoFocus />
        <button className="primary" disabled={!token.trim()}>
          Open dashboard
        </button>
      </form>
    </div>
  );
}

function StatCards({ stats }: { stats: Stats }) {
  const cards = [
    { label: "Requests", value: stats.total },
    { label: "Approved", value: stats.by_decision.APPROVED, cls: "approved" },
    { label: "Denied", value: stats.by_decision.DENIED, cls: "denied" },
    { label: "Escalated", value: stats.by_decision.ESCALATED, cls: "escalated" },
    { label: "Awaiting review", value: stats.pending_review, cls: stats.pending_review ? "escalated" : "" },
    { label: "Flagged by safeguards", value: stats.flagged, cls: stats.flagged ? "denied" : "" },
    { label: "Refunded", value: money(stats.approved_amount) },
    { label: "Avg. processing", value: `${(stats.avg_latency_ms / 1000).toFixed(1)}s` },
  ];
  return (
    <div className="stats">
      {cards.map((c) => (
        <div key={c.label} className={`stat ${c.cls ?? ""}`}>
          <div className="stat-value">{c.value}</div>
          <div className="stat-label">{c.label}</div>
        </div>
      ))}
    </div>
  );
}

function Detail({ record, token, onChanged }: { record: RefundRecord; token: string; onChanged: () => void }) {
  const [reviewer, setReviewer] = useState("Support agent");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const submit = async (decision: "APPROVED" | "DENIED") => {
    setBusy(true);
    setErr(null);
    try {
      await api.review(token, record.id, { decision, reviewer, note });
      setNote("");
      onChanged();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const ex = record.ai_extraction as Record<string, unknown>;
  return (
    <div className="detail">
      <div className="detail-head">
        <div>
          <h3>
            Request #{record.id} <DecisionBadge decision={record.decision} />
            {record.final_decision && (
              <>
                {" → "}
                <DecisionBadge decision={record.final_decision} />
              </>
            )}
          </h3>
          <p className="muted">
            {record.customer_name} ({record.customer_id}) · {record.order_id} · {fmtTime(record.created_at)} ·{" "}
            {record.latency_ms} ms · {record.llm_provider}
          </p>
        </div>
      </div>

      <h4>Customer message</h4>
      <blockquote>{record.customer_message}</blockquote>

      {record.risk_flags.length > 0 && (
        <>
          <h4>⚠ Safeguard flags</h4>
          <ul className="flags">
            {record.risk_flags.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        </>
      )}

      <h4>AI analysis</h4>
      <p>{record.ai_summary}</p>
      {ex && Object.keys(ex).length > 0 && (
        <dl className="kv">
          <dt>Reason</dt>
          <dd>{String(ex.reason)}</dd>
          <dt>Confidence</dt>
          <dd>{Number(ex.confidence).toFixed(2)}</dd>
          <dt>Items</dt>
          <dd>{(ex.item_skus as string[])?.length ? (ex.item_skus as string[]).join(", ") : "whole order"}</dd>
          <dt>Amount asked</dt>
          <dd>{ex.requested_amount != null ? money(Number(ex.requested_amount)) : "—"}</dd>
          <dt>Sentiment</dt>
          <dd>{String(ex.sentiment)}</dd>
          <dt>Manipulation</dt>
          <dd>{ex.manipulation_detected ? `yes — ${String(ex.manipulation_notes)}` : "no"}</dd>
        </dl>
      )}

      <h4>Policy rules applied</h4>
      <ol className="rules">
        {record.rules_triggered.map((r, i) => (
          <li key={i} className={`rule rule-${r.outcome}`}>
            <span className="rule-code">{r.code}</span>
            <span>
              <strong>{r.title}</strong> — {r.detail}
            </span>
          </li>
        ))}
      </ol>

      <h4>Reply sent to customer</h4>
      <blockquote className="reply">{record.customer_reply}</blockquote>

      <h4>Audit trail</h4>
      <ol className="timeline">
        {record.audit_log.map((s, i) => (
          <li key={i}>
            <span className="step">{s.step}</span>
            <span className="muted">{s.ms != null ? `+${s.ms} ms` : ""}</span>
            <div>{s.detail}</div>
          </li>
        ))}
      </ol>

      {record.review_status === "pending" && (
        <div className="review-box">
          <h4>Human review</h4>
          <p className="muted">
            Proposed refund: <strong>{money(record.refund_amount)}</strong>. Your decision is final and is shown to the customer.
          </p>
          <div className="row">
            <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="Your name" />
          </div>
          <textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="Internal note (e.g. photo of damage verified)" />
          {err && <p className="error-text">{err}</p>}
          <div className="row">
            <button className="approve" disabled={busy || !reviewer.trim()} onClick={() => submit("APPROVED")}>
              Approve refund
            </button>
            <button className="deny" disabled={busy || !reviewer.trim()} onClick={() => submit("DENIED")}>
              Deny
            </button>
          </div>
        </div>
      )}
      {record.review_status === "resolved" && (
        <div className="review-box resolved">
          Reviewed by <strong>{record.reviewed_by}</strong> {record.reviewed_at && `on ${fmtTime(record.reviewed_at)}`}
          {record.reviewer_note && <> — “{record.reviewer_note}”</>}
        </div>
      )}
    </div>
  );
}

export default function AdminDashboard() {
  const [token, setToken] = useState<string>(() => sessionStorage.getItem(TOKEN_KEY) ?? "");
  const [records, setRecords] = useState<RefundRecord[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [filter, setFilter] = useState<Filter>("ALL");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!token) return;
    try {
      const params =
        filter === "ALL" ? {} : filter === "PENDING" ? { pending_only: true } : { decision: filter };
      const [rs, st] = await Promise.all([api.listRequests(token, params), api.stats(token)]);
      setRecords(rs);
      setStats(st);
      setError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        sessionStorage.removeItem(TOKEN_KEY);
        setToken("");
        setError("Invalid admin token.");
      } else setError(String((e as Error).message ?? e));
    }
  }, [token, filter]);

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);

  if (!token)
    return (
      <>
        {error && <div className="panel error-box">{error}</div>}
        <Login
          onLogin={(t) => {
            sessionStorage.setItem(TOKEN_KEY, t);
            setToken(t);
          }}
        />
      </>
    );

  const selected = records.find((r) => r.id === selectedId) ?? null;

  return (
    <div className="admin">
      <div className="admin-toolbar">
        <h2>Refund requests</h2>
        <div className="row">
          <button onClick={load}>Refresh</button>
          <button
            onClick={async () => {
              if (!confirm("Delete all refund requests and restore the demo order data?")) return;
              await api.resetDemo(token);
              setSelectedId(null);
              load();
            }}
          >
            Reset demo data
          </button>
          <button
            onClick={() => {
              sessionStorage.removeItem(TOKEN_KEY);
              setToken("");
            }}
          >
            Sign out
          </button>
        </div>
      </div>
      {error && <div className="error-box">{error}</div>}
      {stats && <StatCards stats={stats} />}

      <div className="filters">
        {FILTERS.map((f) => (
          <button key={f} className={`chip ${filter === f ? "active" : ""}`} onClick={() => setFilter(f)}>
            {f === "ALL" ? "All" : f === "PENDING" ? "Awaiting review" : f.replace("_", " ").toLowerCase()}
          </button>
        ))}
      </div>

      <div className="admin-body">
        <div className="panel table-wrap">
          {records.length === 0 ? (
            <p className="muted empty">No requests yet. Submit one from the Customer support tab.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>Time</th>
                  <th>Customer</th>
                  <th>Order</th>
                  <th>Reason</th>
                  <th>Decision</th>
                  <th className="num">Amount</th>
                  <th>Rule</th>
                </tr>
              </thead>
              <tbody>
                {records.map((r) => {
                  const last = r.rules_triggered[r.rules_triggered.length - 1];
                  return (
                    <tr key={r.id} className={r.id === selectedId ? "selected" : ""} onClick={() => setSelectedId(r.id)}>
                      <td>{r.id}</td>
                      <td>{fmtTime(r.created_at)}</td>
                      <td>{r.customer_name}</td>
                      <td>{r.order_id}</td>
                      <td>{r.reason_category.replace(/_/g, " ")}</td>
                      <td>
                        <DecisionBadge decision={r.final_decision ?? r.decision} small />
                        {r.review_status === "pending" && <span className="tag pending">review</span>}
                        {r.risk_flags.length > 0 && <span className="tag flag" title={r.risk_flags.join("\n")}>⚠</span>}
                      </td>
                      <td className="num">{r.refund_amount ? money(r.refund_amount) : "—"}</td>
                      <td title={last?.detail}>{last ? `${last.code} ${last.title}` : ""}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
        <div className="panel detail-wrap">
          {selected ? (
            <Detail record={selected} token={token} onChanged={load} />
          ) : (
            <p className="muted empty">Select a request to see the AI analysis, policy rules and audit trail.</p>
          )}
        </div>
      </div>
    </div>
  );
}
