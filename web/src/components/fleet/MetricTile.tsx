import { useId } from "react";
import { Area, AreaChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { MetricSpec } from "../../api/types";
import { useI18n } from "../../i18n/I18nContext";
import { formatMetric, metricLevel } from "./format";
import { STATUS_TOKEN } from "./visuals";

// One metric: current value, what it means, the threshold that raises a finding, and (for
// chart metrics) its history with the thresholds drawn in.
export function MetricTile({
  spec,
  value,
  series,
}: {
  spec: MetricSpec;
  value: unknown;
  series?: [string, number][];
}) {
  const { t, lang } = useI18n();
  const gid = `mt-${useId().replace(/:/g, "")}`;
  const v = formatMetric(value, spec.unit, lang);
  const level = metricLevel(spec, value);
  const color = level === "warning" || level === "critical" ? STATUS_TOKEN[level] : "var(--accent)";
  const points = (series ?? []).map(([at, val]) => ({ at: new Date(at + "Z").getTime(), val }));
  const threshold = (limit: number | null) => (limit === null ? null : formatMetric(limit, spec.unit, lang));
  const warn = threshold(spec.warn);
  const crit = threshold(spec.crit);
  const sign = spec.dir === "above" ? "≥" : "≤";

  return (
    <article className="flex flex-col rounded-xl border border-border bg-surface p-4">
      <header className="flex items-start justify-between gap-2">
        <h3 className="text-xs font-medium text-muted">{spec.label[lang]}</h3>
        {level && level !== "ok" && (
          <span className="rounded px-1.5 py-px text-[11px] font-semibold" style={{ color, background: `color-mix(in srgb, ${color} 14%, transparent)` }}>
            {t(`severity.${level}`)}
          </span>
        )}
      </header>
      <p className="mt-1 font-data text-[28px] font-medium leading-none tabular-nums" style={{ color: level && level !== "ok" ? color : "var(--text)" }}>
        <span dir="ltr" className="inline-block">
        {v.value}
        <span className="ms-1 text-sm font-normal text-muted">{v.unit}</span>
        </span>
      </p>
      {spec.chart && points.length >= 2 && (
        <div className="mt-3 h-20" aria-hidden="true">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={points} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
              <defs>
                <linearGradient id={gid} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={color} stopOpacity={0.28} />
                  <stop offset="100%" stopColor={color} stopOpacity={0} />
                </linearGradient>
              </defs>
              <XAxis dataKey="at" type="number" domain={["dataMin", "dataMax"]} hide />
              <YAxis hide domain={[0, (max: number) => Math.max(max * 1.15, (spec.warn ?? 0) * 1.05, 1)]} />
              {spec.warn !== null && <ReferenceLine y={spec.warn} stroke="var(--warning)" strokeDasharray="3 3" strokeOpacity={0.7} />}
              {spec.crit !== null && <ReferenceLine y={spec.crit} stroke="var(--critical)" strokeDasharray="3 3" strokeOpacity={0.7} />}
              <Tooltip
                cursor={{ stroke: "var(--border)" }}
                contentStyle={{ background: "var(--surface-2)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }}
                labelStyle={{ color: "var(--text-muted)" }}
                labelFormatter={(at) => new Date(Number(at)).toLocaleTimeString(lang === "ar" ? "ar" : "en")}
                formatter={(val) => {
                  const f = formatMetric(val, spec.unit, lang);
                  return [`${f.value}${f.unit}`, spec.label[lang]];
                }}
              />
              <Area type="monotone" dataKey="val" stroke={color} strokeWidth={1.75} fill={`url(#${gid})`} isAnimationActive={false} />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      )}
      {spec.hint[lang] && <p className="mt-3 text-xs leading-relaxed text-muted">{spec.hint[lang]}</p>}
      {(warn || crit) && (
        <p className="mt-auto pt-3 text-[12px] text-muted">
          {warn && (
            <span className="me-3">
              <span className="text-warning">●</span> {t("fleet.warnAt")} {sign} {warn.value}
              {warn.unit}
            </span>
          )}
          {crit && (
            <span>
              <span className="text-critical">▲</span> {t("fleet.critAt")} {sign} {crit.value}
              {crit.unit}
            </span>
          )}
        </p>
      )}
    </article>
  );
}
