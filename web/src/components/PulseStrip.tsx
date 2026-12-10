import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { useI18n } from "../i18n/I18nContext";

export interface PulsePoint {
  t: number; // epoch ms
  batchRequests: number;
  blocked: number;
}

export function PulseStrip({ data }: { data: PulsePoint[] }) {
  const { t } = useI18n();
  const hasEnoughData = data.length >= 2;

  return (
    <div className="rounded-xl border border-border bg-surface p-4">
      <div className="flex items-center justify-between mb-2">
        <div className="text-[12px] font-medium uppercase tracking-wider text-muted">{t("overview.liveSignal")}</div>
        <div className="flex items-center gap-1.5">
          <span className="relative flex h-2 w-2">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-accent opacity-60" />
            <span className="relative inline-flex rounded-full h-2 w-2 bg-accent" />
          </span>
          <span className="text-[12px] text-muted font-data">{t("overview.batchRequests")}</span>
        </div>
      </div>
      <div className="h-24 relative">
        {!hasEnoughData && (
          <div className="absolute inset-0 flex items-center justify-center text-xs text-muted">
            {t("overview.collectingSignal")}
          </div>
        )}
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
            <defs>
              <linearGradient id="pulseFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.35} />
                <stop offset="100%" stopColor="var(--accent)" stopOpacity={0} />
              </linearGradient>
            </defs>
            <XAxis dataKey="t" hide />
            {/* Fixed: "auto"/"auto" collapses to an invisible chart when the
                series is flat (e.g. a quiet dev/test server near 0 batch
                requests/sec). Force a minimum visible range instead. */}
            <YAxis hide domain={[0, (dataMax: number) => Math.max(Math.ceil(dataMax * 1.2), 5)]} />
            <Tooltip
              contentStyle={{ background: "var(--surface-2)", border: "1px solid var(--border)", borderRadius: 6, fontSize: 12 }}
              labelFormatter={() => ""}
              formatter={(value: number) => [value.toFixed(0), t("overview.batchRequests")]}
            />
            <Area type="monotone" dataKey="batchRequests" stroke="var(--accent)" strokeWidth={2} fill="url(#pulseFill)" isAnimationActive={false} />
          </AreaChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
