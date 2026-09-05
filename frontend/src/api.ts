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
};
