import { useEffect, useMemo, useState } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { EstateResponse, Family, FleetNode, KindSpec } from "../api/types";
import { EventFeed } from "../components/estate/EventFeed";
import { useFleet } from "../components/estate/FleetContext";
import { Heatmap } from "../components/estate/Heatmap";
import { Outlook } from "../components/estate/Outlook";
import { HealthBar, StatusDot } from "../components/estate/TypeLane";
import { ago, formatMetric, metricLevel } from "../components/fleet/format";
import { EngineIcon, FamilyGlyph, STATUS_TOKEN, StatusPill } from "../components/fleet/visuals";
import { SQL_BASE, combine, groupEstate, instanceHref, statusOf } from "../estate";
import { useI18n } from "../i18n/I18nContext";
import { NodeDetail } from "./NodeDetail";
import { Loading } from "../components/Loading";

// One database type on one page. /types/graph: the whole type (health, every instance side by side,
// its last 24 h, what changed, capacity). /types/graph/memgraph: that engine, one tab per instance.

function CompareTable({ spec, nodes }: { spec?: KindSpec; nodes: FleetNode[] }) {
  const { t, lang } = useI18n();
  const metrics = (spec?.metrics ?? []).filter((m) => (m.primary || m.key === "latency_ms") && m.unit !== "text");
  return (
    <div className="scroll-thin overflow-x-auto">
      <table className="w-full text-[13px]">
        <thead>
          <tr className="border-b border-border text-muted">
            <th scope="col" className="px-3 py-2 text-start font-medium">{t("typeDash.database")}</th>
            <th scope="col" className="px-3 py-2 text-start font-medium">{t("typeDash.state")}</th>
            {metrics.map((m) => (
              <th key={m.key} scope="col" className="whitespace-nowrap px-3 py-2 text-end font-medium">{m.label[lang]}</th>
            ))}
            <th scope="col" className="px-3 py-2 text-end font-medium">{t("typeDash.issues")}</th>
            <th scope="col" className="px-3 py-2 text-end font-medium">{t("fleet.lastCheck")}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {nodes.map((n) => {
            const s = statusOf(n);
            const f = n.findings ?? { critical: 0, warning: 0, info: 0 };
            return (
              <tr key={n.name} className="hover:bg-surface2/60">
                <th scope="row" className="px-3 py-2 text-start font-normal">
                  <Link to={instanceHref(n)} className="font-medium text-text hover:text-accent" dir="auto">{n.name}</Link>
                  <span dir="ltr" className="block font-data text-[12px] text-muted">
                    {n.version ? `v${n.version} · ` : ""}{n.host}{n.port ? `:${n.port}` : ""}
                  </span>
                </th>
                <td className="px-3 py-2"><StatusPill status={s} label={t(`fleet.status.${s}`)} size="sm" /></td>
                {metrics.map((m) => {
                  const v = formatMetric(n.metrics[m.key], m.unit, lang);
                  const level = metricLevel(m, n.metrics[m.key]);
                  return (
                    <td key={m.key} dir="ltr" className="px-3 py-2 text-end font-data tabular-nums"
                      style={{ color: level === "warning" || level === "critical" ? STATUS_TOKEN[level] : "var(--text)" }}>
                      {v.value}<span className="ms-0.5 text-[11px] text-muted">{v.unit}</span>
                    </td>
                  );
                })}
                <td className="px-3 py-2 text-end text-xs">
                  {f.critical > 0 && <span className="text-critical">{f.critical} </span>}
                  {f.warning > 0 && <span className="text-warning">{f.warning}</span>}
                  {!f.critical && !f.warning && <span className="text-muted">—</span>}
                </td>
                <td className="whitespace-nowrap px-3 py-2 text-end text-xs text-muted">{n.deep ? t("fleet.deep") : ago(n.last_checked_at, lang)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Panel({ title, hint, children, action }: { title: React.ReactNode; hint?: string; children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-border bg-surface">
      <header className="flex items-baseline justify-between gap-3 border-b border-border px-4 py-3">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-text">{title}</h2>
          {hint && <p className="text-[12px] text-muted">{hint}</p>}
        </div>
        {action}
      </header>
      <div className="p-3">{children}</div>
    </section>
  );
}

export function TypeDashboard() {
  const { family, kind } = useParams() as { family: Family; kind?: string };
  const [params, setParams] = useSearchParams();
  const { t, lang } = useI18n();
  const { nodes, kinds, specs, role } = useFleet();
  const [estate, setEstate] = useState<EstateResponse | null>(null);

  useEffect(() => {
    api.getEstate(24).then(setEstate, () => {});
  }, [family]);

  const group = useMemo(() => groupEstate(nodes ?? [], specs).find((g) => g.family === family), [nodes, specs, family]);
  const info = kinds?.families[family];

  if (!nodes) return <Loading />;
  if (kind === "sqlserver") return <Navigate to={SQL_BASE} replace />;
  if (!group) {
    // Supported but nothing added yet: say what this type is, which engines it covers, one click to add.
    const engines = Object.values(specs).filter((s) => s.family === family);
    const typeName = info?.[lang] ?? family;
    return (
      <section className="rounded-xl border border-border bg-surface p-8 text-center">
        <div className="flex justify-center"><FamilyGlyph family={family} size={48} /></div>
        <h1 className="mt-4 text-lg font-semibold text-text">{t("typeDash.emptyTitle").replace("{type}", typeName)}</h1>
        {info && <p className="mx-auto mt-2 max-w-xl text-sm text-muted">{lang === "ar" ? info.about_ar : info.about_en}</p>}
        {engines.length > 0 && role === "admin" && (
          <>
            <p className="mt-6 text-xs font-medium text-muted">{t("typeDash.emptyEngines")}</p>
            <ul className="mt-2 flex flex-wrap justify-center gap-2">
              {engines.map((s) => (
                <li key={s.kind}>
                  <Link to={`/databases?add=${s.kind}`}
                    className="inline-flex min-h-[40px] items-center gap-2 rounded-lg border border-border bg-surface2 px-4 py-2 text-sm font-semibold text-text hover:border-accent">
                    <EngineIcon kind={s.kind} family={s.family} size={18} className="text-accent" />
                    {t("typeDash.addEngine").replace("{engine}", s.label)}
                  </Link>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
    );
  }

  const names = group.nodes.map((n) => n.name);
  const header = (
    <header className="rounded-xl border border-border bg-surface p-5" style={{ borderInlineStart: `4px solid var(--fam-${family})` }}>
      <div className="flex flex-wrap items-start gap-4">
        <FamilyGlyph family={family} kind={kind} size={44} />
        <div className="min-w-0 flex-1">
          <nav aria-label={t("typeDash.breadcrumb")} className="text-xs text-muted">
            <Link to={`/types/${family}`} className="hover:text-text">{info?.[lang] ?? family}</Link>
            {kind && <> / <span className="text-text">{specs[kind]?.label ?? kind}</span></>}
          </nav>
          <h1 className="mt-0.5 text-xl font-semibold text-text">{kind ? specs[kind]?.label ?? kind : info?.[lang] ?? family}</h1>
          {info && <p className="mt-1 text-sm text-muted">{lang === "ar" ? info.about_ar : info.about_en}</p>}
        </div>
        <dl className="flex gap-2">
          {(["critical", "warning", "ok"] as const).map((s) => (
            <div key={s} className="rounded-lg bg-surface2 px-3 py-1.5 text-center">
              <dt className="text-[11px] text-muted">{t(`fleet.status.${s}`)}</dt>
              <dd className="font-data text-lg tabular-nums" style={{ color: group.counts[s] ? STATUS_TOKEN[s] : "var(--text-muted)" }}>
                {group.counts[s] + (s === "critical" ? group.counts.down : 0)}
              </dd>
            </div>
          ))}
        </dl>
      </div>
      <div className="mt-4"><HealthBar counts={group.counts} total={group.nodes.length} /></div>
    </header>
  );

  // Engine view: one tab per instance, the instance's full page below.
  if (kind) {
    const members = group.kinds.find((k) => k.kind === kind)?.nodes ?? [];
    if (!members.length) return <Navigate to={`/types/${family}`} replace />;
    const chosen = members.find((n) => n.name === params.get("db")) ?? members[0];
    return (
      <div className="space-y-5">
        {header}
        <div role="tablist" aria-label={t("typeDash.instances")} className="flex flex-wrap gap-1 border-b border-border">
          {members.map((n) => (
            <button
              key={n.name}
              type="button"
              role="tab"
              aria-selected={n.name === chosen.name}
              onClick={() => setParams({ db: n.name })}
              className={`-mb-px inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-sm font-medium ${
                n.name === chosen.name ? "border-accent text-text" : "border-transparent text-muted hover:text-text"
              }`}
            >
              <StatusDot status={statusOf(n)} size={11} />
              <span dir="auto">{n.name}</span>
            </button>
          ))}
        </div>
        {chosen.id !== null && <NodeDetail key={chosen.id} nodeId={chosen.id} embedded />}
      </div>
    );
  }

  // Type view.
  return (
    <div className="space-y-5">
      {header}
      {group.kinds.map((k) => {
        const combined = k.nodes.length > 1 ? combine(k) : [];
        return (
          <Panel
            key={k.kind}
            title={<><EngineIcon kind={k.kind} family={family} size={18} className="text-accent" />{`${k.spec?.label ?? k.kind} · ${t(k.nodes.length === 1 ? "estate.oneInstance" : "estate.instances").replace("{n}", String(k.nodes.length))}`}</>}
            hint={k.spec?.blurb?.[lang]}
            action={
              <Link to={k.kind === "sqlserver" ? SQL_BASE : `/types/${family}/${k.kind}`} className="text-xs font-medium text-accent hover:underline">
                {t("typeDash.openEngine")}
              </Link>
            }
          >
            {combined.length > 0 && (
              <dl className="mb-3 flex flex-wrap gap-2">
                {combined.map((c) => {
                  const v = formatMetric(c.value, c.spec.unit, lang);
                  return (
                    <div key={c.spec.key} className="rounded-lg bg-surface2 px-3 py-1.5" title={t(c.how === "total" ? "estate.combinedTotal" : "estate.combinedWorst")}>
                      <dt className="text-[11px] text-muted">{c.spec.label[lang]} · {t(c.how === "total" ? "typeDash.total" : "typeDash.worst")}</dt>
                      <dd dir="ltr" className="font-data text-base tabular-nums text-text">{v.value}<span className="ms-0.5 text-[11px] text-muted">{v.unit}</span></dd>
                    </div>
                  );
                })}
              </dl>
            )}
            <CompareTable spec={k.spec} nodes={k.nodes} />
          </Panel>
        );
      })}

      {estate && (
        <>
          <Panel title={t("estate.heatmapTitle")} hint={t("estate.heatmapHint")}>
            <Heatmap data={estate} nodes={nodes} rows={names} />
          </Panel>
          <div className="grid gap-5 xl:grid-cols-2">
            <Panel title={t("estate.eventsTitle")} hint={t("estate.eventsHint")}>
              <EventFeed events={estate.events.filter((e) => names.includes(e.database))} />
            </Panel>
            <Panel title={t("estate.outlookTitle")} hint={t("estate.outlookHint")}>
              <Outlook items={estate.outlook.filter((o) => names.includes(o.database))} />
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}
