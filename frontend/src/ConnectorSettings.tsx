// Operational settings: cadence, retention, notifications.
//
// Separate from the editor on purpose. Nothing here changes what the
// connector reaches or extracts, so nothing here goes back to review — it
// saves and takes effect. The editor is for the config a reviewer signed
// off on, and that needs approval to change.
import { useState } from "react";
import { api, ApiError, type Connector } from "./api";

// Mirrors the CHECK constraint in the schema. Stated here too so the UI can
// explain the ceiling instead of surfacing a database error.
const MAX_RETENTION_DAYS = 7;

export function ConnectorSettings({
  connector,
  onClose,
  onSaved,
}: {
  connector: Connector;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [runEvery, setRunEvery] = useState(connector.run_every_days);
  const [retention, setRetention] = useState(connector.retention_days);
  const [notify, setNotify] = useState(connector.notify_on_finish);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.updateConnector(connector.id, {
        run_every_days: runEvery,
        retention_days: retention,
        notify_on_finish: notify,
      });
      onSaved();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="card modal" onClick={(e) => e.stopPropagation()}>
        <h2>{connector.name}</h2>
        <p className="sub">
          How this runs and how long its data is kept. Doesn't need approval —
          it doesn't change what gets scraped.
        </p>

        <div className="field">
          <label className="k">Run automatically</label>
          <div className="row">
            <input
              type="number"
              min={0}
              max={365}
              value={runEvery}
              onChange={(e) => setRunEvery(Number(e.target.value))}
              style={{ width: 90 }}
            />
            <span className="sub">
              {runEvery === 0 ? "days — 0 means manual only" : `days between runs`}
            </span>
          </div>
          {connector.status !== "approved" && runEvery > 0 && (
            <div className="sub">
              Scheduled runs start once this connector is approved.
            </div>
          )}
          {connector.last_run_at && (
            <div className="sub">
              Last run {new Date(connector.last_run_at).toLocaleString()}
            </div>
          )}
        </div>

        <div className="field">
          <label className="k">Keep scraped data for</label>
          <div className="row">
            <input
              type="number"
              min={1}
              max={MAX_RETENTION_DAYS}
              value={retention}
              onChange={(e) =>
                setRetention(Math.min(MAX_RETENTION_DAYS, Math.max(1, Number(e.target.value))))
              }
              style={{ width: 90 }}
            />
            <span className="sub">days</span>
          </div>
          <div className="sub">
            Items and their stored images are deleted this long after they're
            scraped. Seven days is the maximum and can't be raised.
          </div>
        </div>

        <div className="field">
          <label className="row">
            <input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} />
            <span>Notify me when a run finishes</span>
          </label>
          <div className="sub">Shows up in the bell, for successes and failures.</div>
        </div>

        {error && <div className="banner error">{error}</div>}

        <div className="row" style={{ marginTop: 14 }}>
          <button className="ghost" onClick={onClose}>Cancel</button>
          <button className="primary" onClick={save} disabled={busy}>
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
    </div>
  );
}
