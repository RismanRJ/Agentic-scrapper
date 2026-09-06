// Showing the work.
//
// A scrape takes minutes and happens inside a container nobody can see, so
// the product spends most of its time looking like it is doing nothing.
// That is a real problem and not only a cosmetic one: when a run is
// invisible, a slow run and a broken run feel identical, and people reload
// the page wondering whether they clicked the button.
//
// So this shows each run's stage, what it found, and what it decided —
// including the diagnostics, which are usually the interesting part.
import { useCallback, useEffect, useState } from "react";
import { api, type Connector, type JobEvent, type JobRun } from "./api";
import { Usage } from "./Usage";

// While anything is running, poll fast enough that the stage changes are
// visible. When nothing is, back off — an idle tab should not keep a
// connection warm for news that only arrives on a schedule.
const ACTIVE_POLL_MS = 2000;
const IDLE_POLL_MS = 15000;

const STAGES = ["queued", "running", "succeeded"];

export function Activity({
  connectors,
  onOpenPlans,
}: {
  connectors: Connector[];
  onOpenPlans: () => void;
}) {
  const [runs, setRuns] = useState<JobRun[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(() => {
    api.jobs().then(setRuns).catch(() => setRuns([]));
  }, []);

  useEffect(load, [load]);

  const active = (runs ?? []).some((r) => r.state === "queued" || r.state === "running");
  useEffect(() => {
    const t = setInterval(load, active ? ACTIVE_POLL_MS : IDLE_POLL_MS);
    return () => clearInterval(t);
  }, [active, load]);

  const runnable = connectors.filter((c) => c.status === "approved");

  async function runNow(connectorId: string) {
    setBusy(connectorId);
    try {
      await api.createJob(connectorId);
      load();
    } catch {
      /* the run appears in the list either way; errors show on the row */
    } finally {
      setBusy(null);
    }
  }

  return (
    <div>
      <Usage onOpenPlans={onOpenPlans} />

      <div className="card" style={{ marginTop: 12 }}>
        <h1>Activity</h1>
        <p className="sub">
          Every run, what stage it reached, and what it found. Updates live
          while something is working.
        </p>

        {runnable.length > 0 && (
          <div className="row wrap" style={{ marginTop: 12 }}>
            {runnable.map((c) => (
              <button
                key={c.id}
                className="ghost"
                onClick={() => runNow(c.id)}
                disabled={busy === c.id}
              >
                {busy === c.id ? "Starting…" : `Run ${c.name}`}
              </button>
            ))}
          </div>
        )}
      </div>

      {runs === null && (
        <div className="card"><div className="status"><span className="spinner" /><span>Loading…</span></div></div>
      )}

      {runs?.length === 0 && (
        <div className="card"><div className="empty">Nothing has run yet.</div></div>
      )}

      {runs?.map((run) => <RunCard key={run.id} run={run} />)}
    </div>
  );
}

function RunCard({ run }: { run: JobRun }) {
  const stats = run.stats ?? {};
  const live = run.state === "queued" || run.state === "running";
  const [open, setOpen] = useState(live);
  const [events, setEvents] = useState<JobEvent[] | null>(null);

  // The log is what a run did, and it is written as it happens — so an
  // open card keeps refreshing while the run is still going, and a
  // finished one is fetched once.
  useEffect(() => {
    if (!open) return;
    const load = () => api.jobEvents(run.id).then(setEvents).catch(() => setEvents([]));
    load();
    if (!live) return;
    const t = setInterval(load, ACTIVE_POLL_MS);
    return () => clearInterval(t);
  }, [open, live, run.id]);

  return (
    <div className={`card run ${live ? "live" : ""}`} style={{ marginTop: 12 }}>
      <div className="spread clickable" onClick={() => setOpen((v) => !v)}>
        <div className="row">
          {live && <span className="spinner" />}
          <strong>{run.connector}</strong>
          <StatePill state={run.state} />
          {run.tier_reached != null && (
            <span className="pill" title="Which engine got the page">
              tier {run.tier_reached}
            </span>
          )}
        </div>
        <div className="row">
          <span className="sub mono">{duration(run)}</span>
          <span className="sub">{open ? "▾" : "▸"}</span>
        </div>
      </div>

      <Stages state={run.state} />

      {run.state === "succeeded" && (
        <div className="run-stats">
          <Metric n={stats.items_found} label="found" />
          <Metric n={stats.items_stored} label="stored" />
          <Metric n={stats.items_deduplicated} label="already had" />
          <Metric n={stats.changes_detected} label="changes" highlight />
          <Metric n={stats.network_payloads_captured} label="API responses" />
        </div>
      )}

      {run.error && <div className="banner error" style={{ marginTop: 10 }}>{run.error}</div>}

      {open && (
        <div className="log">
          {events === null && <div className="sub">Loading log…</div>}
          {events?.length === 0 && (
            <div className="sub">
              No log for this run — it predates step logging, or it never started.
            </div>
          )}
          {events?.map((e, i) => (
            <div key={i} className={`log-line ${e.level}`}>
              <span className="mono log-at">{clock(e.at)}</span>
              <span className={`log-dot ${e.level}`} />
              <span className="log-msg">{e.message}</span>
            </div>
          ))}
          {live && <div className="sub log-live"><span className="spinner" /> still working…</div>}
        </div>
      )}
    </div>
  );
}

function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, {
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

function Stages({ state }: { state: string }) {
  const failed = state === "failed";
  const reached = failed ? 2 : STAGES.indexOf(state) + 1;
  return (
    <div className="stages">
      {STAGES.map((stage, i) => (
        <div key={stage} className="stage">
          <span
            className={`dot ${i < reached ? "on" : ""} ${failed && i === reached - 1 ? "bad" : ""}`}
          />
          <span className="sub">{failed && i === STAGES.length - 1 ? "failed" : stage}</span>
          {i < STAGES.length - 1 && <span className="bar" />}
        </div>
      ))}
    </div>
  );
}

function Metric({ n, label, highlight }: { n: unknown; label: string; highlight?: boolean }) {
  if (typeof n !== "number") return null;
  return (
    <div className="metric">
      <div className={`metric-n ${highlight && n > 0 ? "good" : ""}`}>{n}</div>
      <div className="sub">{label}</div>
    </div>
  );
}

function StatePill({ state }: { state: string }) {
  const cls =
    state === "succeeded" ? "green" : state === "failed" ? "red" :
    state === "running" ? "amber" : "";
  return <span className={`pill ${cls}`}>{state}</span>;
}

function duration(run: JobRun): string {
  const start = run.started_at ?? run.enqueued_at;
  const end = run.finished_at ?? new Date().toISOString();
  const secs = Math.max(0, Math.round((new Date(end).getTime() - new Date(start).getTime()) / 1000));
  return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`;
}
