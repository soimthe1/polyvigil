import type {
  AiProfileStatus,
  AuditEntry,
  EstateReport,
  AppUser,
  EstateResponse,
  SystemFlow,
  SystemHealth,
  UsersResponse,
  FleetNode,
  FleetResponse,
  KindsResponse,
  NodeDetail,
  NodeInput,
  NodeTestResult,
  AiSettings,
  AiSettingsInput,
  AiTestResult,
  AskResponse,
  AuthStatus,
  Brand,
  ExplainQueryResponse,
  Finding,
  FindingCorrelation,
  FindingsSummary,
  HealthSummaryData,
  Meta,
  QueryPlanResponse,
  QuerySample,
  Snapshot,
  StateHistory,
  UnacknowledgedAlerts,
  WaitTypeExplanations,
} from "./types";

const BASE = "/api";
// The session is an HttpOnly cookie set by /api/auth/login: script never sees the token, so an
// injected script cannot steal it. Every call goes through here; on 401 the app shows the sign-in
// page (App.tsx listens for "polyvigil-signin-required").
async function authFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const resp = await fetch(input, { ...init, credentials: "same-origin" });
  if (resp.status === 401 && !input.startsWith(`${BASE}/auth/`)) {
    window.dispatchEvent(new Event("polyvigil-signin-required"));
  }
  return resp;
}

