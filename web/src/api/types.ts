export interface Snapshot {
  server_name: string;
  captured_at: string;
  data: {
    sys_info: { cpu_count?: number; physical_memory_kb?: number; sqlserver_start_time?: string; uptime_seconds?: number };
    counters: Record<string, number>;
    cpu_utilization?: { SQLProcessUtilization?: number; SystemIdle?: number; OtherProcessUtilization?: number };
    sessions: { running?: number; blocked?: number; total?: number };
    top_waits: { wait_type: string; delta_ms: number; window_seconds: number }[];
    db_sizes: { database_name: string; type_desc: string; size_mb: number }[];
    io_latency: unknown[];
    tempdb: { user_objects_mb?: number; internal_objects_mb?: number; version_store_mb?: number };
    ag_health: unknown[];
    disk_free: { volume_mount_point: string; total_gb: number; available_gb: number; pct_free: number }[];
  };
}

export type Severity = "critical" | "warning" | "info";
export type Category = "immediate" | "1_3_months" | "3_6_months" | "query_analysis";

export interface Finding {
  id: number;
  server_name: string;
  category: Category;
  severity: Severity;
  finding_key: string;
  title_en: string;
  title_ar: string;
  description_en: string;
  description_ar: string;
  recommendation_en: string;
  recommendation_ar: string;
  metric_value: number | null;
  metric_unit: string | null;
  raw_data: Record<string, unknown> | null;
  fix_sql: string | null;
  narrative_source: "template" | "llm";
  status: "open" | "resolved";
  detected_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  alerted_at: string | null;
  acknowledged_at: string | null;
  // --- fix verification / regression detection ---
  // baseline_metric_value: metric_value snapshotted once, when this finding
  // row was first created - a fixed reference point, unlike metric_value
  // itself which keeps moving on every refresh of an open finding.
  baseline_metric_value: number | null;
  // True when the most recent PRIOR finding sharing this finding_key had
  // already been resolved - i.e. this exact issue came back after it was
  // thought fixed. previous_resolution_at carries that prior resolution
  // timestamp forward for display.
  is_regression: boolean;
  previous_resolution_at: string | null;
}

export type FindingsSummary = Record<Category, Record<Severity, number> & { with_fix: number }>;

export interface UnacknowledgedAlerts {
  enabled: boolean;
  count: number;
  findings: Finding[];
}

export interface QuerySample {
  query_hash: string;
  database_name: string | null;
  sql_text: string;
  execution_count: number | null;
  avg_cpu_ms: number | null;
  avg_duration_ms: number | null;
  avg_logical_reads: number | null;
  // Cumulative CPU time (ms) since this plan was cached, NOT a per-cycle
  // delta - see api/routers/queries.py's _serialize_sample() and
  // engine/collectors/query_stats.py. A high-frequency cheap query can
  // outrank a rare slow one here; that's the point of surfacing it (server
  // load / capacity), not a replacement for avg_duration_ms (per-execution
  // pain).
  total_cpu_ms: number | null;
  captured_at: string | null;
}

// Simplified execution-plan operator graph - see engine/analyzers/
// plan_analysis.py's build_graph() and api/routers/queries.py's
// GET /api/queries/{query_hash}/plan. Always sourced from SQL Server's
// CACHED/COMPILED plan (sys.dm_exec_query_plan) - estimated_rows/
// estimated_cost are the optimizer's ESTIMATES, never actual runtime
// numbers from a live execution. source is always "cached_compiled_plan"
// today; kept as a string (not a literal union) so a future actual-plan
// source doesn't require a type change here.
export interface PlanGraphNode {
  node_id: string | null;
  parent_node_id: string | null;
  physical_op: string | null;
  logical_op: string | null;
  object_label: string | null;
  estimated_rows: number | null;
  estimated_cost: number | null;
}

export type QueryPlanUnavailableReason = "no_cached_plan" | "pending_analysis";

