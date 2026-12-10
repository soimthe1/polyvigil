import { useId } from "react";
import { Area, AreaChart, ResponsiveContainer, YAxis } from "recharts";

// Small decorative inline trend line for a resource tile - deliberately no
// axes/tooltip (this is a glance-level "which way is it moving," not a
// precision chart; PulseStrip on the Overview page is the full interactive
// one). Built from real accumulated client-side history (see Overview.tsx),
// same technique the existing PulseStrip already uses - never a screenshot
// or fabricated series.
// `token` is one of the semantic CSS var names (without the -- prefix) from
// index.css - e.g. "accent", "warning", "critical", "ok" - kept as a plain
// word (not the raw var(...) string) so it's safe to use as an SVG
// gradient id via url(#...) referencing.
export function Sparkline({ data, token = "accent" }: { data: number[]; token?: string }) {
  if (data.length < 2) {
    return <div className="h-8 w-full" />;
  }
  const points = data.map((v, i) => ({ i, v }));
  const color = `var(--${token})`;
  // useId() includes colons (e.g. ":r1:"), invalid in a bare url(#...) id
  // reference - strip to just the safe characters.
  const gradientId = `spark-${token}-${useId().replace(/:/g, "")}`;
  return (
    <div className="h-8 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={points} margin={{ top: 2, right: 0, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.3} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <YAxis hide domain={["dataMin", (max: number) => Math.max(max * 1.15, 1)]} />
          <Area type="monotone" dataKey="v" stroke={color} strokeWidth={1.75} fill={`url(#${gradientId})`} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
