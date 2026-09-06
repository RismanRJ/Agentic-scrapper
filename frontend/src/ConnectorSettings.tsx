// Operational settings: cadence, retention, notifications.
//
// Separate from the editor on purpose. Nothing here changes what the
// connector reaches or extracts, so nothing here goes back to review — it
// saves and takes effect. The editor is for the config a reviewer signed
// off on, and that needs approval to change.
import { useEffect, useState } from "react";
import { api, ApiError, type Connector, type Me } from "./api";
import { humanInterval } from "./Plans";

// The cadences offered, tightest first. Which are selectable depends on the
// account's plan — the rest are shown disabled rather than hidden, because
// "you can't do this" and "this doesn't exist" are different messages and
// only one of them sells a plan.
const INTERVALS = [15, 60, 180, 360, 720, 1440, 2880, 10080];

export function ConnectorSettings({
  connector,
  onClose,
  onSaved,
}: {
  connector: Connector;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [runEvery, setRunEvery] = useState(connector.run_every_minutes);
  const [me, setMe] = useState<Me | null>(null);
  const [retention, setRetention] = useState(connector.retention_days);
  const [notify, setNotify] = useState(connector.notify_on_finish);
  const [captureImages, setCaptureImages] = useState(connector.capture_images);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.me().then(setMe).catch(() => undefined);
  }, []);

  const floor = me?.plan.min_interval_minutes ?? 1440;
  // Until the plan loads, assume the tightest one rather than offering
  // something the save would then refuse.
  const retentionCap = me?.plan.max_retention_days ?? 3;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.updateConnector(connector.id, {
        run_every_minutes: runEvery,
        retention_days: retention,
        notify_on_finish: notify,
        capture_images: captureImages,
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
          <select value={runEvery} onChange={(e) => setRunEvery(Number(e.target.value))}>
            <option value={0}>Manually only</option>
            {INTERVALS.map((m) => {
              const locked = m < floor;
              return (
                <option key={m} value={m} disabled={locked}>
                  {humanInterval(m)}
                  {locked ? "  — needs a higher plan" : ""}
                </option>
              );
            })}
          </select>
          {me && (
            <div className="sub">
              Your {me.plan.name} plan runs a connector as often as{" "}
              {humanInterval(me.plan.min_interval_minutes)}.
            </div>
          )}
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
          <label className="k">Images</label>
          <label className="row">
            <input
              type="checkbox"
              checked={captureImages}
              onChange={(e) => setCaptureImages(e.target.checked)}
            />
            <span>Download and store product images</span>
          </label>
          <div className="sub">
            Images are most of what a scrape downloads and nearly all of what
            it stores. Turn this off and runs get faster and cheaper — the
            browser stops requesting them entirely — and you still get names,
            prices, links and every price change.
          </div>
          {!captureImages && (
            <div className="sub">
              Moodboards need pictures, so leave this on for boards. Price and
              stock tracking does not.
            </div>
          )}
        </div>

        <div className="field">
          <label className="k">Keep scraped data for</label>
          <div className="row">
            <input
              type="number"
              min={1}
              max={retentionCap}
              value={retention}
              onChange={(e) =>
                setRetention(Math.min(retentionCap, Math.max(1, Number(e.target.value))))
              }
              style={{ width: 90 }}
            />
            <span className="sub">days</span>
          </div>
          <div className="sub">
            Items, their stored images and moodboards you stop touching are
            deleted this long afterwards.
          </div>
          {me && (
            <div className="sub">
              Your {me.plan.name} plan keeps data for up to {retentionCap} day
              {retentionCap === 1 ? "" : "s"}
              {retentionCap < 7 ? " — a higher plan keeps it longer." : "."}
            </div>
          )}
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
