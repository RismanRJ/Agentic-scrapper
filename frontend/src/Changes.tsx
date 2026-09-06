// The home screen: what moved since you last looked.
//
// This is the screen the product is actually for. Everything else —
// connectors, jobs, tiers, sandboxes — is plumbing that exists so this
// page can be true. It leads because "50 shirts" is a screenshot and
// "3 competitors cut prices on oxfords this week" is a decision.
import { useCallback, useEffect, useState } from "react";
import { api, type Change, type Connector, type Summary } from "./api";

const WINDOWS = [
  { days: 1, label: "24 hours" },
  { days: 7, label: "7 days" },
  { days: 30, label: "30 days" },
];

const KINDS: { value: string; label: string }[] = [
  { value: "", label: "Everything" },
  { value: "price_drop", label: "Price drops" },
  { value: "price_rise", label: "Price rises" },
  { value: "new", label: "New products" },
  { value: "gone", label: "Gone" },
  { value: "back_in_stock", label: "Back in stock" },
];

export function Changes({ connectors }: { connectors: Connector[] }) {
  const [days, setDays] = useState(7);
  const [kind, setKind] = useState("");
  const [summary, setSummary] = useState<Summary | null>(null);
  const [rows, setRows] = useState<Change[] | null>(null);

  const load = useCallback(() => {
    api.summary(days).then(setSummary).catch(() => undefined);
    api.changes(days, kind).then(setRows).catch(() => setRows([]));
  }, [days, kind]);

  useEffect(load, [load]);

  const unhealthy = connectors.filter(
    (c) => c.status === "approved" && (c.health === "broken" || c.health === "degraded")
  );

  return (
    <div>
      {/* A broken connector is silently returning nothing, so it goes above
          the numbers — those numbers are wrong while it is broken. */}
      {unhealthy.length > 0 && (
        <div className="card attention" style={{ marginBottom: 16 }}>
          <h2>Needs attention</h2>
          {unhealthy.map((c) => (
            <div key={c.id} className="attention-row">
              <span className={`pill ${c.health === "broken" ? "red" : "amber"}`}>{c.health}</span>
              <strong>{c.name}</strong>
              <span className="sub">{c.health_detail}</span>
            </div>
          ))}
          <p className="sub" style={{ marginTop: 10 }}>
            Until this is fixed, the figures below are missing whatever these
            connectors stopped seeing.
          </p>
        </div>
      )}

      <div className="card">
        <div className="spread">
          <h1 style={{ margin: 0 }}>What changed</h1>
          <div className="row">
            <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
              {WINDOWS.map((w) => (
                <option key={w.days} value={w.days}>Last {w.label}</option>
              ))}
            </select>
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {KINDS.map((k) => (
                <option key={k.value} value={k.value}>{k.label}</option>
              ))}
            </select>
          </div>
        </div>

        {summary && (
          <div className="stat-grid">
            <Stat n={summary.price_drops} label="price drops" tone="good" />
            <Stat n={summary.price_rises} label="price rises" />
            <Stat n={summary.new_products} label="new products" />
            <Stat n={summary.gone} label="listings gone" />
            <Stat n={summary.watching} label="sources watched" />
          </div>
        )}

        {rows === null && <div className="status"><span className="spinner" /><span>Loading…</span></div>}

        {rows?.length === 0 && (
          <div className="empty">
            Nothing yet. Changes appear after a source has been scraped twice —
            the first run is the baseline, the second is the news.
          </div>
        )}

        {rows && rows.length > 0 && (
          <table className="list">
            <thead>
              <tr><th>Product</th><th>Source</th><th>Change</th><th>When</th></tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.id}>
                  <td>
                    {c.source_url ? (
                      <a href={c.source_url} target="_blank" rel="noreferrer">
                        {c.title ?? "(untitled)"}
                      </a>
                    ) : (
                      c.title ?? "(untitled)"
                    )}
                  </td>
                  <td className="mono sub">{c.domain}</td>
                  <td><ChangeCell change={c} /></td>
                  <td className="sub">{ago(c.detected_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function Stat({ n, label, tone }: { n: number; label: string; tone?: "good" }) {
  return (
    <div className="stat">
      <div className={`stat-n ${tone === "good" && n > 0 ? "good" : ""}`}>{n}</div>
      <div className="sub">{label}</div>
    </div>
  );
}

function ChangeCell({ change }: { change: Change }) {
  const { kind, old_price, new_price, currency } = change;

  if (kind === "price_drop" || kind === "price_rise") {
    const delta =
      old_price && new_price ? Math.round(((new_price - old_price) / old_price) * 100) : null;
    return (
      <span className={kind === "price_drop" ? "delta down" : "delta up"}>
        {money(old_price, currency)} → <strong>{money(new_price, currency)}</strong>
        {delta !== null && <span className="pct"> {delta > 0 ? "+" : ""}{delta}%</span>}
      </span>
    );
  }
  if (kind === "new") return <span className="pill">new{new_price ? ` at ${money(new_price, currency)}` : ""}</span>;
  if (kind === "gone") return <span className="pill amber">no longer listed</span>;
  return <span className="pill">back in stock</span>;
}

function money(amount: number | null, currency: string | null): string {
  if (amount === null) return "—";
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: currency ?? "INR",
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return String(amount);
  }
}

function ago(iso: string): string {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 60) return `${Math.max(mins, 0)}m ago`;
  if (mins < 1440) return `${Math.round(mins / 60)}h ago`;
  return `${Math.round(mins / 1440)}d ago`;
}
