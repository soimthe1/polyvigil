// Estate view helpers: every page that shows many databases groups them the same way
// (family -> kind -> instances) and combines numbers across instances the same way.
import type { Family, FleetNode, KindSpec, MetricSpec, NodeStatus } from "./api/types";
import { FAMILY_ORDER, STATUS_RANK } from "./components/fleet/visuals";

/** The SQL Server in-depth workspace (health, findings, queries) lives under its database. */
export const SQL_BASE = "/databases/sqlserver";

/** Where a database opens: SQL Server's workspace, otherwise its tab on the type page. */
export const instanceHref = (n: FleetNode) =>
  n.deep ? SQL_BASE : `/types/${n.family}/${n.kind}?db=${encodeURIComponent(n.name)}`;

export type Shown = NodeStatus;

export const statusOf = (n: FleetNode): Shown => (n.enabled === false ? "paused" : ((n.status ?? "pending") as Shown));

/** Worst first: down, critical, warning, pending, paused, ok. */
export const byWorst = (a: FleetNode, b: FleetNode) =>
  STATUS_RANK[statusOf(a)] - STATUS_RANK[statusOf(b)] || a.name.localeCompare(b.name);

export interface KindGroup {
  kind: string;
  spec?: KindSpec;
  nodes: FleetNode[];
}

export interface FamilyGroup {
  family: Family;
  nodes: FleetNode[];
  kinds: KindGroup[];
  counts: Record<Shown, number>;
  /** null when no database of this type is added yet. */
  worst: Shown | null;
  findings: { critical: number; warning: number };
}

const EMPTY_COUNTS = (): Record<Shown, number> => ({ ok: 0, warning: 0, critical: 0, down: 0, paused: 0, pending: 0 });

export function groupEstate(nodes: FleetNode[], specs: Record<string, KindSpec>, includeEmpty = false): FamilyGroup[] {
  // Known types in their fixed order, then any type the backend adds later (e.g. object storage),
  // so a new kind of database shows up without a frontend change. includeEmpty: also every type the
  // app supports with nothing added yet (the sidebar shows the product's full reach).
  const present = new Set<Family>(nodes.map((n) => n.family));
  if (includeEmpty) Object.values(specs).forEach((s) => present.add(s.family));
  const order = [...FAMILY_ORDER.filter((f) => present.has(f)), ...[...present].filter((f) => !FAMILY_ORDER.includes(f)).sort()];
  return order.map((family) => {
    const members = nodes.filter((n) => n.family === family).sort(byWorst);
    const kinds = [...new Set(members.map((n) => n.kind))].map((kind) => ({
      kind,
      spec: specs[kind],
      nodes: members.filter((n) => n.kind === kind),
    }));
    const counts = EMPTY_COUNTS();
    const findings = { critical: 0, warning: 0 };
    for (const n of members) {
      counts[statusOf(n)] += 1;
      findings.critical += n.findings?.critical ?? 0;
      findings.warning += n.findings?.warning ?? 0;
    }
    return { family, nodes: members, kinds, counts, worst: members.length ? statusOf(members[0]) : null, findings };
  });
}

export interface Combined {
  spec: MetricSpec;
  value: number;
  /** "total" adds the instances up; "worst" keeps the most worrying one. */
  how: "total" | "worst";
}

/** One number per headline metric across every instance of a kind. Sizes and rates add up;
 *  percentages, latencies and ratios keep the worst instance (by the metric's own direction). */
export function combine(group: KindGroup): Combined[] {
  const metrics = (group.spec?.metrics ?? []).filter((m) => m.primary && m.unit !== "text");
  const out: Combined[] = [];
  for (const m of metrics) {
    const values = group.nodes.map((n) => n.metrics[m.key]).filter((v): v is number => typeof v === "number");
    if (!values.length) continue;
    const additive = m.unit === "count" || m.unit === "bytes" || m.unit === "per_sec" || m.unit === "bytes_rate";
    const worstAbove = m.dir === "above";
    const value = additive ? values.reduce((a, b) => a + b, 0) : worstAbove ? Math.max(...values) : Math.min(...values);
    out.push({ spec: m, value, how: additive ? "total" : "worst" });
  }
  return out;
}

/** Headline metrics that this instance actually reports, topped up with other reported ones. */
export function shownMetrics(node: FleetNode, spec: KindSpec | undefined, max = 3): MetricSpec[] {
  const has = (m: MetricSpec) => node.metrics[m.key] !== null && node.metrics[m.key] !== undefined;
  const all = (spec?.metrics ?? []).filter((m) => m.key !== "latency_ms" && m.key !== "check_ms");
  const primary = all.filter((m) => m.primary && has(m));
  const rest = all.filter((m) => !m.primary && has(m) && m.group !== "about");
  return [...primary, ...rest].slice(0, max);
}
