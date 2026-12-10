import { Link } from "react-router-dom";

import type { FleetNode, KindSpec, NodeStatus } from "../../api/types";
import { shownMetrics } from "../../estate";
import { useI18n } from "../../i18n/I18nContext";
import { nodeHref } from "./Constellation";
import { ago, formatMetric, metricLevel } from "./format";
import { FamilyGlyph, STATUS_TOKEN, StatusPill } from "./visuals";

// The last checks as thin bars: height is constant, colour + gaps show status. A screen-reader
// summary replaces it (the bars themselves are decorative).
export function HeartbeatRibbon({ recent, slots = 60 }: { recent: [string, NodeStatus, number | null][]; slots?: number }) {
  const { t } = useI18n();
  const items = recent.slice(-slots);
  const padding = Array.from({ length: Math.max(0, slots - items.length) });
  const bad = items.filter(([, s]) => s !== "ok").length;
  return (
    <div>
      <div className="flex h-5 items-end gap-[2px]" aria-hidden="true">
        {padding.map((_, i) => (
          <span key={`p${i}`} className="h-2 flex-1 rounded-[1px] bg-border/60" />
        ))}
        {items.map(([at, s], i) => (
          <span
            key={`${at}-${i}`}
            title={`${new Date(at + "Z").toLocaleTimeString()} · ${t(`fleet.status.${s}`)}`}
            className={`flex-1 rounded-[1px] ${s === "ok" ? "h-3" : "h-5"}`}
            style={{ background: STATUS_TOKEN[s], opacity: s === "ok" ? 0.55 : 1 }}
          />
        ))}
      </div>
      <span className="sr-only">
        {t("fleet.ribbonSr").replace("{n}", String(items.length)).replace("{bad}", String(bad))}
      </span>
    </div>
  );
}

export function NodeCard({ node, spec }: { node: FleetNode; spec?: KindSpec }) {
  const { t, lang } = useI18n();
  const status = (node.status ?? "pending") as NodeStatus;
  // Only numbers this database actually reports (a missing one is replaced, never shown as "-").
  const primary = shownMetrics(node, spec, 3);
  const f = node.findings ?? { critical: 0, warning: 0, info: 0 };
  return (
    <Link
      to={nodeHref(node)}
      className="group flex flex-col gap-4 rounded-xl border border-border bg-surface p-4 transition-colors hover:border-accent/50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
      /* neutral edge like every panel; status lives in the pill and the strip, not the outline */
    >
      <div className="flex items-start gap-3">
        <FamilyGlyph family={node.family} kind={node.kind} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <h3 dir="auto" className="min-w-0 max-w-full truncate text-[15px] font-semibold text-text">{node.name}</h3>
            {node.deep && (
              <span className="shrink-0 rounded border border-accent/40 px-1.5 py-px text-[11px] font-medium text-accent">
                {t("fleet.deep")}
              </span>
            )}
          </div>
          <p className="truncate text-xs text-muted">
            {node.kind_label}
            {node.version ? ` ${node.version}` : ""}
          </p>
          <p className="truncate font-data text-[12px] text-muted/80" dir="ltr">
            {node.host}
            {node.port ? `:${node.port}` : ""}
          </p>
        </div>
        <span className="shrink-0">
          <StatusPill status={status} label={t(`fleet.status.${status}`)} size="sm" />
        </span>
      </div>

      {status === "down" && node.error ? (
        <p className="line-clamp-2 rounded-md bg-critical/10 px-2.5 py-2 text-xs text-critical">{node.error}</p>
      ) : (
        <dl className="grid grid-cols-3 gap-3">
          {primary.map((m) => {
            const v = formatMetric(node.metrics[m.key], m.unit, lang);
            const level = metricLevel(m, node.metrics[m.key]);
            return (
              <div key={m.key} className="min-w-0">
                <dt className="line-clamp-2 min-h-[2lh] text-[12px] leading-tight text-muted">{m.label[lang]}</dt>
                <dd
                  className="mt-0.5 truncate font-data text-lg font-medium tabular-nums text-text"
                  style={level === "warning" || level === "critical" ? { color: STATUS_TOKEN[level] } : undefined}
                >
                  <span dir="ltr" className="inline-block">
                  {v.value}
                  <span className="ms-0.5 text-xs font-normal text-muted">{v.unit}</span>
                  </span>
                </dd>
              </div>
            );
          })}
        </dl>
      )}

      <div className="mt-auto space-y-2">
        {!node.deep && <HeartbeatRibbon recent={node.recent ?? []} />}
        <div className="flex items-center justify-between gap-2 text-[12px] text-muted">
          <span>
            {node.deep ? t("fleet.deepHint") : `${t("fleet.lastCheck")} ${ago(node.last_checked_at, lang)}`}
          </span>
          <span className="flex gap-1.5">
            {f.critical > 0 && <span className="font-medium text-critical">{f.critical} {t("severity.critical")}</span>}
            {f.warning > 0 && <span className="font-medium text-warning">{f.warning} {t("severity.warning")}</span>}
          </span>
        </div>
      </div>
    </Link>
  );
}
