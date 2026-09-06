// Thin fetch wrapper. The token lives in memory + localStorage; there's no
// refresh flow yet, so a 401 just drops you back to the login screen.

const TOKEN_KEY = "scrapyard.token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init.headers ?? {}),
    },
  });

  if (res.status === 204) return undefined as T;

  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, (body as { error?: string }).error ?? res.statusText);
  }
  return body as T;
}

export type SampleItem = { fields: Record<string, string>; image_url: string | null };

export type Probe = {
  id: string;
  status: "pending" | "running" | "succeeded" | "failed";
  url: string;
  sample_items: SampleItem[] | null;
  proposed_skill_md?: string;
  error?: string;
};

export type LibraryConnector = {
  id: string;
  name: string;
  domain: string;
  risk_tier: string | null;
};

export type Connector = {
  id: string;
  name: string;
  domain: string;
  status: string;
  risk_tier: string | null;
  run_every_minutes: number;
  retention_days: number;
  notify_on_finish: boolean;
  last_run_at: string | null;
  health: "unknown" | "ok" | "degraded" | "broken";
  health_detail: string | null;
  last_item_count: number | null;
  capture_images: boolean;
};

// One row of the form the editor renders. The shape comes from the
// platform's capability catalogue, not from the model — the model only
// says which of these a request maps onto (worker/agents/capabilities.py).
export type ScopeChange = {
  field: string;
  value: unknown;
  reason: string;
  type: "int" | "bool" | "choice" | "list" | "fields";
  label: string;
  help: string;
  min?: number;
  max?: number;
  options?: string[];
};

export type ScopeResult = {
  summary: string;
  changes: ScopeChange[];
  unsupported: { request: string; reason: string }[];
};

export type ConnectorDetail = Connector & {
  skill_md: string;
  scope_status: "running" | "ready" | "failed" | null;
  scope_result?: ScopeResult;
  scope_error: string | null;
};

export type ConnectorImpact = {
  jobs: number;
  items: number;
  items_on_boards: number;
};

export type JobRun = {
  id: string;
  connector_id: string;
  connector: string;
  state: "queued" | "running" | "succeeded" | "failed";
  tier_reached: number | null;
  error: string | null;
  enqueued_at: string;
  started_at: string | null;
  finished_at: string | null;
  // Shape comes from the worker and grows over time, so it is read
  // defensively rather than typed exhaustively here.
  stats: Record<string, unknown> | null;
};

export type Change = {
  id: string;
  connector: string;
  domain: string;
  kind: "new" | "price_drop" | "price_rise" | "back_in_stock" | "gone";
  title: string | null;
  old_price: number | null;
  new_price: number | null;
  currency: string | null;
  detected_at: string;
  source_url: string | null;
};

export type Summary = {
  days: number;
  price_drops: number;
  price_rises: number;
  new_products: number;
  gone: number;
  watching: number;
  needs_attention: number;
};

export type Plan = {
  code: string;
  name: string;
  price_cents: number;
  currency: string;
  min_interval_minutes: number;
  max_concurrent_jobs: number;
  jobs_per_hour: number;
  storage_bytes_cap: number;
  max_retention_days: number;
  sort_order: number;
};

export type Me = { plan: Plan };

export type UsageReport = {
  plan: Plan;
  storage: { used_bytes: number; cap_bytes: number };
  concurrent_jobs: { used: number; cap: number };
  jobs_this_hour: { used: number; cap: number };
  sources: { approved: number; needs_attention: number };
  items: number;
  observations: number;
  sandbox_memory: string;
};

export type JobEvent = { at: string; level: "info" | "warn" | "error"; message: string };

export type AppNotification = {
  id: string;
  kind: string;
  title: string;
  body: string;
  job_id: string | null;
  read_at: string | null;
  created_at: string;
};

