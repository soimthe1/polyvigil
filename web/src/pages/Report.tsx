import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Printer } from "lucide-react";

import { api } from "../api/client";
import type { EstateReport, NodeStatus } from "../api/types";
import { useFleet } from "../components/estate/FleetContext";
import { EngineIcon, StatusPill } from "../components/fleet/visuals";
import { Loading } from "../components/Loading";
import { useI18n } from "../i18n/I18nContext";

// The estate report for managers and auditors: one period, deterministic counts, printable.
// "Save as PDF" is the browser's own print dialog, so it works offline (air-gapped) with no extra software.
export function Report() {
  const { t, lang } = useI18n();
  const { nodes } = useFleet();
  const [days, setDays] = useState(7);
  const [r, setR] = useState<EstateReport | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setR(null);
    api.getReport(days).then(setR, () => setFailed(true));
  }, [days]);

  if (!r) return failed ? <p className="text-muted">{t("sys.unavailable")}</p> : <Loading />;
  const byName = new Map((nodes ?? []).map((n) => [n.name, n] as const));
  const title = (x: { title_en: string; title_ar: string }) => (lang === "ar" ? x.title_ar : x.title_en);
  const fmt = (iso: string) => new Date(iso + "Z").toLocaleDateString(lang === "ar" ? "ar" : "en-GB", { day: "numeric", month: "short", year: "numeric" });
  const tile = (label: string, value: number | string, tone = "text-text") => (
    <div className="rounded-xl border border-border bg-surface px-4 py-3">
      <p className="text-[12px] text-muted">{label}</p>
      <p className={`mt-1 text-2xl font-semibold ${tone}`}>{value}</p>
    </div>
  );
  const areas = Object.entries(r.by_area).sort((a, b) => b[1] - a[1]);
  const maxArea = Math.max(1, ...areas.map(([, n]) => n));

  return (
    <div className="report space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-text">{t("report.title")}</h1>
          <p className="mt-0.5 text-sm text-muted">
            {t("report.period").replace("{from}", fmt(r.start)).replace("{to}", fmt(r.end))}
          </p>
        </div>
        <div className="no-print flex items-center gap-2">
          <div role="radiogroup" aria-label={t("report.periodLabel")} className="flex rounded-lg border border-border bg-surface p-1">
            {[7, 30].map((d) => (
              <button key={d} type="button" role="radio" aria-checked={days === d} onClick={() => setDays(d)}
                className={`rounded-md px-3 py-1.5 text-sm font-medium ${days === d ? "bg-accent text-onAccent" : "text-muted hover:text-text"}`}>
                {t("report.days").replace("{n}", String(d))}
              </button>
            ))}
          </div>
          <button type="button" onClick={() => window.print()}
            className="inline-flex h-10 items-center gap-2 rounded-lg border border-border bg-surface px-4 text-sm font-semibold text-text hover:border-accent">
            <Printer size={16} aria-hidden="true" /> {t("report.print")}
          </button>
        </div>
      </header>

      <section className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        {tile(t("report.databases"), r.totals.databases)}
        {tile(t("report.criticalOrDown"), r.totals.critical + r.totals.down, r.totals.critical + r.totals.down ? "text-critical" : "text-text")}
        {tile(t("report.warning"), r.totals.warning, r.totals.warning ? "text-warning" : "text-text")}
        {tile(t("report.opened"), r.findings.opened)}
        {tile(t("report.resolved"), r.findings.resolved, "text-ok")}
        {tile(t("report.backupsAttention"), `${r.backups.attention} / ${r.totals.databases}`, r.backups.attention ? "text-warning" : "text-ok")}
      </section>

      <section className="rounded-xl border border-border bg-surface">
        <h2 className="border-b border-border px-4 py-3 text-[15px] font-semibold text-text">{t("report.databasesTitle")}</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-[12px] text-muted">
                {["report.colDatabase", "report.colState", "report.colCritical", "report.colWarning", "report.colBackups"].map((k) => (
                  <th key={k} className="px-4 py-2.5 text-start font-medium">{t(k)}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {r.databases.map((d) => {
                const node = byName.get(d.name);
                return (
                  <tr key={d.name}>
                    <td className="px-4 py-2.5">
                      <span className="inline-flex items-center gap-2 font-medium text-text">
                        <EngineIcon kind={d.kind} family={node?.family} size={16} />
                        {node && !node.deep ? <Link to={`/databases/${node.id}`} className="hover:underline">{d.name}</Link> : d.name}
                      </span>
                    </td>
                    <td className="px-4 py-2.5"><StatusPill status={d.status as NodeStatus} label={t(`fleet.status.${d.status}`)} size="sm" /></td>
                    <td className={`px-4 py-2.5 ${d.critical ? "font-semibold text-critical" : "text-muted"}`}>{d.critical}</td>
                    <td className={`px-4 py-2.5 ${d.warning ? "font-semibold text-warning" : "text-muted"}`}>{d.warning}</td>
                    <td className="px-4 py-2.5">
                      {d.backup === "ok" ? <span className="text-ok">{t("report.backupOk")}</span> : (
                        <span className="text-warning" title={d.backup_issues.map((x) => (lang === "ar" ? x.ar : x.en)).join(" · ")}>
                          {t("report.backupAttention")}: {lang === "ar" ? d.backup_issues[0]?.ar : d.backup_issues[0]?.en}
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <section className="rounded-xl border border-border bg-surface">
          <h2 className="border-b border-border px-4 py-3 text-[15px] font-semibold text-text">{t("report.topTitle")}</h2>
          {r.top.length === 0 ? <p className="px-4 py-4 text-sm text-muted">{t("report.nothingOpen")}</p> : (
            <ol className="divide-y divide-border">
              {r.top.map((x, i) => (
                <li key={i} className="flex items-start gap-3 px-4 py-2.5 text-sm">
                  <span className={`mt-0.5 w-16 shrink-0 text-[12px] font-semibold ${x.severity === "critical" ? "text-critical" : "text-warning"}`}>
                    {t(`severity.${x.severity}`)}
                  </span>
                  <span className="min-w-0">
                    <span className="font-medium text-text">{x.database}</span>
                    <span className="text-muted"> · {title(x)}</span>
                    {x.has_fix && <span className="ms-2 text-[12px] text-ok">{t("report.hasFix")}</span>}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </section>
        <div className="space-y-6">
          <section className="rounded-xl border border-border bg-surface">
            <h2 className="border-b border-border px-4 py-3 text-[15px] font-semibold text-text">{t("report.areasTitle")}</h2>
            <ul className="space-y-2 px-4 py-3">
              {areas.length === 0 && <li className="text-sm text-muted">{t("report.nothingOpen")}</li>}
              {areas.map(([area, n]) => (
                <li key={area} className="text-sm">
                  <div className="flex justify-between"><span className="text-text">{t(`dba.duty.${area}`)}</span><span className="text-muted">{n}</span></div>
                  <div className="mt-1 h-1.5 rounded bg-surface2"><div className="h-1.5 rounded bg-accent" style={{ width: `${(100 * n) / maxArea}%` }} /></div>
                </li>
              ))}
            </ul>
          </section>
          <section className="rounded-xl border border-border bg-surface">
            <h2 className="border-b border-border px-4 py-3 text-[15px] font-semibold text-text">{t("report.forecastTitle")}</h2>
            {r.forecasts.length === 0 ? <p className="px-4 py-3 text-sm text-muted">{t("report.noForecast")}</p> : (
              <ul className="divide-y divide-border">
                {r.forecasts.map((x, i) => (
                  <li key={i} className="px-4 py-2.5 text-sm"><span className="font-medium text-text">{x.database}</span><span className="text-muted"> · {title(x)}</span></li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
      <p className="text-[12px] text-muted">{t("report.footer").replace("{at}", new Date(r.generated_at + "Z").toLocaleString(lang === "ar" ? "ar" : "en-GB"))}</p>
    </div>
  );
}
