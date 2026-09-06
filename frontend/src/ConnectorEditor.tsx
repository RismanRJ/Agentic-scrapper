// The connector editor: say what you want changed, get back a form of what
// this platform can actually do about it.
//
// The form is built from the scoping result, and every row in it came from
// the platform's own capability catalogue — the model chooses which knobs a
// request maps onto, never what knobs exist. That is why "what it can't do"
// gets equal billing: a request the platform cannot serve should be told
// to the user plainly, not quietly approximated with a setting that does
// something adjacent.
import { useCallback, useEffect, useState } from "react";
import { api, type ConnectorDetail, type ScopeChange } from "./api";

const POLL_MS = 2000;

export function ConnectorEditor({
  connectorId,
  onBack,
  onSubmitted,
}: {
  connectorId: string;
  onBack: () => void;
  onSubmitted: () => void;
}) {
  const [connector, setConnector] = useState<ConnectorDetail | null>(null);
  const [request, setRequest] = useState("");
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [status, setStatus] = useState("");
  const [showRaw, setShowRaw] = useState(false);
  const [rawDraft, setRawDraft] = useState("");

  const load = useCallback(async () => {
    const c = await api.getConnector(connectorId);
    setConnector(c);
    setRawDraft(c.skill_md);
    return c;
  }, [connectorId]);

  useEffect(() => {
    void load();
  }, [load]);

  // Scoping is an LLM call on a worker, so the editor polls rather than
  // holding a request open and looking hung on a slow model.
  useEffect(() => {
    if (connector?.scope_status !== "running") return;
    const t = setInterval(() => {
      void load().then((c) => {
        if (c.scope_status === "ready") {
          setValues(
            Object.fromEntries((c.scope_result?.changes ?? []).map((ch) => [ch.field, ch.value]))
          );
          setStatus("");
        }
        if (c.scope_status === "failed") setStatus(c.scope_error ?? "scoping failed");
      });
    }, POLL_MS);
    return () => clearInterval(t);
  }, [connector?.scope_status, load]);

  async function askForScope() {
    if (!request.trim()) return;
    setStatus("working out what's possible…");
    try {
      await api.scopeConnector(connectorId, request);
      await load();
    } catch (e) {
      setStatus(e instanceof Error ? e.message : "could not start");
    }
  }

  async function applyAndSubmit() {
    if (!connector) return;
    setStatus("saving…");
    try {
      const skillMD = applyChanges(connector.skill_md, connector.scope_result?.changes ?? [], values);
      await api.saveConnectorConfig(connectorId, skillMD);

      // Operational settings are not part of the reviewed config, so they
      // are saved separately and take effect without waiting for approval.
      const settings = operationalSettings(values);
      if (Object.keys(settings).length > 0) await api.updateConnector(connectorId, settings);

      await api.submitConnector(connectorId);
      onSubmitted();
    } catch (e) {
      setStatus(e instanceof Error ? e.message : "could not save");
    }
  }

  async function saveRaw() {
    setStatus("saving…");
    try {
      await api.saveConnectorConfig(connectorId, rawDraft);
      await load();
      setStatus("saved");
    } catch (e) {
      setStatus(e instanceof Error ? e.message : "could not save");
    }
  }

  if (!connector) return <div className="card">Loading…</div>;

  const scoped = connector.scope_result;
  const editable = connector.status === "draft" || connector.status === "rejected";

  return (
    <div>
      <div className="spread" style={{ marginBottom: 16 }}>
        <div className="row">
          <button className="ghost" onClick={onBack}>← Connectors</button>
          <h2 style={{ margin: 0 }}>{connector.name}</h2>
          <span className={`pill ${connector.status === "approved" ? "" : "amber"}`}>
            {connector.status}
          </span>
        </div>
        {status && <span className="mono">{status}</span>}
      </div>

      {!editable && (
        <div className="card" style={{ marginBottom: 16 }}>
          <p className="sub" style={{ margin: 0 }}>
            This connector is approved, so its config is fixed — that config is
            what a reviewer signed off on. Fork it to change what it scrapes.
          </p>
        </div>
      )}

      <div className="card">
        <h2>What do you want it to do?</h2>
        <p className="sub">
          Plain language. It gets checked against what this platform can
          actually do, and you'll see anything it can't.
        </p>
        <textarea
          value={request}
          onChange={(e) => setRequest(e.target.value)}
          placeholder="e.g. scrape the first 5 pages, also grab the discount badge, and run it every 2 days"
          disabled={!editable}
        />
        <div className="row" style={{ marginTop: 10 }}>
          <button
            className="primary"
            onClick={askForScope}
            disabled={!editable || !request.trim() || connector.scope_status === "running"}
          >
            {connector.scope_status === "running" ? "Working…" : "Check what's possible"}
          </button>
          <button className="ghost" onClick={() => setShowRaw((v) => !v)}>
            {showRaw ? "Hide skill.md" : "Edit skill.md directly"}
          </button>
        </div>
      </div>

      {showRaw && (
        <div className="card" style={{ marginTop: 16 }}>
          <h2>skill.md</h2>
          <p className="sub">The escape hatch. Same validation as everything else.</p>
          <textarea
            className="mono"
            style={{ minHeight: 320 }}
            value={rawDraft}
            onChange={(e) => setRawDraft(e.target.value)}
            disabled={!editable}
          />
          <div className="row" style={{ marginTop: 10 }}>
            <button className="ghost" onClick={saveRaw} disabled={!editable}>Save</button>
          </div>
        </div>
      )}

      {scoped && connector.scope_status === "ready" && (
        <div className="card" style={{ marginTop: 16 }}>
          <h2>Here's what that means</h2>
          {scoped.summary && <p className="sub">{scoped.summary}</p>}

          {scoped.changes.length === 0 && scoped.unsupported.length === 0 && (
            <div className="empty">Nothing to change — it already does that.</div>
          )}

          {scoped.changes.map((change) => (
            <Field
              key={change.field}
              change={change}
              value={values[change.field]}
              onChange={(v) => setValues((prev) => ({ ...prev, [change.field]: v }))}
            />
          ))}

          {scoped.unsupported.length > 0 && (
            <div className="unsupported">
              <div className="k">Not possible here</div>
              {scoped.unsupported.map((u, i) => (
                <div key={i} className="unsupported-row">
                  <div className="v">{u.request}</div>
                  <div className="sub">{u.reason}</div>
                </div>
              ))}
            </div>
          )}

          {scoped.changes.length > 0 && (
            <div className="row" style={{ marginTop: 16 }}>
              <button className="primary" onClick={applyAndSubmit}>
                Apply and submit for approval
              </button>
              <span className="sub">
                Config changes need an admin. Schedule, retention and
                notifications apply straight away.
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Field({
  change,
  value,
  onChange,
}: {
  change: ScopeChange;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  return (
    <div className="field">
      <label className="k">{change.label}</label>
      {change.type === "int" && (
        <input
          type="number"
          min={change.min}
          max={change.max}
          value={Number(value ?? change.min ?? 0)}
          onChange={(e) => onChange(Number(e.target.value))}
        />
      )}
      {change.type === "bool" && (
        <label className="row">
          <input
            type="checkbox"
            checked={Boolean(value)}
            onChange={(e) => onChange(e.target.checked)}
          />
          <span className="sub">enabled</span>
        </label>
      )}
      {change.type === "choice" && (
        <select value={String(value ?? "")} onChange={(e) => onChange(e.target.value)}>
          {(change.options ?? []).map((opt) => (
            <option key={opt} value={opt}>{opt}</option>
          ))}
        </select>
      )}
      {change.type === "list" && (
        <textarea
          className="mono"
          value={Array.isArray(value) ? (value as string[]).join("\n") : ""}
          onChange={(e) => onChange(e.target.value.split("\n").map((s) => s.trim()).filter(Boolean))}
        />
      )}
      {change.type === "fields" && (
        <textarea
          className="mono"
          value={Object.entries((value ?? {}) as Record<string, string>)
            .map(([k, v]) => `${k}: ${v}`)
            .join("\n")}
          onChange={(e) => onChange(parseFieldLines(e.target.value))}
        />
      )}
      <div className="sub">{change.help}</div>
      {change.reason && <div className="sub reason">Why: {change.reason}</div>}
    </div>
  );
}

function parseFieldLines(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split("\n")) {
    const idx = line.indexOf(":");
    if (idx <= 0) continue;
    out[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
  }
  return out;
}

// Which of the scoped fields are operational rather than part of the config
// an admin reviews. Kept in one place so the two paths can't drift.
const OPERATIONAL = new Set(["run_every_days", "retention_days", "notify_on_finish"]);

function operationalSettings(values: Record<string, unknown>) {
  const out: Record<string, unknown> = {};
  for (const key of OPERATIONAL) if (key in values) out[key] = values[key];
  return out as Partial<{
    run_every_days: number;
    retention_days: number;
    notify_on_finish: boolean;
  }>;
}

// Rewrites skill.md from the confirmed form values.
//
// Line-oriented on purpose: skill.md is the artifact people read and diff,
// and round-tripping it through a YAML parser would reformat and reorder a
// file the user may have hand-written.
export function applyChanges(
  skillMD: string,
  changes: ScopeChange[],
  values: Record<string, unknown>
): string {
  let out = skillMD;

  for (const change of changes) {
    if (OPERATIONAL.has(change.field)) continue;
    const value = values[change.field];

    if (change.field === "max_pages") {
      out = out.replace(/^(\s*max_pages:\s*).*$/m, `$1${Number(value)}`);
    }
    if (change.field === "pagination_type") {
      out = out.replace(/^(\s*type:\s*).*$/m, `$1${String(value)}`);
    }
    if (change.field === "rate_limit") {
      out = out.replace(/^(rate_limit:\s*).*$/m, `$1"${String(value)}"`);
    }
    if (change.field === "extra_domains") {
      const list = (value as string[]) ?? [];
      const block = list.length
        ? `extra_domains:\n${list.map((d) => `  - ${d}`).join("\n")}\n`
        : "";
      out = /^extra_domains:/m.test(out)
        ? out.replace(/^extra_domains:\n(?:\s+-\s.*\n)*/m, block)
        : out.replace(/^(allowed_actions:)/m, `${block}$1`);
    }
    if (change.field === "fields") {
      const fields = (value as Record<string, string>) ?? {};
      const item = out.match(/^\s*item:\s*.*$/m)?.[0] ?? '  item: ""';
      const block = [item, ...Object.entries(fields).map(([k, v]) => `  ${k}: "${v}"`)].join("\n");
      out = out.replace(/^selectors:\n(?:\s{2}\S.*\n)*/m, `selectors:\n${block}\n`);
      out = out.replace(
        /^output_schema:\n(?:\s+-\s.*\n)*/m,
        `output_schema:\n${Object.keys(fields).map((k) => `  - ${k}`).join("\n")}\n`
      );
    }
  }
  return out;
}
