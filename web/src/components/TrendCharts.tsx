import { useEffect, useState } from "react";

import { api } from "../api/client";
import type { MetricSpec, StateHistory } from "../api/types";
import { useI18n } from "../i18n/I18nContext";
import { MetricTile } from "./fleet/MetricTile";

// SQL Server history from InfluxDB (replaces the old external Grafana dashboard). Each chart is
// a MetricTile: latest value, what it means, its alert levels and the history behind it.
const WINDOWS = [1, 6, 24, 72, 168];

type Key = keyof StateHistory["series"];

function spec(key: string, unit: MetricSpec["unit"], t: (k: string) => string, warn: number | null = null, crit: number | null = null, dir: MetricSpec["dir"] = "above", label?: string): MetricSpec {
  const text = label ?? t(`trends.${key}`);
  const hint = t(`trends.${key}Hint`);
  return {
    key, unit, warn, crit, dir, primary: false, chart: true,
    label: { en: text, ar: text }, hint: { en: hint, ar: hint }, rec: { en: "", ar: "" },
  };
}

export function TrendCharts() {
  const { t } = useI18n();
  const [hours, setHours] = useState(6);
  const [data, setData] = useState<StateHistory | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    const load = () =>
      api.getStateHistory(hours).then(
        (d) => live && (setData(d), setFailed(false)),
        () => live && setFailed(true),
      );
    load();
    const id = window.setInterval(load, 60_000);
    return () => {
      live = false;
      window.clearInterval(id);
    };
  }, [hours]);

  const last = (s?: [string, number][]) => (s && s.length ? s[s.length - 1][1] : null);
  const toBytes = (s?: [string, number][]) => (s ?? []).map(([at, mb]) => [at, mb * 1048576] as [string, number]);
  const th = data?.thresholds;

  const charts: { spec: MetricSpec; series: [string, number][] }[] = data
    ? [
        { spec: spec("cpu_percent", "pct", t, th?.cpu_percent[0] ?? null), series: data.series.cpu_percent },
        { spec: spec("batch_requests_per_sec", "per_sec", t), series: data.series.batch_requests_per_sec },
        { spec: spec("blocked_sessions", "count", t, 1), series: data.series.blocked_sessions },
        { spec: spec("tempdb_mb", "bytes", t), series: toBytes(data.series.tempdb_mb) },
        {
          spec: spec("fragmentation_avg_pct", "pct", t, th?.fragmentation_avg_pct[0] ?? null, th?.fragmentation_avg_pct[1] ?? null),
          series: data.series.fragmentation_avg_pct,
        },
        ...Object.entries(data.disk_free_pct).map(([volume, series]) => ({
          spec: spec("disk_free_pct", "pct", t, th?.disk_free_pct[0] ?? null, th?.disk_free_pct[1] ?? null, "below",
            `${t("trends.disk_free_pct")} · ${volume}`),
          series,
        })),
      ]
    : [];
  const shown = charts.filter((c) => c.series.length > 0); // a field never stored has no chart
  const empty = data !== null && shown.every((c) => c.series.length < 2);

  return (
    <section aria-labelledby="trends-title">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 id="trends-title" className="text-sm font-semibold text-text">{t("trends.title")}</h3>
          <p className="mt-0.5 text-xs text-muted">{t("trends.subtitle")}</p>
        </div>
        <div role="radiogroup" aria-label={t("fleet.window")} className="flex rounded-lg border border-border bg-surface p-1">
          {WINDOWS.map((h) => (
            <button
              key={h}
              type="button"
              role="radio"
              aria-checked={hours === h}
              onClick={() => setHours(h)}
              className={`min-h-[30px] rounded-md px-3 text-xs font-medium ${hours === h ? "bg-surface2 text-text" : "text-muted hover:text-text"}`}
            >
              {h < 24 ? `${h}h` : `${h / 24}d`}
            </button>
          ))}
        </div>
      </div>
      {failed && !data ? (
        <p className="rounded-xl border border-border bg-surface p-4 text-sm text-muted">{t("trends.unavailable")}</p>
      ) : !data ? (
        <p className="text-sm text-muted">{t("common.loading")}</p>
      ) : empty ? (
        <p className="rounded-xl border border-border bg-surface p-4 text-sm text-muted">{t("trends.empty")}</p>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {shown.map((c) => (
            <MetricTile key={c.spec.label.en} spec={c.spec} value={last(c.series)} series={c.series} />
          ))}
        </div>
      )}
    </section>
  );
}