export interface QueryPlanResponse {
  available: boolean;
  reason: QueryPlanUnavailableReason | null;
  nodes: PlanGraphNode[];
  source: string | null;
  captured_at: string | null;
}

export interface Meta {
  server_name: string;
  server_type: string;
  default_language: "en" | "ar";
  available_languages: string[];
  llm_enabled: boolean;
  llm_provider: string | null;
  llm_model: string | null;
  llm_endpoint: string | null;
  llm_reachable: boolean;
  llm_status: "ok" | "model_missing" | "unreachable" | "disabled" | "assumed_ok";
  qdrant_enabled: boolean;
  qdrant_reachable: boolean;
  alerts_enabled: boolean;
  alerts_email_channel: boolean;
  alerts_in_app_channel: boolean;
  alerts_min_severity: "critical" | "warning" | "info";
  email_enabled: boolean;
  email_reachable: boolean;
  email_status: "ok" | "disabled" | string;
}

export interface HealthSummaryData {
  server_name: string;
  status: "healthy" | "warning" | "critical";
  summary_en: string;
  summary_ar: string;
  critical_count: number;
  warning_count: number;
  info_count: number;
  narrative_source: "template" | "llm";
  generated_at: string;
}

export interface WaitTypeExplanationEntry {
  explanation_en: string;
  explanation_ar: string;
  guidance_en: string;
  guidance_ar: string;
  source: "template" | "llm";
}
export type WaitTypeExplanations = Record<string, WaitTypeExplanationEntry>;

export interface FindingCorrelation {
  id: number;
  /** The database the group belongs to, or "estate" for a cause shared by several databases. */
  server_name?: string;
  rule_key: string;
  severity: "critical" | "warning" | "info";
  title_en: string;
  title_ar: string;
  narrative_en: string;
  narrative_ar: string;
  related_finding_ids: number[];
  narrative_source: "template" | "llm";
  generated_at: string;
}

export interface AskResponse {
  answer: string;
  source: "llm" | "unavailable";
  generated_at: string;
}

// Same response shape as AskResponse, but from a dedicated endpoint scoped
// to one query's own SQL/stats/findings (see POST /api/queries/{hash}/explain)
// rather than the whole server's current state - kept as its own type since
// the two are conceptually different questions, even though the wire shape
// happens to match today.
export type ExplainQueryResponse = AskResponse;

export interface Brand {
  name: string;
  name_ar: string;
  short_name: string;
  tagline: string;
  tagline_ar: string;
  theme_color: string;
  title: string;
  custom_logo: boolean;
  logo_light?: boolean;
  lockup?: boolean;
  lockup_light?: boolean;
  wordmark?: boolean;
  loader?: boolean;
  theme: boolean;
}

export interface AuthStatus {
  enabled: boolean;
  user: string | null;
  role?: "viewer" | "operator" | "admin" | null;
}

export interface AiSettingsInput {
  enabled: boolean;
  provider: "ollama" | "openai";
  base_url: string;
  model: string;
  suppress_thinking: boolean;
  timeout_seconds: number;
  api_key?: string | null;
}

export interface AiSettings extends AiSettingsInput {
  source: "console" | "config";
  api_key_set: boolean;
}

export interface AiTestResult {
  ok: boolean;
  models?: string[];
  error?: string | null;
}

// ---- Fleet (engine/telemetry/kinds.py, api/routers/nodes.py)
export type Bilingual = { en: string; ar: string };
export type NodeStatus = "ok" | "warning" | "critical" | "down" | "paused" | "pending";
export type Family =
  | "relational" | "document" | "keyvalue" | "search" | "timeseries" | "columnar" | "vector" | "graph" | "objectstorage";

export interface KindField {
  key: string;
  label: Bilingual;
  type: "text" | "number" | "bool" | "select";
  default: string | number | boolean | null;
  choices: { value: string; en: string; ar: string }[] | null;
  help: Bilingual;
}

