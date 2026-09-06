import { useCallback, useEffect, useState } from "react";
import { api, ApiError, getToken, setToken, type Connector } from "./api";
import { Builder } from "./Builder";
import { Library } from "./Library";
import { Boards } from "./Boards";
import { ConnectorEditor } from "./ConnectorEditor";
import { ConnectorSettings } from "./ConnectorSettings";
import { Notifications } from "./Notifications";
import { Plans, humanInterval } from "./Plans";
import { Changes } from "./Changes";
import { Activity } from "./Activity";

type Tab = "changes" | "activity" | "build" | "library" | "mine" | "boards" | "plans";

export default function App() {
  const [authed, setAuthed] = useState(Boolean(getToken()));
  // What changed is the reason to open this at all, so it opens there.
  const [tab, setTab] = useState<Tab>("changes");
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const [editing, setEditing] = useState<string | null>(null);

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
            <button aria-selected={tab === "changes"} onClick={() => { setTab("changes"); refresh(); }}>
              What changed
            </button>
            <button aria-selected={tab === "activity"} onClick={() => { setTab("activity"); refresh(); }}>
              Activity
            </button>
            <button aria-selected={tab === "build"} onClick={() => setTab("build")}>Add source</button>
            <button aria-selected={tab === "library"} onClick={() => setTab("library")}>Library</button>
            <button aria-selected={tab === "mine"} onClick={() => { setTab("mine"); refresh(); }}>
              Mine{connectors.length ? ` (${connectors.length})` : ""}
            </button>
            <button aria-selected={tab === "boards"} onClick={() => setTab("boards")}>Boards</button>
            <button aria-selected={tab === "plans"} onClick={() => setTab("plans")}>Plans</button>
          </nav>
          <Notifications />
          <button className="ghost" onClick={() => { setToken(null); setAuthed(false); }}>
            Sign out
          </button>
        </div>
      </header>

      {editing ? (
        <ConnectorEditor
          connectorId={editing}
          onBack={() => { setEditing(null); refresh(); }}
          onSubmitted={() => { setEditing(null); refresh(); setTab("mine"); }}
        />
      ) : (
        <>
          {tab === "changes" && <Changes connectors={connectors} />}
          {tab === "activity" && (
            <Activity connectors={connectors} onOpenPlans={() => setTab("plans")} />
          )}
          {tab === "build" && <Builder onSaved={refresh} />}
          {tab === "library" && <Library onCloned={refresh} />}
          {tab === "mine" && (
            <MyConnectors rows={connectors} onChange={refresh} onEdit={setEditing} />
          )}
          {tab === "boards" && <Boards />}
          {tab === "plans" && <Plans onChanged={refresh} />}
        </>
      )}
    </div>
  );
}

function MyConnectors({
  rows,
  onChange,
  onEdit,
}: {
  rows: Connector[];
  onChange: () => void;
  onEdit: (id: string) => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [settingsFor, setSettingsFor] = useState<Connector | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<Connector | null>(null);
  const [impact, setImpact] = useState<{ jobs: number; items: number; items_on_boards: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(id: string) {
    setBusy(id);
    try {
      await api.submitConnector(id);
      onChange();
    } finally {
      setBusy(null);
    }
  }

  // Deleting cascades to every job and item scraped through this connector,
  // so the confirmation states the real numbers rather than warning vaguely.
  async function askDelete(c: Connector) {
    setError(null);
    setConfirmDelete(c);
    setImpact(null);
    try {
      setImpact(await api.connectorImpact(c.id));
    } catch {
      setImpact(null);
    }
  }

  async function doDelete() {
    if (!confirmDelete) return;
    setBusy(confirmDelete.id);
    try {
      await api.deleteConnector(confirmDelete.id);
      setConfirmDelete(null);
      onChange();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  async function fork(c: Connector) {
    setBusy(c.id);
    try {
      const forked = await api.forkConnector(c.id);
      onChange();
      onEdit(forked.id);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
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
            <tr>
              <th>Name</th><th>Source</th><th>Status</th><th>Health</th>
              <th>Schedule</th><th>Keeps</th><th />
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id}>
                <td>{c.name}</td>
                <td className="mono">{c.domain}</td>
                <td><StatusPill status={c.status} /></td>
                <td><HealthPill connector={c} /></td>
                <td className="sub">{humanInterval(c.run_every_minutes)}</td>
                <td className="sub">{c.retention_days}d</td>
                <td style={{ textAlign: "right" }}>
                  <div className="row" style={{ justifyContent: "flex-end" }}>
                    {(c.status === "draft" || c.status === "rejected") && (
                      <>
                        <button className="ghost" onClick={() => onEdit(c.id)}>Edit</button>
                        <button className="ghost" onClick={() => submit(c.id)} disabled={busy === c.id}>
                          {busy === c.id ? "Sending…" : "Send for review"}
                        </button>
                      </>
                    )}
                    {c.status === "approved" && (
                      <button className="ghost" onClick={() => fork(c)} disabled={busy === c.id}>
                        Fork &amp; edit
                      </button>
                    )}
                    <button className="ghost" onClick={() => setSettingsFor(c)}>Settings</button>
                    <button className="ghost danger" onClick={() => askDelete(c)}>Delete</button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {settingsFor && (
        <ConnectorSettings
          connector={settingsFor}
          onClose={() => setSettingsFor(null)}
          onSaved={() => { setSettingsFor(null); onChange(); }}
        />
      )}

      {confirmDelete && (
        <div className="modal-backdrop" onClick={() => setConfirmDelete(null)}>
          <div className="card modal" onClick={(e) => e.stopPropagation()}>
            <h2>Delete “{confirmDelete.name}”?</h2>
            {impact ? (
              <p className="sub">
                This also deletes <strong>{impact.items}</strong> scraped item
                {impact.items === 1 ? "" : "s"} from <strong>{impact.jobs}</strong> run
                {impact.jobs === 1 ? "" : "s"}
                {impact.items_on_boards > 0 && (
                  <>, including <strong>{impact.items_on_boards}</strong> currently on a board</>
                )}
                . This cannot be undone.
              </p>
            ) : (
              <p className="sub">
                This deletes the connector and everything scraped through it.
                This cannot be undone.
              </p>
            )}
            {error && <div className="banner error">{error}</div>}
            <div className="row" style={{ marginTop: 14 }}>
              <button className="ghost" onClick={() => setConfirmDelete(null)}>Cancel</button>
              <button className="primary danger" onClick={doDelete} disabled={busy === confirmDelete.id}>
                {busy === confirmDelete.id ? "Deleting…" : "Delete permanently"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// Health leads over risk tier in the owner's own list: risk is an admin
// concern decided once, health is the thing that silently costs them data.
function HealthPill({ connector }: { connector: Connector }) {
  if (connector.status !== "approved") return <span className="sub">—</span>;
  const cls =
    connector.health === "ok" ? "green" :
    connector.health === "degraded" ? "amber" :
    connector.health === "broken" ? "red" : "";
  return (
    <span className={`pill ${cls}`} title={connector.health_detail ?? ""}>
      {connector.health === "unknown" ? "not run yet" : connector.health}
    </span>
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