export const api = {
  register: (email: string, password: string) =>
    request<{ id: string }>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),

  login: (email: string, password: string) =>
    request<{ token: string }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),

  startProbe: (url: string, description: string) =>
    request<{ id: string }>("/probes", {
      method: "POST",
      body: JSON.stringify({ url, description }),
    }),

  getProbe: (id: string) => request<Probe>(`/probes/${id}`),

  acceptProbe: (id: string) =>
    request<Connector>(`/probes/${id}/accept`, { method: "POST" }),

  listConnectors: () => request<Connector[]>("/connectors"),
  getConnector: (id: string) => request<ConnectorDetail>(`/connectors/${id}`),
  updateConnector: (
    id: string,
    settings: Partial<
      Pick<Connector, "run_every_minutes" | "retention_days" | "notify_on_finish" | "capture_images">
    >
  ) => request<Connector>(`/connectors/${id}`, { method: "PATCH", body: JSON.stringify(settings) }),
  forkConnector: (id: string) =>
    request<{ id: string; name: string }>(`/connectors/${id}/fork`, { method: "POST" }),
  saveConnectorConfig: (id: string, skill_md: string) =>
    request<{ status: string }>(`/connectors/${id}/config`, {
      method: "PUT",
      body: JSON.stringify({ skill_md }),
    }),
  scopeConnector: (id: string, req: string) =>
    request<{ status: string }>(`/connectors/${id}/scope`, {
      method: "POST",
      body: JSON.stringify({ request: req }),
    }),
  connectorImpact: (id: string) => request<ConnectorImpact>(`/connectors/${id}/impact`),
  deleteConnector: (id: string) =>
    request<{ deleted: string }>(`/connectors/${id}`, { method: "DELETE" }),
  me: () => request<Me>("/me"),
  jobs: () => request<JobRun[]>("/jobs"),
  usage: () => request<UsageReport>("/usage"),
  jobEvents: (id: string) => request<JobEvent[]>(`/jobs/${id}/events`),
  createJob: (connector_id: string) =>
    request<{ id: string; state: string }>("/jobs", {
      method: "POST",
      body: JSON.stringify({ connector_id }),
    }),
  changes: (days = 7, kind = "") =>
    request<Change[]>(`/changes?days=${days}${kind ? `&kind=${kind}` : ""}`),
  summary: (days = 7) => request<Summary>(`/changes/summary?days=${days}`),
  plans: () => request<Plan[]>("/plans"),
  changePlan: (code: string) =>
    request<{ plan: Plan }>("/plans/change", { method: "POST", body: JSON.stringify({ code }) }),
  notifications: () => request<AppNotification[]>("/notifications"),
  markNotificationsRead: () =>
    request<{ ok: boolean }>("/notifications/read", { method: "POST" }),

  submitConnector: (id: string) =>
    request<{ status: string }>(`/connectors/${id}/submit`, { method: "POST" }),

  listLibrary: () => request<LibraryConnector[]>("/library"),

  cloneFromLibrary: (id: string) =>
    request<Connector>(`/library/${id}/clone`, { method: "POST" }),
};

export type Item = {
  id: string;
  fields: Record<string, string>;
  image_url: string;
  palette: string[] | null;
  source_url: string;
  x: number;
  y: number;
  scale: number;
  rotation: number;
  z_index: number;
};

export type Board = { id: string; name: string; item_count?: number; created_at?: string };
export type BoardDetail = { id: string; name: string; items: Item[] };
export type LayoutItem = Pick<Item, "x" | "y" | "scale" | "rotation" | "z_index"> & { item_id: string };

export const boards = {
  listItems: () => request<Item[]>("/items"),
  list: () => request<Board[]>("/boards"),
  create: (name: string) =>
    request<Board>("/boards", { method: "POST", body: JSON.stringify({ name }) }),
  get: (id: string) => request<BoardDetail>(`/boards/${id}`),
  saveLayout: (id: string, items: LayoutItem[]) =>
    request<{ saved: number }>(`/boards/${id}/layout`, {
      method: "PUT",
      body: JSON.stringify({ items }),
    }),
  arrange: (id: string) => request<{ order: string[] }>(`/boards/${id}/arrange`),
  rename: (id: string, name: string) =>
    request<Board>(`/boards/${id}`, { method: "PATCH", body: JSON.stringify({ name }) }),
  remove: (id: string) => request<{ deleted: string }>(`/boards/${id}`, { method: "DELETE" }),
};
