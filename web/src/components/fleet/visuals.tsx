import type { LucideIcon } from "lucide-react";
import {
  Activity,
  Box,
  CircleCheck,
  CirclePause,
  CircleX,
  Clock,
  Columns3,
  Database,
  FileJson,
  KeyRound,
  Network,
  Orbit,
  ScanSearch,
  TriangleAlert,
} from "lucide-react";

import {
  siClickhouse, siElasticsearch, siInfluxdb, siMinio, siMongodb, siMysql, siNeo4j, siPostgresql, siQdrant, siRedis,
} from "simple-icons";

import type { Family, NodeStatus } from "../../api/types";
import { MEMGRAPH_PATH, SQLSERVER_PATH } from "./engineLogos";

export const FAMILY_ORDER: Family[] = [
  "relational", "document", "keyvalue", "search", "timeseries", "columnar", "vector", "graph", "objectstorage",
];

export const FAMILY_ICON: Record<Family, LucideIcon> = {
  relational: Database,
  document: FileJson,
  keyvalue: KeyRound,
  search: ScanSearch,
  timeseries: Activity,
  columnar: Columns3,
  vector: Orbit,
  graph: Network,
  objectstorage: Box,
};

export const familyColor = (f: Family) => `var(--fam-${f}, var(--accent))`;

// Product logo per engine (kind keys of engine/telemetry/kinds.py). Adding a kind to
// EngineKind without a logo is a type error; an unknown kind from the backend falls back
// to its family icon at runtime.
export type EngineKind =
  | "sqlserver" | "mysql" | "postgres" | "mongodb" | "redis" | "elasticsearch" | "clickhouse" | "influxdb" | "qdrant" | "neo4j" | "memgraph" | "minio";

export type EngineLogo = { path: string; viewBox?: string; hex: string };

// Each product's own brand colour, lifted toward white in the dark theme (--logo-lift) so dark
// brand colours (Elasticsearch, MySQL) stay readable on near-black.
export const logoColor = (hex: string) => `color-mix(in srgb, #${hex}, white var(--logo-lift, 0%))`;

export const ENGINE_LOGO: Record<EngineKind, EngineLogo> = {
  sqlserver: { path: SQLSERVER_PATH, hex: "CC2927" },
  mysql: { path: siMysql.path, hex: siMysql.hex, viewBox: "14 3.7 10.1 9.55" },  // the dolphin only: the wordmark is unreadable at icon size
  postgres: { path: siPostgresql.path, hex: siPostgresql.hex },
  mongodb: { path: siMongodb.path, hex: siMongodb.hex },
  redis: { path: siRedis.path, hex: siRedis.hex },
  elasticsearch: { path: siElasticsearch.path, hex: siElasticsearch.hex },
  clickhouse: { path: siClickhouse.path, hex: siClickhouse.hex },
  influxdb: { path: siInfluxdb.path, hex: siInfluxdb.hex },
  qdrant: { path: siQdrant.path, hex: siQdrant.hex },
  neo4j: { path: siNeo4j.path, hex: siNeo4j.hex },
  memgraph: { path: MEMGRAPH_PATH, viewBox: "0 -4 32 32", hex: "FB6E00" },
  minio: { path: siMinio.path, hex: siMinio.hex },
};

// In the product's brand colour (owner's call: recognisable at a glance). `mono` draws it in
// currentColor instead, for places where a colour would clash (logos on a solid status tile).
export function EngineIcon({ kind, family, size = 16, className, mono = false }: { kind: string; family?: Family; size?: number; className?: string; mono?: boolean }) {
  const logo = (ENGINE_LOGO as Record<string, EngineLogo | undefined>)[kind];
  if (!logo) {
    const Icon = (family && FAMILY_ICON[family]) || Database;
    return <Icon size={size} strokeWidth={2} className={className} aria-hidden="true" />;
  }
  return (
    <svg viewBox={logo.viewBox ?? "0 0 24 24"} width={size} height={size} fill={mono ? "currentColor" : logoColor(logo.hex)} className={`shrink-0 ${className ?? ""}`} aria-hidden="true" focusable="false">
      <path d={logo.path} />
    </svg>
  );
}