export interface MetricSpec {
  key: string;
  label: Bilingual;
  unit: "pct" | "ms" | "s" | "bytes" | "bytes_rate" | "count" | "per_sec" | "ratio" | "text";
  hint: Bilingual;
  warn: number | null;
  crit: number | null;
  dir: "above" | "below";
  rec: Bilingual;
  primary: boolean;
  chart: boolean;
  group?: MetricGroup;
}

export interface KindSpec {
  kind: string;
  label: string;
  family: Family;
  inventory?: { label: Bilingual; columns: InventoryColumn[] };
  family_label: Bilingual;
  default_port: number;
  deep?: boolean;
  blurb: Bilingual;
  user_label: Bilingual | null;
  secret_label: Bilingual | null;
  fields: KindField[];
  metrics: MetricSpec[];
}

export interface FamilyInfo extends Bilingual {
  about_en: string;
  about_ar: string;
}

export type MetricGroup = "health" | "workload" | "resources" | "data" | "about";

export interface QueryAdvice {
  key: string;
  severity: "info" | "warning" | "critical";
  title: { en: string; ar: string };
  fix: { en: string; ar: string };
}

/** One query SHAPE (literals removed) from InfluxDB's query log, with deterministic DBA advice. */
export interface InfluxQuery {
  text: string;
  runs: number;
  avg_ms: number | null;
  max_ms: number | null;
  failed: number;
  memory_bytes: number | null;
  at: string | null;
  advice: QueryAdvice[];
  /** MongoDB: plan summary, documents read and returned (totals over runs), and the index to create. */
  plan?: string | null;
  examined?: number;
  returned?: number;
  index_cmd?: string | null;
  /** The last error text of a failing shape (ClickHouse). */
  error?: string | null;
}

export interface InventoryColumn {
  key: string;
  label: Bilingual;
  unit: MetricSpec["unit"];
}

export interface EstateEvent {
  at: string;
  database: string;
  type: "status" | "opened" | "resolved";
  from?: NodeStatus;
  to?: NodeStatus;
  severity?: Severity;
  title_en?: string;
  title_ar?: string;
}

export interface OutlookItem {
  database: string;
  id: number | null;
  kind_label: string;
  metric: string;
  label: Bilingual;
  unit: MetricSpec["unit"];
  current: number;
  limit: number | null;
  per_day: number;
  days_left: number | null;
}

export interface EstateResponse {
  hours: number;
  buckets: string[];
  heatmap: { database: string; id: number | null; cells: (NodeStatus | null)[] }[];
  events: EstateEvent[];
  outlook: OutlookItem[];
}

export interface KindsResponse {
  kinds: KindSpec[];
  families: Record<Family, FamilyInfo>;
  secrets_available: boolean;
}

export interface FleetNode {
  id: number | null;
  name: string;
  kind: string;
  kind_label: string;
  family: Family;
  host: string;
  port: number | null;
  username: string | null;
  has_password: boolean;
  options: Record<string, unknown>;
  enabled: boolean;
  interval_seconds: number;
  tags: string[];
  status: NodeStatus | null;
  error: string | null;
  last_checked_at: string | null;
  latency_ms: number | null;
  metrics: Record<string, number | string | null>;
  version: string | null;
  deep: boolean;
  source?: "console" | "config";
  updated_by?: string | null;
  findings?: { critical: number; warning: number; info: number };
  recent?: [string, NodeStatus, number | null][];
}

export interface FleetResponse {
  nodes: FleetNode[];
  summary: Record<NodeStatus, number>;
  generated_at: string;
}

export interface NodeDetail {
  node: FleetNode;
  series: Record<string, [string, number][]>;
  events: { at: string; status: NodeStatus }[];
  statuses: [string, NodeStatus][];
  availability_pct: number | null;
  samples: number;
  hours: number;
  findings: Finding[];
  assessment: { status: "healthy" | "warning" | "critical"; en: string; ar: string; source: string; generated_at: string | null } | null;
  info: { databases?: string[]; queries?: InfluxQuery[]; inventory?: Record<string, unknown>[]; [k: string]: unknown };
}

