import { useCallback, useEffect, useState } from "react";
import { Bot, Database, HardDrive, KeyRound, LineChart, Mail, RefreshCw, type LucideIcon } from "lucide-react";

import { api } from "../../api/client";
import type { SysState, SystemHealth as Health } from "../../api/types";
import { ago } from "../../components/fleet/format";
import { GhostButton, PageHeader, Panel, SysPill, sysColor } from "../../components/system/ui";
import { useI18n } from "../../i18n/I18nContext";
import { Loading } from "../../components/Loading";

// This application's own health: the services it depends on (not the databases it monitors),
// its background jobs, and how much data it holds.
const ICONS: Record<string, LucideIcon> = { postgres: Database, influxdb: LineChart, qdrant: HardDrive, llm: Bot, smtp: Mail, ldap: KeyRound };

function every(s: number | null, lang: string) {
  if (!s) return "—";
  if (s < 60) return lang === "ar" ? `كل ${s} ث` : `every ${s} s`;
  if (s < 3600) return lang === "ar" ? `كل ${Math.round(s / 60)} د` : `every ${Math.round(s / 60)} min`;
  return lang === "ar" ? `كل ${Math.round(s / 3600)} س` : `every ${Math.round(s / 3600)} h`;
}

export function SystemHealth() {
  const { t, lang } = useI18n();
  const [data, setData] = useState<Health | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const load = useCallback(() => {
    setBusy(true);
    api.getSystemHealth().then((d) => (setData(d), setFailed(false)), () => setFailed(true)).finally(() => setBusy(false));
  }, []);
  useEffect(() => {
    load();
    const id = window.setInterval(load, 60000);
    return () => window.clearInterval(id);
  }, [load]);

  if (!data) return (failed ? <p className="text-muted">{t("sys.unavailable")}</p> : <Loading />);

  const bad = data.checks.some((c) => c.state === "down") || data.summary.jobs_failing > 0;
  const warn = !bad && (data.checks.some((c) => c.state === "warning") || data.summary.jobs_late > 0);
  const overall: SysState = bad ? "down" : warn ? "warning" : "ok";

  return (
    <div className="space-y-5">
      <PageHeader title={t("sys.health.title")} subtitle={t("sys.health.subtitle")}>
        <span className="rounded-full border border-border px-2.5 py-1 text-xs text-muted">{data.app_env === "prod" ? t("sys.env.prod") : t("sys.env.dev")}</span>
        <span className="text-xs text-muted">{t("sys.checkedAt")} {new Date(data.checked_at + "Z").toLocaleTimeString(lang === "ar" ? "ar" : "en-GB")}</span>
        <GhostButton onClick={load} busy={busy}>
          <RefreshCw size={14} className={busy ? "animate-spin" : ""} /> {t("sys.runChecks")}
        </GhostButton>
      </PageHeader>

      <section className="rounded-xl border border-border bg-surface p-5" style={{ borderInlineStart: `4px solid ${sysColor(overall)}` }}>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <p className="text-lg font-semibold text-text">{t(`sys.health.overall.${overall}`)}</p>
            <p className="mt-1 text-sm text-muted">
              {t("sys.health.summary").replace("{ok}", String(data.summary.ok)).replace("{total}", String(data.summary.total))
                .replace("{fail}", String(data.summary.jobs_failing)).replace("{late}", String(data.summary.jobs_late))}
            </p>
          </div>
          <dl className="flex flex-wrap gap-2">
            {(["findings_open", "health_checks_24h", "query_samples", "databases", "users"] as const).map((k) => (
              <div key={k} className="rounded-lg bg-surface2 px-3 py-1.5">
                <dt className="text-[11px] text-muted">{t(`sys.data.${k}`)}</dt>
                <dd className="font-data text-base tabular-nums text-text">{(data.data[k] ?? 0).toLocaleString("en-US")}</dd>
              </div>
            ))}
            <div className="rounded-lg bg-surface2 px-3 py-1.5">
              <dt className="text-[11px] text-muted">{t("sys.data.retention")}</dt>
              <dd className="font-data text-base tabular-nums text-text">{data.data.retention_days} {t("sys.days")}</dd>
            </div>
          </dl>
        </div>
      </section>

      <Panel title={t("sys.health.deps")} hint={t("sys.health.depsHint")} flush>
        <ul className="divide-y divide-border">
          {data.checks.map((c) => {
            const Icon = ICONS[c.key] ?? Database;
            return (
              <li key={c.key} className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-4 px-4 py-3" style={{ opacity: c.state === "off" ? 0.7 : 1 }}>
                <span className="flex h-9 w-9 items-center justify-center rounded-lg" style={{ background: `color-mix(in srgb, ${sysColor(c.state)} 14%, transparent)`, color: sysColor(c.state) }}>
                  <Icon size={18} aria-hidden="true" />
                </span>
                <span className="min-w-0">
                  <span className="flex flex-wrap items-baseline gap-x-2">
                    <span className="text-sm font-medium text-text">{c.label}</span>
                    {c.version && <span className="font-data text-[12px] text-muted">v{c.version}</span>}
                    <span className="text-xs text-muted">· {t(`sys.role.${c.key}`)}</span>
                  </span>
                  <span dir="auto" className="block truncate text-xs text-muted" title={c.detail ?? ""}>{c.detail}</span>
                </span>
                <span className="flex items-center gap-3">
                  {c.state !== "off" && <span dir="ltr" className="font-data text-xs text-muted">{c.ms} ms</span>}
                  <SysPill state={c.state} size="sm" />
                </span>
              </li>
            );
          })}
        </ul>
      </Panel>

      <Panel title={t("sys.health.jobs")} hint={t("sys.health.jobsHint")} flush>
        <div className="scroll-thin overflow-x-auto">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="border-b border-border text-muted">
                {["job", "when", "lastRun", "duration", "runs", "state"].map((h) => (
                  <th key={h} scope="col" className={`whitespace-nowrap px-4 py-2 font-medium ${["duration", "runs"].includes(h) ? "text-end" : "text-start"}`}>{t(`sys.jobs.${h}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {data.jobs.map((j) => (
                <tr key={j.job} className="align-top hover:bg-surface2/60">
                  <th scope="row" className="px-4 py-2.5 text-start font-normal">
                    <span className="block text-text">{t(`sys.job.${j.job}`)}</span>
                    <span className="font-data text-[12px] text-muted">{j.job}</span>
                    {j.error && <span className="mt-1 block max-w-xl text-xs text-critical" dir="auto">{j.error}</span>}
                  </th>
                  <td className="whitespace-nowrap px-4 py-2.5 text-muted">{every(j.every_s, lang)}</td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-muted">{j.last_run ? ago(j.last_run, lang) : t("sys.jobs.notYet")}</td>
                  <td dir="ltr" className="px-4 py-2.5 text-end font-data tabular-nums text-text">{j.duration_ms == null ? "—" : j.duration_ms < 1000 ? `${j.duration_ms} ms` : `${(j.duration_ms / 1000).toFixed(1)} s`}</td>
                  <td dir="ltr" className="px-4 py-2.5 text-end font-data tabular-nums">
                    <span className="text-text">{j.runs}</span>
                    {j.failures > 0 && <span className="text-critical"> / {j.failures}✕</span>}
                  </td>
                  <td className="px-4 py-2.5"><SysPill state={j.state} size="sm" /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
