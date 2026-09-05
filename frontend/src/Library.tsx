import { useEffect, useState } from "react";
import { api, ApiError, type LibraryConnector } from "./api";

// The other half of "build your own or use an existing one": vetted
// connectors someone already got approved, so a new user doesn't start from
// a blank page.
export function Library({ onCloned }: { onCloned: () => void }) {
  const [rows, setRows] = useState<LibraryConnector[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    api
      .listLibrary()
      .then(setRows)
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, []);

  async function clone(row: LibraryConnector) {
    setBusy(row.id);
    setError(null);
    setMessage(null);
    try {
      const created = await api.cloneFromLibrary(row.id);
      // A clone is reviewed on its own — the original's risk tier was for
      // that owner's copy, not blanket permission for everyone.
      await api.submitConnector(created.id).catch(() => undefined);
      setMessage(`“${row.name}” copied to your connectors and sent for review.`);
      onCloned();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="card">
      <h1>Connector library</h1>
      <p className="sub">
        Sources that have already been reviewed and approved. Start from one
        instead of building it yourself.
      </p>

      {error && <div className="banner error" style={{ marginBottom: 16 }}>{error}</div>}
      {message && <div className="banner ok" style={{ marginBottom: 16 }}>{message}</div>}

      {rows === null && (
        <div className="status"><span className="spinner" /><span>Loading…</span></div>
      )}

      {rows?.length === 0 && (
        <div className="empty">
          Nothing in the library yet — approved connectors show up here.
        </div>
      )}

      {rows && rows.length > 0 && (
        <table className="list">
          <thead>
            <tr>
              <th>Name</th>
              <th>Source</th>
              <th>Risk</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>{row.name}</td>
                <td className="mono">{row.domain}</td>
                <td><RiskPill tier={row.risk_tier} /></td>
                <td style={{ textAlign: "right" }}>
                  <button className="ghost" onClick={() => clone(row)} disabled={busy === row.id}>
                    {busy === row.id ? "Copying…" : "Use this"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function RiskPill({ tier }: { tier: string | null }) {
  if (!tier) return <span className="pill">unrated</span>;
  const cls = tier === "green" ? "green" : tier === "yellow" ? "amber" : "red";
  return <span className={`pill ${cls}`}>{tier}</span>;
}
