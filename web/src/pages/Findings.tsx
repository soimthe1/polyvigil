import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Search, Wrench } from "lucide-react";

import { api } from "../api/client";
import type { Family, Finding, FleetNode, KindsResponse, Severity } from "../api/types";
import { StatusDot } from "../components/estate/TypeLane";
import { FindingCard } from "../components/FindingCard";
import { CorrelationInsights } from "../components/CorrelationInsights";
import { nodeHref } from "../components/fleet/Constellation";
import { EngineIcon, FAMILY_ORDER, FamilyGlyph } from "../components/fleet/visuals";
import { statusOf } from "../estate";
import { useI18n } from "../i18n/I18nContext";
import { Loading } from "../components/Loading";

// Every open issue across the estate, whatever raised it: the SQL Server analysis (with its
// planning horizons) and each database's health checks. Narrowed by type -> database on the
// side; listed grouped by database, worst first.
const HORIZONS = ["all", "now", "1_3_months", "3_6_months", "query_analysis"] as const;
type Horizon = (typeof HORIZONS)[number];
const SEVERITIES: Severity[] = ["critical", "warning", "info"];
const RANK = { critical: 0, warning: 1, info: 2 } as const;

const horizonOf = (f: Finding): Horizon => {
  const h = (f.raw_data as { horizon?: string } | null)?.horizon; // database checks carry their own horizon
  if (h && (HORIZONS as readonly string[]).includes(h)) return h as Horizon;
  return f.category === "immediate" || ["node", "node_intel"].includes(f.category as string) ? "now" : (f.category as Horizon);
};

