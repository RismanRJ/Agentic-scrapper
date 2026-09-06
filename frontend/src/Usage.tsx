// What this account has used, against what its plan allows.
//
// Every number here is measured. A dashboard that shows a figure nobody
// computed is worse than one showing fewer figures — the reason to look is
// to find out whether you are about to hit something, and a decorative
// gauge answers that wrongly.
import { useEffect, useState } from "react";
import { api, type UsageReport } from "./api";
import { humanInterval } from "./Plans";

// Past this a limit is close enough to plan around rather than discover.
const WARN_AT = 0.8;

export function Usage({ onOpenPlans }: { onOpenPlans: () => void }) {
  const [usage, setUsage] = useState<UsageReport | null>(null);

  useEffect(() => {
    api.usage().then(setUsage).catch(() => undefined);
    const t = setInterval(() => api.usage().then(setUsage).catch(() => undefined), 30000);
    return () => clearInterval(t);
  }, []);

  if (!usage) return null;
  const { plan } = usage;

  return (
    <div className="card usage">
      <div className="spread">
        <div className="row">
          <h2 style={{ margin: 0 }}>Usage</h2>
          <span className="pill">{plan.name} plan</span>
        </div>
        <button className="ghost" onClick={onOpenPlans}>Change plan</button>
      </div>

      <div className="gauges">
        <Gauge
          label="Storage"
          used={usage.storage.used_bytes}
          cap={usage.storage.cap_bytes}
          format={bytes}
        />
        <Gauge
          label="Runs this hour"
          used={usage.jobs_this_hour.used}
          cap={usage.jobs_this_hour.cap}
        />
        <Gauge
          label="Running now"
          used={usage.concurrent_jobs.used}
          cap={usage.concurrent_jobs.cap}
        />
      </div>

      <div className="facts">
        <Fact label="Sources watched" value={String(usage.sources.approved)} />
        <Fact
          label="Need attention"
          value={String(usage.sources.needs_attention)}
          tone={usage.sources.needs_attention > 0 ? "bad" : undefined}
        />
        <Fact label="Runs as often as" value={humanInterval(plan.min_interval_minutes)} />
        <Fact label="Keeps data" value={`${plan.max_retention_days} days`} />
        <Fact label="Memory per run" value={usage.sandbox_memory} />
        <Fact label="Images held" value={usage.items.toLocaleString()} />
        {/* Observations outlive the images they came from — that gap is the
            retention split working, not a discrepancy. */}
        <Fact label="Price observations" value={usage.observations.toLocaleString()} />
      </div>
    </div>
  );
}

function Gauge({
  label,
  used,
  cap,
  format = (n: number) => n.toLocaleString(),
}: {
  label: string;
  used: number;
  cap: number;
  format?: (n: number) => string;
}) {
  const ratio = cap > 0 ? Math.min(used / cap, 1) : 0;
  const tone = ratio >= 1 ? "bad" : ratio >= WARN_AT ? "warn" : "";
  return (
    <div className="gauge">
      <div className="spread">
        <span className="k">{label}</span>
        <span className={`mono gauge-n ${tone}`}>
          {format(used)} / {format(cap)}
        </span>
      </div>
      <div className="bar-track">
        <div className={`bar-fill ${tone}`} style={{ width: `${Math.max(ratio * 100, 1)}%` }} />
      </div>
    </div>
  );
}

function Fact({ label, value, tone }: { label: string; value: string; tone?: "bad" }) {
  return (
    <div className="fact">
      <div className={`fact-v ${tone === "bad" ? "bad" : ""}`}>{value}</div>
      <div className="sub">{label}</div>
    </div>
  );
}

function bytes(n: number): string {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`;
  if (n >= 1024 ** 2) return `${Math.round(n / 1024 ** 2)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}
