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
import { api, type Connector, type JobRun } from "./api";

// While anything is running, poll fast enough that the stage changes are
// visible. When nothing is, back off — an idle tab should not keep a
// connection warm for news that only arrives on a schedule.
const ACTIVE_POLL_MS = 2000;
const IDLE_POLL_MS = 15000;

const STAGES = ["queued", "running", "succeeded"];

export function Activity({ connectors }: { connectors: Connector[] }) {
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
      <div className="card">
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
  const diagnostics: string[] = Array.isArray(stats.diagnostics) ? stats.diagnostics : [];
  const live = run.state === "queued" || run.state === "running";

  return (
    <div className={`card run ${live ? "live" : ""}`} style={{ marginTop: 12 }}>
      <div className="spread">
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
        <span className="sub mono">{duration(run)}</span>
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

      {/* Diagnostics are where a run explains itself — which engine gave up,
          which image failed, why a capture was skipped. */}
      {diagnostics.length > 0 && (
        <details className="diag">
          <summary>{diagnostics.length} note{diagnostics.length === 1 ? "" : "s"} from this run</summary>
          {diagnostics.map((d, i) => (
            <div key={i} className="mono sub diag-line">{d}</div>
          ))}
        </details>
      )}
    </div>
  );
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
