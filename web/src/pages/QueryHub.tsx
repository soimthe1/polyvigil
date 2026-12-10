import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { FleetNode, InfluxQuery, NodeDetail } from "../api/types";
import { StatusDot } from "../components/estate/TypeLane";
import { FixSqlBlock } from "../components/FindingCard";
import { ago, formatBytes } from "../components/fleet/format";
import { FamilyGlyph } from "../components/fleet/visuals";
import { statusOf } from "../estate";
import { useI18n } from "../i18n/I18nContext";
import { QueryAnalysis } from "./QueryAnalysis";
import { Loading } from "../components/Loading";

// Query analysis per engine. Engines that keep a query log get a panel each (any number of
// instances); the rest are listed with the reason there is nothing to analyse.
const WITH_QUERIES = new Set(["sqlserver", "mysql", "postgres", "mongodb", "redis", "elasticsearch", "clickhouse", "influxdb", "qdrant", "neo4j", "memgraph"]);

function EngineQueries({ node }: { node: FleetNode }) {
  const { t, lang } = useI18n();
  const [detail, setDetail] = useState<NodeDetail | null>(null);
  const [open, setOpen] = useState<number | null>(0);
  useEffect(() => {
    setDetail(null);
    if (node.id !== null) api.getNode(node.id, 1).then(setDetail, () => {});
  }, [node.id]);
  const rows: InfluxQuery[] = detail?.info.queries ?? [];
  const max = Math.max(1, ...rows.map((r) => r.max_ms ?? 0));
  if (!detail) return <Loading />;
  const ms = (v: number | null) => (v != null ? `${v.toLocaleString("en-US")} ms` : "—");
  return (
    <section className="rounded-xl border border-border bg-surface">
      <header className="border-b border-border px-4 py-3">
        <h2 className="text-sm font-semibold text-text">{t(`queryHub.panel.${node.kind}`)}</h2>
        <p className="mt-0.5 text-xs text-muted">{t(`queryHub.panelHint.${node.kind}`)}</p>
      </header>
      {rows.length === 0 ? (
        <p className="px-4 py-6 text-sm text-muted">{t("queryHub.influxNone")}</p>
      ) : (
        <ol className="divide-y divide-border">
          {rows.map((q, i) => (
            <li key={i}>
              <button
                type="button"
                aria-expanded={open === i}
                onClick={() => setOpen(open === i ? null : i)}
                className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-4 px-4 py-3 text-start hover:bg-surface2"
              >
                <span className="min-w-0">
                  <span dir="ltr" className="block truncate font-data text-xs text-text">{q.text}</span>
                  <span className="mt-1.5 block h-1.5 overflow-hidden rounded-full bg-surface2">
                    <span className="block h-full rounded-full" style={{ width: `${(100 * (q.max_ms ?? 0)) / max}%`, background: q.failed ? "var(--critical)" : "var(--accent)" }} />
                  </span>
                  {q.advice.length > 0 && (
                    <span className="mt-2 flex flex-wrap gap-1.5">
                      {q.advice.map((a) => (
                        <span key={a.key} className={`rounded-full border px-2 py-0.5 text-[12px] font-medium ${a.severity === "info" ? "border-border text-muted" : "border-warning/40 text-warning"}`}>
                          {a.title[lang === "ar" ? "ar" : "en"]}
                        </span>
                      ))}
                    </span>
                  )}
                </span>
                <span className="text-end">
                  <span dir="ltr" className="block font-data text-sm tabular-nums text-text">{ms(q.max_ms)}</span>
                  <span className="block text-[12px] text-muted">
                    {q.failed ? <span className="text-critical">{t("queryHub.failed")}</span> : (q.runs === 1 ? t("queryHub.runOnce") : t("queryHub.runs").replace("{n}", String(q.runs)))}
                  </span>
                </span>
              </button>
              {open === i && (
                <div className="space-y-3 bg-bg/40 px-4 pb-4 pt-1">
                  <pre dir="ltr" className="scroll-thin overflow-x-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-bg p-3 font-data text-xs text-text">{q.text}</pre>
                  <dl className="flex flex-wrap gap-x-6 gap-y-1 text-xs">
                    <div><dt className="inline text-muted">{t("queryHub.runsLabel")}: </dt><dd className="inline font-data text-text">{q.runs}</dd></div>
                    <div><dt className="inline text-muted">{t("queryHub.avg")}: </dt><dd dir="ltr" className="inline font-data text-text">{ms(q.avg_ms)}</dd></div>
                    <div><dt className="inline text-muted">{t("queryHub.slowest")}: </dt><dd dir="ltr" className="inline font-data text-text">{ms(q.max_ms)}</dd></div>
                    <div><dt className="inline text-muted">{t("queryHub.memory")}: </dt><dd dir="ltr" className="inline font-data text-text">{q.memory_bytes ? formatBytes(q.memory_bytes, lang) : "—"}</dd></div>
                    {q.at && <div><dt className="inline text-muted">{t("queryHub.lastRun")}: </dt><dd className="inline text-text">{ago(q.at.replace(/(\.\d{3})\d+/, "$1"), lang)}</dd></div>}
                    {q.plan && <div><dt className="inline text-muted">{t("queryHub.plan")}: </dt><dd dir="ltr" className="inline font-data text-text">{q.plan}</dd></div>}
                    {q.examined != null && q.runs > 0 && (
                      <div><dd dir="ltr" className="inline font-data text-text">
                        {t("queryHub.readPerReturned")
                          .replace("{read}", Math.round(q.examined / q.runs).toLocaleString("en-US"))
                          .replace("{ret}", Math.round((q.returned ?? 0) / q.runs).toLocaleString("en-US"))}
                      </dd></div>
                    )}
                  </dl>
                  {q.error && (
                    <pre dir="ltr" className="scroll-thin overflow-x-auto whitespace-pre-wrap break-words rounded-lg border border-critical/40 bg-critical/5 p-3 font-data text-xs text-critical">{q.error}</pre>
                  )}
                  {q.index_cmd && (
                    <div>
                      <p className="mb-1.5 text-xs font-semibold text-text">{t("queryHub.suggestedIndex")}</p>
                      <FixSqlBlock sql={q.index_cmd} />
                    </div>
                  )}
                  {q.advice.length === 0 ? (
                    <p className="text-xs text-muted">{t("queryHub.noAdvice")}</p>
                  ) : (
                    <ul className="space-y-2">
                      {q.advice.map((a) => (
                        <li key={a.key} className="rounded-lg border border-border bg-surface p-3 text-[13px]" style={{ borderInlineStart: `3px solid var(--${a.severity === "info" ? "accent" : "warning"})` }}>
                          <p className="font-semibold text-text">{a.title[lang === "ar" ? "ar" : "en"]}</p>
                          <p className="mt-1 text-muted">{a.fix[lang === "ar" ? "ar" : "en"]}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function QueryHub() {
  const { t } = useI18n();
  const [params, setParams] = useSearchParams();
  const [nodes, setNodes] = useState<FleetNode[] | null>(null);
  useEffect(() => {
    api.getFleet().then((f) => setNodes(f.nodes), () => setNodes([]));
  }, []);
  const engines = useMemo(() => (nodes ?? []).filter((n) => WITH_QUERIES.has(n.kind)), [nodes]);
  const others = useMemo(() => {
    const seen = new Map<string, FleetNode>();
    (nodes ?? []).filter((n) => !WITH_QUERIES.has(n.kind)).forEach((n) => seen.set(n.kind, n));
    return [...seen.values()];
  }, [nodes]);
  const chosen = engines.find((n) => n.name === params.get("engine")) ?? engines[0];

  if (nodes === null) return <Loading />;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-text">{t("queryHub.title")}</h1>
        <p className="mt-0.5 text-sm text-muted">{t("queryHub.subtitle")}</p>
      </div>

      {engines.length > 0 && (
        <div role="tablist" aria-label={t("queryHub.engines")} className="flex flex-wrap gap-2">
          {engines.map((n) => (
            <button
              key={n.name}
              type="button"
              role="tab"
              aria-selected={chosen?.name === n.name}
              onClick={() => setParams({ engine: n.name })}
              className={`inline-flex items-center gap-2.5 rounded-xl border px-3 py-2 text-start transition-colors ${
                chosen?.name === n.name ? "border-accent bg-accentDim" : "border-border bg-surface hover:border-accent/60"
              }`}
            >
              <FamilyGlyph family={n.family} kind={n.kind} size={28} />
              <span>
                <span className="flex items-center gap-1.5 text-sm font-medium text-text">
                  <StatusDot status={statusOf(n)} size={11} />
                  <span dir="auto">{n.name}</span>
                </span>
                <span className="block text-[12px] text-muted">{n.kind_label}</span>
              </span>
            </button>
          ))}
        </div>
      )}

      {chosen?.kind === "sqlserver" && <QueryAnalysis embedded />}
      {chosen && chosen.kind !== "sqlserver" && <EngineQueries key={chosen.name} node={chosen} />}
      {engines.length === 0 && <p className="rounded-xl border border-border bg-surface p-6 text-sm text-muted">{t("queryHub.noEngines")}</p>}

      {others.length > 0 && (
        <section className="rounded-xl border border-dashed border-border p-4">
          <h2 className="text-sm font-semibold text-text">{t("queryHub.othersTitle")}</h2>
          <ul className="mt-2 space-y-1.5 text-sm text-muted">
            {others.map((n) => (
              <li key={n.kind} className="flex items-start gap-2">
                <FamilyGlyph family={n.family} kind={n.kind} size={22} />
                <span>
                  <span className="font-medium text-text">{n.kind_label}</span>: {t(`queryHub.why.${n.kind}`)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