export interface NodeInput {
  name: string;
  kind: string;
  host: string;
  port: number | null;
  username: string | null;
  password: string | null;
  options: Record<string, unknown>;
  enabled: boolean;
  interval_seconds: number;
  tags: string[];
}

export interface NodeTestResult {
  status: NodeStatus;
  error: string | null;
  latency_ms: number | null;
  version: string;
  metrics: Record<string, number | string | null>;
  issues: { key: string; severity: string; title_en: string; title_ar: string }[];
  info: Record<string, unknown>;
}

export interface StateHistory {
  hours: number;
  bucket_seconds: number;
  series: Record<"batch_requests_per_sec" | "cpu_percent" | "blocked_sessions" | "fragmentation_avg_pct" | "tempdb_mb", [string, number][]>;
  disk_free_pct: Record<string, [string, number][]>;
  thresholds: Record<"cpu_percent" | "fragmentation_avg_pct" | "disk_free_pct", [number | null, number | null]>;
}

export type SysState = "ok" | "warning" | "down" | "off" | "pending";

export interface SystemCheck {
  key: string;
  label: string;
  role: string;
  state: SysState;
  detail: string | null;
  version: string | null;
  ms: number;
}

export interface SystemJob {
  job: string;
  what: string;
  every_s: number | null;
  state: SysState;
  last_run: string | null;
  duration_ms: number | null;
  error: string | null;
  runs: number;
  failures: number;
  last_ok: string | null;
}

export interface SystemHealth {
  checked_at: string;
  app_env: string;
  checks: SystemCheck[];
  jobs: SystemJob[];
  data: Record<string, number>;
  summary: { ok: number; total: number; jobs_failing: number; jobs_late: number };
}

export interface AiProfileStatus {
  name: string;
  provider: string;
  base_url: string | null;
  model: string | null;
  enabled: boolean;
  key_set: boolean;
  timeout_s: number | null;
  state: SysState;
  model_available: boolean | null;
  error: string | null;
  ms: number | null;
  purpose: string;
  system: Record<string, unknown> | null;
}

export interface SystemFlow {
  generated_at: string;
  stages: { id: string; lane: "source" | "collect" | "analyze" | "store" | "output"; sub: string | null; state: SysState; metric: string; n: number | null }[];
  edges: { from: string; to: string; active: boolean }[];
}

export interface AppUser {
  username: string;
  display_name: string | null;
  role: "viewer" | "operator" | "admin";
  added_by: string | null;
  created_at: string | null;
  last_login_at: string | null;
  fixed: boolean;
}

/** The estate report (shared/report.py). */
export interface EstateReport {
  generated_at: string;
  days: number;
  start: string;
  end: string;
  totals: { databases: number; ok: number; warning: number; critical: number; down: number; paused: number; pending: number };
  findings: { opened: number; resolved: number; open_critical: number; open_warning: number; with_fix: number };
  by_area: Record<string, number>;
  backups: { ok: number; attention: number };
  databases: { name: string; kind: string; status: string; critical: number; warning: number; backup: "ok" | "attention";
    backup_issues: { en: string; ar: string }[] }[];
  top: { database: string; severity: string; title_en: string; title_ar: string; area: string; has_fix: boolean; since: string | null }[];
  forecasts: { database: string; severity: string; title_en: string; title_ar: string }[];
}

/** One audit-log row (api/audit.py): who changed what. */
export interface AuditEntry {
  id: number;
  at: string | null;
  user: string;
  role: "viewer" | "operator" | "admin" | null;
  action: string;
  target: string | null;
  status: number | null;
  ip: string | null;
  path: string | null;
  method: string | null;
}

export interface UsersResponse {
  users: AppUser[];
  me: string | null;
  my_role: string;
  auth_enabled: boolean;
  roles: string[];
  everyone_admin: boolean;
}
