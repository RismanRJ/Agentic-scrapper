// Pricing. What each tier costs and what it actually unlocks.
//
// The tiers are sold on schedule granularity, so that is what leads: how
// fresh your data can be. Concurrency and storage matter, but nobody
// upgrades for a bigger bucket — they upgrade because daily isn't often
// enough.
import { useEffect, useState } from "react";
import { api, ApiError, type Me, type Plan } from "./api";

export function Plans({ onChanged }: { onChanged: () => void }) {
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.plans().then(setPlans).catch((e) => setError(String(e)));
    api.me().then(setMe).catch(() => undefined);
  }, []);

  async function choose(plan: Plan) {
    setBusy(plan.code);
    setError(null);
    try {
      const { plan: next } = await api.changePlan(plan.code);
      setMe((prev) => (prev ? { ...prev, plan: next } : prev));
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="card">
      <h1>Plans</h1>
      <p className="sub">
        How often your connectors can run themselves, and how long their
        results and your moodboards are kept.
      </p>

      <div className="banner" style={{ marginBottom: 16 }}>
        No payment is taken yet — choosing a plan grants it immediately. The
        checkout goes here.
      </div>

      {error && <div className="banner error" style={{ marginBottom: 16 }}>{error}</div>}

      <div className="plan-grid">
        {(plans ?? []).map((p) => {
          const current = me?.plan.code === p.code;
          return (
            <div key={p.code} className={`plan ${current ? "current" : ""}`}>
              <div className="plan-name">{p.name}</div>
              <div className="plan-price">
                {p.price_cents === 0 ? "Free" : formatMoney(p.price_cents, p.currency)}
                {p.price_cents > 0 && <span className="sub"> /month</span>}
              </div>
              <div className="plan-headline">
                Runs as often as <strong>{humanInterval(p.min_interval_minutes)}</strong>
              </div>
              <ul className="plan-features">
                <li>
                  Keeps data &amp; boards {p.max_retention_days} day
                  {p.max_retention_days === 1 ? "" : "s"}
                </li>
                <li>{p.max_concurrent_jobs} concurrent job{p.max_concurrent_jobs === 1 ? "" : "s"}</li>
                <li>{p.jobs_per_hour} runs per hour</li>
                <li>{formatBytes(p.storage_bytes_cap)} storage</li>
              </ul>
              <button
                className={current ? "ghost" : "primary"}
                disabled={current || busy === p.code}
                onClick={() => choose(p)}
              >
                {current ? "Current plan" : busy === p.code ? "Switching…" : "Choose"}
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// Mirrors plans.HumanInterval in Go. Duplicated deliberately: one line of
// formatting is not worth an endpoint round-trip, and the two are covered
// by tests on their own side.
export function humanInterval(minutes: number): string {
  if (minutes <= 0) return "manually";
  if (minutes % 1440 === 0) {
    const d = minutes / 1440;
    return d === 1 ? "every day" : `every ${d} days`;
  }
  if (minutes % 60 === 0) {
    const h = minutes / 60;
    return h === 1 ? "every hour" : `every ${h} hours`;
  }
  return `every ${minutes} minutes`;
}

function formatMoney(cents: number, currency: string): string {
  const amount = cents / 100;
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return `${amount} ${currency}`;
  }
}

function formatBytes(bytes: number): string {
  const gb = bytes / 1024 ** 3;
  return gb >= 1 ? `${Math.round(gb)} GB` : `${Math.round(bytes / 1024 ** 2)} MB`;
}
