import { useEffect, useState } from "react";
import { api } from "./api";
import CustomerChat from "./pages/CustomerChat";
import AdminDashboard from "./pages/AdminDashboard";
import PolicyPage from "./pages/PolicyPage";

type Tab = "customer" | "admin" | "policy";
const TABS: { id: Tab; label: string }[] = [
  { id: "customer", label: "Customer support" },
  { id: "admin", label: "Support dashboard" },
  { id: "policy", label: "Refund policy" },
];

function currentTab(): Tab {
  const h = window.location.hash.replace("#/", "") as Tab;
  return TABS.some((t) => t.id === h) ? h : "customer";
}

export default function App() {
  const [tab, setTab] = useState<Tab>(currentTab);
  const [provider, setProvider] = useState<string | null>(null);
  const [apiDown, setApiDown] = useState(false);

  useEffect(() => {
    const onHash = () => setTab(currentTab());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    api
      .health()
      .then((h) => setProvider(h.llm_provider))
      .catch(() => setApiDown(true));
  }, []);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">↺</span> AI Refund Desk
        </div>
        <nav>
          {TABS.map((t) => (
            <a key={t.id} href={`#/${t.id}`} className={tab === t.id ? "active" : ""}>
              {t.label}
            </a>
          ))}
        </nav>
        <div className="provider" title="Which model classifies messages and writes replies">
          {apiDown ? (
            <span className="pill bad">API unreachable</span>
          ) : provider ? (
            <span className={`pill ${provider === "mock" ? "warn" : "ok"}`}>
              AI: {provider === "mock" ? "offline mock (no API key)" : provider.replace("anthropic:", "Claude · ")}
            </span>
          ) : null}
        </div>
      </header>
      <main>
        {tab === "customer" && <CustomerChat />}
        {tab === "admin" && <AdminDashboard />}
        {tab === "policy" && <PolicyPage />}
      </main>
    </div>
  );
}
