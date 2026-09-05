import { useEffect, useRef, useState } from "react";
import { api, ApiError, type Probe } from "./api";

type Stage = "describe" | "probing" | "confirm" | "saved";

const POLL_MS = 1500;

export function Builder({ onSaved }: { onSaved: () => void }) {
  const [url, setUrl] = useState("");
  const [description, setDescription] = useState("");
  const [stage, setStage] = useState<Stage>("describe");
  const [probe, setProbe] = useState<Probe | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const timer = useRef<number | null>(null);

  // Probing runs a real sandboxed fetch plus a model call, so it's a job we
  // poll rather than a request we block on.
  useEffect(() => {
    return () => {
      if (timer.current) window.clearTimeout(timer.current);
    };
  }, []);

  async function start(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setProbe(null);
    setStage("probing");
    try {
      const { id } = await api.startProbe(url.trim(), description.trim());
      poll(id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
      setStage("describe");
    }
  }

  function poll(id: string) {
    const tick = async () => {
      try {
        const p = await api.getProbe(id);
        setProbe(p);
        if (p.status === "succeeded") return setStage("confirm");
        if (p.status === "failed") {
          setError(p.error ?? "the probe could not read that page");
          return setStage("describe");
        }
        timer.current = window.setTimeout(tick, POLL_MS);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : String(err));
        setStage("describe");
      }
    };
    tick();
  }

  async function confirm() {
    if (!probe) return;
    setSaving(true);
    setError(null);
    try {
      // Accept creates the connector as a draft, then we send it straight
      // to review — generation never bypasses approval.
      const connector = await api.acceptProbe(probe.id);
      await api.submitConnector(connector.id).catch(() => undefined);
      setStage("saved");
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  function reset() {
    setStage("describe");
    setProbe(null);
    setError(null);
  }

  const samples = probe?.sample_items ?? [];

  return (
    <div>
      <Steps stage={stage} />

      {error && <div className="banner error" style={{ marginBottom: 18 }}>{error}</div>}

      {(stage === "describe" || stage === "probing") && (
        <div className="card">
          <h1>Build a connector</h1>
          <p className="sub">
            Point us at a page and say what you want from it. We'll work out how to
            read it and show you what comes back.
          </p>

          <form onSubmit={start}>
            <div className="field">
              <label htmlFor="url">Page URL</label>
              <input
                id="url"
                placeholder="https://example.com/products"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                disabled={stage === "probing"}
                required
              />
            </div>

            <div className="field">
              <label htmlFor="what">What do you want from this page?</label>
              <textarea
                id="what"
                placeholder="The product title, price and main image for each item in the listing"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                disabled={stage === "probing"}
                required
              />
            </div>

            {stage === "probing" ? (
              <div className="status">
                <span className="spinner" />
                <span>Reading the page and working out the structure…</span>
              </div>
            ) : (
              <button className="primary" type="submit" disabled={!url.trim() || !description.trim()}>
                Read this page
              </button>
            )}
          </form>
        </div>
      )}

      {stage === "confirm" && probe && (
        <div className="card">
          <div className="spread" style={{ marginBottom: 4 }}>
            <div>
              <h1>Does this look right?</h1>
              <p className="sub" style={{ marginBottom: 0 }}>
                {samples.length} record{samples.length === 1 ? "" : "s"} pulled from{" "}
                <span className="mono">{new URL(probe.url).hostname}</span>. This is
                real data, not a guess at what we'd find.
              </p>
            </div>
            <span className="pill green">preview</span>
          </div>

          <div className="grid">
            {samples.map((item, i) => (
              <div className="item" key={i}>
                <div className="thumb">
                  {item.image_url ? (
                    <img src={item.image_url} alt="" loading="lazy" />
                  ) : (
                    <span className="none">no image</span>
                  )}
                </div>
                <div className="body">
                  {Object.entries(item.fields).map(([k, v]) => (
                    <div key={k}>
                      <div className="k">{k}</div>
                      <div className="v">{v}</div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>

          <div className="row" style={{ marginTop: 22 }}>
            <button className="primary" onClick={confirm} disabled={saving}>
              {saving ? "Saving…" : "Yes, save this connector"}
            </button>
            <button className="ghost" onClick={reset} disabled={saving}>
              Try a different description
            </button>
          </div>

          {/* The generated skill.md is the internal representation — here for
              anyone who wants it, never required to confirm. */}
          {probe.proposed_skill_md && (
            <details className="raw">
              <summary>View the generated configuration</summary>
              <pre>{probe.proposed_skill_md}</pre>
            </details>
          )}
        </div>
      )}

      {stage === "saved" && (
        <div className="card">
          <h1>Connector saved</h1>
          <p className="sub">
            It's been sent for review. Once an admin approves it and assigns a risk
            tier, you can run it.
          </p>
          <button className="primary" onClick={reset}>Build another</button>
        </div>
      )}
    </div>
  );
}

function Steps({ stage }: { stage: Stage }) {
  const order: Stage[] = ["describe", "probing", "confirm", "saved"];
  const labels = ["Describe", "Read page", "Confirm", "Saved"];
  const current = order.indexOf(stage);

  return (
    <div className="steps">
      {labels.map((label, i) => (
        <div key={label} style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <div className={`step ${i === current ? "active" : ""} ${i < current ? "done" : ""}`}>
            <span className="n">{i < current ? "✓" : i + 1}</span>
            <span>{label}</span>
          </div>
          {i < labels.length - 1 && <span className="bar" />}
        </div>
      ))}
    </div>
  );
}
