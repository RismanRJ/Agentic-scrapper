import { useCallback, useEffect, useState } from "react";
import { api, ApiError, getToken, setToken, type Connector } from "./api";
import { Builder } from "./Builder";
import { Library, RiskPill } from "./Library";
import { Boards } from "./Boards";

type Tab = "build" | "library" | "mine" | "boards";

export default function App() {
  const [authed, setAuthed] = useState(Boolean(getToken()));
  const [tab, setTab] = useState<Tab>("build");
  const [connectors, setConnectors] = useState<Connector[]>([]);

  const refresh = useCallback(() => {
    if (!authed) return;
    api.listConnectors().then(setConnectors).catch(() => undefined);
  }, [authed]);

  useEffect(refresh, [refresh]);

  if (!authed) return <Auth onAuthed={() => setAuthed(true)} />;

  return (
    <div className="shell">
      <header className="top">
        <div className="brand">
          <span className="dot" />
          <span>Scrapyard</span>
          <small>connector builder</small>
        </div>
        <div className="row">
          <nav className="tabs">
            <button aria-selected={tab === "build"} onClick={() => setTab("build")}>Build</button>
            <button aria-selected={tab === "library"} onClick={() => setTab("library")}>Library</button>
            <button aria-selected={tab === "mine"} onClick={() => { setTab("mine"); refresh(); }}>
              Mine{connectors.length ? ` (${connectors.length})` : ""}
            </button>
            <button aria-selected={tab === "boards"} onClick={() => setTab("boards")}>Boards</button>
          </nav>
          <button className="ghost" onClick={() => { setToken(null); setAuthed(false); }}>
            Sign out
          </button>
        </div>
      </header>

      {tab === "build" && <Builder onSaved={refresh} />}
      {tab === "library" && <Library onCloned={refresh} />}
      {tab === "mine" && <MyConnectors rows={connectors} onChange={refresh} />}
      {tab === "boards" && <Boards />}
    </div>
  );
}

function MyConnectors({ rows, onChange }: { rows: Connector[]; onChange: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);

  async function submit(id: string) {
    setBusy(id);
    try {
      await api.submitConnector(id);
      onChange();
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="card">
      <h1>Your connectors</h1>
      <p className="sub">Everything you've built or copied, and where it is in review.</p>

      {rows.length === 0 ? (
        <div className="empty">Nothing yet — build one, or copy from the library.</div>
      ) : (
        <table className="list">
          <thead>
            <tr><th>Name</th><th>Source</th><th>Status</th><th>Risk</th><th /></tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id}>
                <td>{c.name}</td>
                <td className="mono">{c.domain}</td>
                <td><StatusPill status={c.status} /></td>
                <td><RiskPill tier={c.risk_tier} /></td>
                <td style={{ textAlign: "right" }}>
                  {(c.status === "draft" || c.status === "rejected") && (
                    <button className="ghost" onClick={() => submit(c.id)} disabled={busy === c.id}>
                      {busy === c.id ? "Sending…" : "Send for review"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function StatusPill({ status }: { status: string }) {
  const cls = status === "approved" ? "green" : status === "rejected" ? "red" : status === "pending" ? "amber" : "";
  return <span className={`pill ${cls}`}>{status}</span>;
}

function Auth({ onAuthed }: { onAuthed: () => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "register") await api.register(email, password);
      const { token } = await api.login(email, password);
      setToken(token);
      onAuthed();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="shell" style={{ maxWidth: 400, paddingTop: 96 }}>
      <div className="brand" style={{ marginBottom: 22 }}>
        <span className="dot" />
        <span>Scrapyard</span>
      </div>
      <div className="card">
        <h1>{mode === "login" ? "Sign in" : "Create an account"}</h1>
        <p className="sub">Build a connector for any page, in plain English.</p>

        {error && <div className="banner error" style={{ marginBottom: 15 }}>{error}</div>}

        <form onSubmit={submit}>
          <div className="field">
            <label htmlFor="email">Email</label>
            <input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              id="password" type="password" value={password} minLength={8}
              onChange={(e) => setPassword(e.target.value)} required
            />
          </div>
          <button className="primary" type="submit" disabled={busy} style={{ width: "100%" }}>
            {busy ? "…" : mode === "login" ? "Sign in" : "Create account"}
          </button>
        </form>

        <div style={{ marginTop: 15, textAlign: "center" }}>
          <button
            className="ghost"
            style={{ border: 0, color: "var(--muted)" }}
            onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(null); }}
          >
            {mode === "login" ? "Need an account?" : "Already have one?"}
          </button>
        </div>
      </div>
    </div>
  );
}