// Identity tile: tinted square with the engine logo when `kind` is given, else the family
// glyph. Decorative next to the node name, so hidden from assistive tech.
export function FamilyGlyph({ family, kind, size = 36 }: { family: Family; kind?: string; size?: number }) {
  const Icon = FAMILY_ICON[family] ?? Database;
  const color = familyColor(family);
  return (
    <span
      aria-hidden="true"
      className="relative flex shrink-0 items-center justify-center rounded-lg"
      style={{
        width: size,
        height: size,
        color,
        background: `color-mix(in srgb, ${color} 14%, transparent)`,
        boxShadow: `inset 0 0 0 1px color-mix(in srgb, ${color} 35%, transparent)`,
      }}
    >
      {kind ? <EngineIcon kind={kind} family={family} size={Math.round(size * 0.6)} className="text-text" /> : <Icon size={Math.round(size * 0.5)} strokeWidth={2} />}
    </span>
  );
}

export type Shown = NodeStatus;

export const STATUS_TOKEN: Record<Shown, string> = {
  ok: "var(--ok)",
  warning: "var(--warning)",
  critical: "var(--critical)",
  down: "var(--down)",
  paused: "var(--paused)",
  pending: "var(--text-muted)",
};

const STATUS_ICON: Record<Shown, LucideIcon> = {
  ok: CircleCheck,
  warning: TriangleAlert,
  critical: TriangleAlert,
  down: CircleX,
  paused: CirclePause,
  pending: Clock,
};

export const STATUS_RANK: Record<Shown, number> = { down: 0, critical: 1, warning: 2, pending: 3, paused: 4, ok: 5 };

// Status pill: icon + word + colour, never colour alone.
export function StatusPill({ status, label, size = "md" }: { status: Shown; label: string; size?: "sm" | "md" }) {
  const Icon = STATUS_ICON[status];
  const color = STATUS_TOKEN[status];
  return (
    <span
      className={`status-pill inline-flex items-center gap-1.5 rounded-full font-semibold ${
        size === "sm" ? "px-2 py-0.5 text-[12px]" : "px-2.5 py-1 text-xs"
      }`}
      style={{ color, background: `color-mix(in srgb, ${color} 13%, transparent)` }}
    >
      <Icon size={size === "sm" ? 12 : 14} strokeWidth={2.25} aria-hidden="true" />
      {label}
    </span>
  );
}

// The star used in the constellation and the legend: the shape carries the status.
export function StarShape({ status, r = 7 }: { status: Shown; r?: number }) {
  const color = STATUS_TOKEN[status];
  if (status === "warning") {
    return <path d={`M0 ${-r * 1.25} L${r * 1.25} 0 L0 ${r * 1.25} L${-r * 1.25} 0 Z`} fill={color} />;
  }
  if (status === "critical") {
    const h = r * 1.35;
    return <path d={`M0 ${-h} L${h} ${h * 0.8} L${-h} ${h * 0.8} Z`} fill={color} />;
  }
  if (status === "down") {
    return (
      <g stroke={color} strokeWidth={2.2} strokeLinecap="round">
        <circle r={r} fill="var(--surface)" />
        <path d={`M${-r * 0.5} ${-r * 0.5} L${r * 0.5} ${r * 0.5} M${r * 0.5} ${-r * 0.5} L${-r * 0.5} ${r * 0.5}`} />
      </g>
    );
  }
  if (status === "paused" || status === "pending") {
    return <circle r={r * 0.8} fill="var(--surface)" stroke={color} strokeWidth={1.8} strokeDasharray="2 2" />;
  }
  return <circle r={r * 0.8} fill={color} />;
}