export function Findings() {
  const { t, lang } = useI18n();
  const [params, setParams] = useSearchParams();
  const [findings, setFindings] = useState<Finding[] | null>(null);
  const [nodes, setNodes] = useState<FleetNode[]>([]);
  const [kinds, setKinds] = useState<KindsResponse | null>(null);
  const [severity, setSeverity] = useState<Severity | "">("");
  const [horizon, setHorizon] = useState<Horizon>("all");
  const [fixesOnly, setFixesOnly] = useState(false);
  const [query, setQuery] = useState("");
  const type = (params.get("type") ?? "") as Family | "";
  const dbName = params.get("db") ?? "";

  useEffect(() => {
    api.getFindings({ scope: "all", status: "open" }).then(setFindings, () => setFindings([]));
    api.getFleet().then((f) => setNodes(f.nodes), () => {});
    api.getKinds().then(setKinds, () => {});
  }, []);

  const nodeOf = useMemo(() => Object.fromEntries(nodes.map((n) => [n.name, n])), [nodes]);
  const familyOf = (f: Finding): Family | undefined => nodeOf[f.server_name]?.family;
  const all = findings ?? [];

  // Facet counts use every other filter except the facet itself, so the numbers always add up.
  const base = all.filter(
    (f) =>
      (!severity || f.severity === severity) &&
      (horizon === "all" || horizonOf(f) === horizon) &&
      (!fixesOnly || !!f.fix_sql) &&
      (!query || `${f.title_en} ${f.title_ar} ${f.finding_key}`.toLowerCase().includes(query.toLowerCase())),
  );
  const shown = base.filter((f) => (!type || familyOf(f) === type) && (!dbName || f.server_name === dbName));
  const byDb = useMemo(() => {
    const m = new Map<string, Finding[]>();
    for (const f of [...shown].sort((a, b) => RANK[a.severity] - RANK[b.severity])) {
      m.set(f.server_name, [...(m.get(f.server_name) ?? []), f]);
    }
    return [...m.entries()].sort(
      (a, b) => RANK[a[1][0].severity] - RANK[b[1][0].severity] || b[1].length - a[1].length,
    );
  }, [shown]);

  function pick(next: { type?: string; db?: string }) {
    const p: Record<string, string> = {};
    if (next.type) p.type = next.type;
    if (next.db) p.db = next.db;
    setParams(p);
  }

  function resolved(id: number) {
    setFindings((prev) => prev?.filter((f) => f.id !== id) ?? prev);
  }

  const families = FAMILY_ORDER.filter((fam) => nodes.some((n) => n.family === fam));
  const facetBtn = (on: boolean) =>
    `flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-start text-sm transition-colors ${
      on ? "bg-accentDim text-text font-medium" : "text-muted hover:bg-surface2 hover:text-text"
    }`;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-text">{t("findingsAll.title")}</h1>
        <p className="mt-0.5 text-sm text-muted">{t("findingsAll.subtitle")}</p>
      </div>

      <CorrelationInsights scope="all" />

      <div className="grid gap-5 lg:grid-cols-[240px_minmax(0,1fr)]">
        <nav aria-label={t("findingsAll.byDatabase")} className="h-fit space-y-1 rounded-xl border border-border bg-surface p-2 lg:sticky lg:top-0">
          <button type="button" className={facetBtn(!type && !dbName)} onClick={() => pick({})}>
            <span>{t("findingsAll.everything")}</span>
            <span className="font-data text-xs">{base.length}</span>
          </button>
          {families.map((fam) => {
            const famCount = base.filter((f) => familyOf(f) === fam).length;
            const members = nodes.filter((n) => n.family === fam);
            return (
              <div key={fam} className="pt-1">
                <button type="button" className={facetBtn(type === fam && !dbName)} onClick={() => pick({ type: fam })}>
                  <span className="flex items-center gap-2">
                    <FamilyGlyph family={fam} size={20} />
                    {kinds?.families[fam]?.[lang] ?? fam}
                  </span>
                  <span className="font-data text-xs">{famCount}</span>
                </button>
                <ul className="ms-4 border-s border-border ps-2">
                  {members.map((n) => {
                    const c = base.filter((f) => f.server_name === n.name).length;
                    return (
                      <li key={n.name}>
                        <button type="button" className={facetBtn(dbName === n.name)} onClick={() => pick({ type: fam, db: n.name })}>
                          <span className="flex min-w-0 items-center gap-2">
                            <StatusDot status={statusOf(n)} size={11} />
                            <EngineIcon kind={n.kind} family={n.family} size={14} />
                            <span dir="auto" className="truncate">{n.name}</span>
                          </span>
                          <span className="font-data text-xs">{c}</span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            );
          })}
        </nav>

        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <div role="radiogroup" aria-label={t("findingsAll.horizon")} className="flex flex-wrap rounded-lg border border-border bg-surface p-1">
              {HORIZONS.map((h) => (
                <button
                  key={h}
                  type="button"
                  role="radio"
                  aria-checked={horizon === h}
                  onClick={() => setHorizon(h)}
                  className={`min-h-[30px] rounded-md px-3 text-xs font-medium ${horizon === h ? "bg-surface2 text-text" : "text-muted hover:text-text"}`}
                >
                  {t(`findingsAll.h.${h}`)}
                </button>
              ))}
            </div>
            <select
              value={severity}
              onChange={(e) => setSeverity(e.target.value as Severity | "")}
              aria-label={t("findingsAll.severity")}
              className="h-10 rounded-lg border border-border bg-surface px-3 text-sm text-text"
            >
              <option value="">{t("findingsAll.anySeverity")}</option>
              {SEVERITIES.map((s) => (
                <option key={s} value={s}>{t(`severity.${s}`)}</option>
              ))}
            </select>
            <button
              type="button"
              aria-pressed={fixesOnly}
              onClick={() => setFixesOnly((v) => !v)}
              className={`inline-flex h-10 items-center gap-1.5 rounded-lg border px-3 text-sm ${fixesOnly ? "border-accent text-accent" : "border-border text-muted hover:text-text"}`}
            >
              <Wrench size={14} /> {t("findingsAll.withFix")}
            </button>
            <label className="relative ms-auto min-w-[200px] flex-1 sm:max-w-xs">
              <span className="sr-only">{t("findingsAll.search")}</span>
              <Search size={15} className="pointer-events-none absolute start-3 top-1/2 -translate-y-1/2 text-muted" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t("findingsAll.search")}
                className="h-10 w-full rounded-lg border border-border bg-surface ps-9 pe-3 text-sm text-text"
              />
            </label>
          </div>

          {findings === null ? (
            <Loading />
          ) : byDb.length === 0 ? (
            <p className="rounded-xl border border-border bg-surface p-6 text-center text-sm text-muted">{t("findingsAll.none")}</p>
          ) : (
            byDb.map(([name, list]) => {
              const n = nodeOf[name];
              return (
                <section key={name} aria-label={name} className="space-y-3">
                  <header className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border pb-2">
                    {n && <StatusDot status={statusOf(n)} />}
                    {n && <EngineIcon kind={n.kind} family={n.family} size={16} className="text-muted" />}
                    <h2 dir="auto" className="text-sm font-semibold text-text">{name}</h2>
                    {n && <span className="text-xs text-muted">{n.kind_label}{n.version ? ` ${n.version}` : ""}</span>}
                    <span className="text-xs text-muted">· {t("findingsAll.count").replace("{n}", String(list.length))}</span>
                    {n && (
                      <Link to={nodeHref(n)} className="ms-auto text-xs font-medium text-accent hover:underline">
                        {t("findingsAll.openDatabase")}
                      </Link>
                    )}
                  </header>
                  {list.slice(0, 50).map((f) => (
                    <FindingCard key={f.id} finding={f} onResolved={resolved} />
                  ))}
                  {list.length > 50 && (
                    <p className="text-xs text-muted">{t("findingsAll.capped").replace("{n}", String(list.length - 50))}</p>
                  )}
                </section>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
