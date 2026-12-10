import { useEffect, useMemo, useState } from "react";

import { api } from "../../api/client";
import type { SystemFlow } from "../../api/types";
import { PageHeader, Panel, SysPill, sysColor } from "../../components/system/ui";
import { useI18n } from "../../i18n/I18nContext";
import { Loading } from "../../components/Loading";

// How data gets here, live: the monitored databases at the start, the collectors and health
// checks, the analyzers and AI, the stores, and what people see. Dots travel along links whose
// both ends are working; a stage that is down is faded, never hidden.
const LANES = ["source", "collect", "analyze", "store", "output"] as const;
const COL_W = 236, NODE_W = 196, NODE_H = 78, ROW_H = 104, TOP = 46, PAD = 20;

function useReducedMotion() {
  const [reduced, setReduced] = useState(() => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mq) return;
    const on = () => setReduced(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return reduced;
}

export function DataFlow() {
  const { t, lang } = useI18n();
  const [data, setData] = useState<SystemFlow | null>(null);
  const reduced = useReducedMotion();
  const rtl = lang === "ar";

  useEffect(() => {
    const load = () => api.getSystemFlow().then(setData, () => {});
    load();
    const id = window.setInterval(load, 30000);
    return () => window.clearInterval(id);
  }, []);

  const layout = useMemo(() => {
    if (!data) return null;
    const rows = Math.max(...LANES.map((l) => data.stages.filter((s) => s.lane === l).length));
    const width = LANES.length * COL_W + PAD;
    const height = TOP + rows * ROW_H + PAD;
    const pos: Record<string, { x: number; y: number }> = {};
    LANES.forEach((lane, i) => {
      const members = data.stages.filter((s) => s.lane === lane);
      const offset = ((rows - members.length) * ROW_H) / 2;
      members.forEach((s, j) => {
        const x = PAD + i * COL_W;
        pos[s.id] = { x: rtl ? width - x - NODE_W : x, y: TOP + offset + j * ROW_H };
      });
    });
    return { width, height, pos };
  }, [data, rtl]);

  if (!data || !layout) return <Loading />;
  const { width, height, pos } = layout;
  const byId = Object.fromEntries(data.stages.map((s) => [s.id, s]));
  const sub = (s: SystemFlow["stages"][number]) => s.sub ?? t(`sys.flow.sub.${s.id}`);
  const metric = (s: SystemFlow["stages"][number]) => t(`sys.flow.metric.${s.metric}`).replace("{n}", String(s.n ?? ""));

  const path = (a: string, b: string) => {
    const p = pos[a], q = pos[b];
    if (p.x === q.x) {
      // Same lane: straight down from one box to the next.
      const x = p.x + NODE_W / 2;
      return `M${x},${p.y + NODE_H} L${x},${q.y}`;
    }
    const x1 = rtl ? p.x : p.x + NODE_W, x2 = rtl ? q.x + NODE_W : q.x;
    const y1 = p.y + NODE_H / 2, y2 = q.y + NODE_H / 2;
    const dx = (x2 - x1) / 2;
    return `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
  };

  return (
    <div className="space-y-5">
      <PageHeader title={t("sys.flow.title")} subtitle={t("sys.flow.subtitle")} />
      <Panel title={t("sys.flow.diagram")} hint={t("sys.flow.diagramHint")}>
        <div className="scroll-thin overflow-x-auto">
          <svg viewBox={`0 0 ${width} ${height}`} className="min-w-[900px]" role="img" aria-label={t("sys.flow.diagramAria")}
            direction="ltr" style={{ direction: "ltr" }}>
            {/* Coordinates are mirrored for Arabic above; the SVG itself stays left-to-right so text anchors mean what they say. */}
            <defs>
              <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M0,0 L10,5 L0,10 z" fill="var(--text-muted)" />
              </marker>
            </defs>
            {LANES.map((lane, i) => {
              const x = PAD + i * COL_W;
              return (
                <text key={lane} x={(rtl ? width - x - NODE_W : x) + NODE_W / 2} y={22} textAnchor="middle" fontSize="12" fontWeight={600} fill="var(--text-muted)">
                  {t(`sys.flow.lane.${lane}`)}
                </text>
              );
            })}
            {data.edges.map((e) => {
              const d = path(e.from, e.to);
              return (
                <g key={`${e.from}-${e.to}`}>
                  <path d={d} fill="none" stroke={e.active ? "color-mix(in srgb, var(--accent) 55%, transparent)" : "var(--border)"}
                    strokeWidth={e.active ? 1.8 : 1.2} strokeDasharray={e.active ? undefined : "4 4"} markerEnd="url(#arrow)" />
                  {e.active && !reduced && [0, 1].map((k) => (
                    <circle key={k} r="3.2" fill="var(--accent)">
                      <animateMotion dur="2.6s" begin={`${k * 1.3}s`} repeatCount="indefinite" path={d} />
                    </circle>
                  ))}
                </g>
              );
            })}
            {data.stages.map((s) => {
              const p = pos[s.id];
              const color = sysColor(s.state);
              return (
                <g key={s.id} transform={`translate(${p.x},${p.y})`} opacity={s.state === "down" ? 0.45 : 1}>
                  <rect width={NODE_W} height={NODE_H} rx="10" fill="var(--surface-2)" stroke="var(--border)" />
                  <rect x={rtl ? NODE_W - 4 : 0} width="4" height={NODE_H} rx="2" fill={color} />
                  <text x={rtl ? NODE_W - 14 : 14} y="22" textAnchor={rtl ? "end" : "start"} fontSize="13" fontWeight={600} fill="var(--text)">
                    {t(`sys.flow.stage.${s.id}`)}
                  </text>
                  <text x={rtl ? NODE_W - 14 : 14} y="41" textAnchor={rtl ? "end" : "start"} fontSize="10.5" fill="var(--text-muted)">
                    {sub(s).length > 30 ? `${sub(s).slice(0, 29)}…` : sub(s)}
                  </text>
                  <text x={rtl ? NODE_W - 14 : 14} y="62" textAnchor={rtl ? "end" : "start"} fontSize="11" fontWeight={500} fill={color}>
                    {metric(s)}
                  </text>
                  <circle cx={rtl ? 14 : NODE_W - 14} cy="16" r="4.5" fill={color} />
                </g>
              );
            })}
          </svg>
        </div>
        <ul className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[12px] text-muted">
          <li className="flex items-center gap-1.5"><span className="inline-block h-0.5 w-6 bg-accent" />{t("sys.flow.legendActive")}</li>
          <li className="flex items-center gap-1.5"><span className="inline-block w-6 border-t border-dashed border-border" />{t("sys.flow.legendIdle")}</li>
          <li>{t("sys.flow.legendFaded")}</li>
        </ul>
      </Panel>

      <Panel title={t("sys.flow.stages")} flush>
        <ul className="divide-y divide-border">
          {LANES.flatMap((lane) => data.stages.filter((s) => s.lane === lane)).map((s) => (
            <li key={s.id} className="grid grid-cols-[8rem_minmax(0,1fr)_auto] items-center gap-3 px-4 py-2.5 text-[13px]">
              <span className="text-xs text-muted">{t(`sys.flow.lane.${s.lane}`)}</span>
              <span className="min-w-0">
                <span className="font-medium text-text">{t(`sys.flow.stage.${s.id}`)}</span>
                <span className="text-muted"> · {metric(s)}</span>
                <span dir="auto" className="block truncate text-xs text-muted">{sub(s)}</span>
              </span>
              <SysPill state={byId[s.id].state} size="sm" />
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}