async function sendJson<T>(method: string, path: string, body?: unknown): Promise<T> {
  const resp = await authFetch(`${BASE}${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!resp.ok) {
    let detail = `${resp.status}`;
    try {
      detail = (await resp.json()).detail ?? detail;
    } catch {
      // not JSON
    }
    throw new Error(String(detail));
  }
  return resp.json() as Promise<T>;
}

async function getJson<T>(path: string): Promise<T> {
  const resp = await authFetch(`${BASE}${path}`);
  if (!resp.ok) {
    throw new Error(`${path} failed: ${resp.status}`);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  getKinds: () => getJson<KindsResponse>("/nodes/kinds"),
  getFleet: () => getJson<FleetResponse>("/fleet"),
  getEstate: (hours = 24) => getJson<EstateResponse>(`/estate?hours=${hours}`),
  getSystemHealth: () => getJson<SystemHealth>("/system/health"),
  getSystemAi: () => getJson<{ profiles: AiProfileStatus[]; fallback_to_template: boolean }>("/system/ai"),
  getSystemFlow: () => getJson<SystemFlow>("/system/flow"),
  getUsers: () => getJson<UsersResponse>("/admin/users"),
  getReport: (days = 7) => getJson<EstateReport>(`/report?days=${days}`),
  getAudit: () => getJson<{ entries: AuditEntry[] }>("/admin/audit?limit=500"),
  addUser: (u: { username: string; role: string; display_name?: string }) => sendJson<AppUser>("POST", "/admin/users", u),
  setUserRole: (username: string, role: string) => sendJson<AppUser>("PATCH", `/admin/users/${encodeURIComponent(username)}`, { role }),
  removeUser: (username: string) => sendJson<{ removed: string }>("DELETE", `/admin/users/${encodeURIComponent(username)}`),
  getNode: (id: number, hours = 6) => getJson<NodeDetail>(`/nodes/${id}?hours=${hours}`),
  testNode: (n: NodeInput & { node_id?: number | null }) => sendJson<NodeTestResult>("POST", "/nodes/test", n),
  createNode: (n: NodeInput) => sendJson<FleetNode>("POST", "/nodes", n),
  updateNode: (id: number, n: NodeInput) => sendJson<FleetNode>("PUT", `/nodes/${id}`, n),
  deleteNode: (id: number) => sendJson<{ deleted: number }>("DELETE", `/nodes/${id}`),
  checkNodeNow: (id: number) => sendJson<{ queued: number }>("POST", `/nodes/${id}/check-now`),
  pauseNode: (id: number, enabled: boolean) => sendJson<{ enabled: boolean }>("POST", `/nodes/${id}/pause`, { enabled }),
  getBrand: () => getJson<Brand>("/brand"),
  authStatus: () => getJson<AuthStatus>("/auth/status"),
  login: (username: string, password: string) =>
    sendJson<{ user: string }>("POST", "/auth/login", { username, password }),
  logout: () => sendJson<{ ok: boolean }>("POST", "/auth/logout"),
  getAiSettings: () => getJson<AiSettings>("/settings/ai"),
  saveAiSettings: (s: AiSettingsInput) => sendJson<AiSettings>("PUT", "/settings/ai", s),
  resetAiSettings: () => sendJson<AiSettings>("DELETE", "/settings/ai"),
  testAiSettings: (s: AiSettingsInput) => sendJson<AiTestResult>("POST", "/settings/ai/test", s),
  getState: () => getJson<Snapshot>("/state"),
  getStateHistory: (hours = 6) => getJson<StateHistory>(`/state/history?hours=${hours}`),
  getMeta: () => getJson<Meta>("/meta"),
  getFindings: (params: { category?: string; severity?: string; status?: string; scope?: "all"; server?: string } = {}) => {
    const qs = new URLSearchParams(params as Record<string, string>).toString();
    return getJson<Finding[]>(`/findings${qs ? `?${qs}` : ""}`);
  },
  getFindingsSummary: () => getJson<FindingsSummary>("/findings/summary"),
  resolveFinding: async (id: number) => {
    const resp = await authFetch(`${BASE}/findings/${id}/resolve`, { method: "POST" });
    if (!resp.ok) throw new Error(`resolve failed: ${resp.status}`);
    return resp.json() as Promise<Finding>;
  },
  getQueries: (limit = 50) => getJson<QuerySample[]>(`/queries?limit=${limit}`),
  getQueryPlan: (queryHash: string) => getJson<QueryPlanResponse>(`/queries/${encodeURIComponent(queryHash)}/plan`),
  getHealthSummary: () => getJson<HealthSummaryData>("/health-summary"),
  explainWaitTypes: async (waitTypes: string[]) => {
    const resp = await authFetch(`${BASE}/wait-types/explain`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ wait_types: waitTypes }),
    });
    if (!resp.ok) throw new Error(`explain failed: ${resp.status}`);
    return resp.json() as Promise<WaitTypeExplanations>;
  },
  getCorrelations: (params: { server?: string; scope?: "all" } = {}) => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][]).toString();
    return getJson<FindingCorrelation[]>(`/correlations${q ? `?${q}` : ""}`);
  },
  getUnacknowledgedAlerts: () => getJson<UnacknowledgedAlerts>("/findings/unacknowledged-alerts"),
  acknowledgeFinding: async (id: number) => {
    const resp = await authFetch(`${BASE}/findings/${id}/acknowledge`, { method: "POST" });
    if (!resp.ok) throw new Error(`acknowledge failed: ${resp.status}`);
    return resp.json() as Promise<Finding>;
  },
  acknowledgeAllAlerts: async () => {
    const resp = await authFetch(`${BASE}/findings/acknowledge-all`, { method: "POST" });
    if (!resp.ok) throw new Error(`acknowledge-all failed: ${resp.status}`);
    return resp.json() as Promise<{ acknowledged: number }>;
  },
  ask: async (question: string, lang: string) => {
    const resp = await authFetch(`${BASE}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, lang }),
    });
    if (!resp.ok) throw new Error(`ask failed: ${resp.status}`);
    return resp.json() as Promise<AskResponse>;
  },
  explainQuery: async (queryHash: string, lang: string) => {
    const resp = await authFetch(`${BASE}/queries/${encodeURIComponent(queryHash)}/explain`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang }),
    });
    if (!resp.ok) throw new Error(`explain failed: ${resp.status}`);
    return resp.json() as Promise<ExplainQueryResponse>;
  },
};
