import { Link } from "react-router-dom";

import type { FamilyInfo, FleetNode, NodeStatus } from "../../api/types";
import { combine, statusOf, shownMetrics, type FamilyGroup } from "../../estate";
import { useI18n } from "../../i18n/I18nContext";
import { nodeHref } from "../fleet/Constellation";
import { formatMetric, metricLevel } from "../fleet/format";
import { EngineIcon, FamilyGlyph, STATUS_TOKEN, StarShape, familyColor } from "../fleet/visuals";

const ROWS = 5; // instances listed per kind before "and N more"
const BAR_ORDER: NodeStatus[] = ["down", "critical", "warning", "pending", "paused", "ok"];

export function StatusDot({ status, size = 14 }: { status: NodeStatus; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="-8 -8 16 16" aria-hidden="true" className="shrink-0">
      <StarShape status={status} r={5.5} />
    </svg>
  );
}

/** Health mix of a group as one bar: worst states first, each segment as wide as its share. */
export function HealthBar({ counts, total }: { counts: Record<NodeStatus, number>; total: number }) {
  const { t } = useI18n();
  const label = BAR_ORDER.filter((s) => counts[s]).map((s) => `${counts[s]} ${t(`fleet.status.${s}`)}`).join(", ");
  return (
    <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-surface2" role="img" aria-label={label} title={label}>
      {BAR_ORDER.filter((s) => counts[s]).map((s) => (
        <span key={s} style={{ width: `${(100 * counts[s]) / total}%`, background: STATUS_TOKEN[s] }} />
      ))}
    </div>
  );
}

function InstanceRow({ node, spec }: { node: FleetNode; spec?: FamilyGroup["kinds"][number]["spec"] }) {
  const { t, lang } = useI18n();
  const status = statusOf(node);
  const metrics = shownMetrics(node, spec, 2);
  const f = node.findings ?? { critical: 0, warning: 0, info: 0 };
  return (
    <li>
      <Link
        to={nodeHref(node)}
        className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 rounded-lg px-2 py-2 transition-colors hover:bg-surface2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
      >
        <StatusDot status={status} />
        <span className="min-w-0">
          <span className="flex items-center gap-2">
            <EngineIcon kind={node.kind} family={node.family} size={14} className="text-muted" />
            <span dir="auto" className="truncate text-sm font-medium text-text">{node.name}</span>
            {node.deep && <span className="shrink-0 rounded border border-accent/40 px-1 text-[11px] font-medium text-accent">{t("fleet.deep")}</span>}
          </span>
          <span className="block truncate text-[12px] text-muted">
            {status === "down" && node.error ? node.error : (
              <span dir="ltr" className="font-data">{node.host}{node.port ? `:${node.port}` : ""}</span>
            )}
          </span>
        </span>
        <span className="flex items-center gap-4">
          {status !== "down" && metrics.map((m) => {
            const v = formatMetric(node.metrics[m.key], m.unit, lang);
            const level = metricLevel(m, node.metrics[m.key]);
            return (
              <span key={m.key} className="hidden text-end sm:block" title={m.label[lang]}>
                <span className="block max-w-[9rem] truncate text-[11px] text-muted">{m.label[lang]}</span>
                <span dir="ltr" className="font-data text-sm tabular-nums" style={{ color: level === "warning" || level === "critical" ? STATUS_TOKEN[level] : "var(--text)" }}>
                  {v.value}<span className="ms-0.5 text-[11px] text-muted">{v.unit}</span>
                </span>
              </span>
            );
          })}
          {(f.critical > 0 || f.warning > 0) && (
            <span className="flex flex-col items-end text-[12px] font-medium leading-tight">
              {f.critical > 0 && <span className="text-critical">{f.critical} {t("severity.critical")}</span>}
              {f.warning > 0 && <span className="text-warning">{f.warning} {t("severity.warning")}</span>}
            </span>
          )}
        </span>
      </Link>
    </li>
  );
}

/** One database type: its health mix, what matters for it, combined numbers, every instance. */
export function TypeLane({ group, info }: { group: FamilyGroup; info?: FamilyInfo }) {
  const { t, lang } = useI18n();
  const total = group.nodes.length;
  const color = familyColor(group.family);
  return (
    <section
      aria-labelledby={`lane-${group.family}`}
      className="flex flex-col rounded-xl border border-border bg-surface"
      style={{ borderTop: `3px solid ${color}` }}
    >
      <header className="space-y-3 p-4 pb-3">
        <div className="flex items-center gap-3">
          <FamilyGlyph family={group.family} size={32} />
          <div className="min-w-0 flex-1">
            <h2 id={`lane-${group.family}`} className="text-[15px] font-semibold text-text">
              {info?.[lang] ?? group.family}
            </h2>
            <p className="text-xs text-muted">
              {t(total === 1 ? "estate.oneInstance" : "estate.instances").replace("{n}", String(total))}
              {group.findings.critical + group.findings.warning > 0 && (
                <>
                  {" · "}
                  <Link to={`/findings?type=${group.family}`} className="text-text hover:text-accent">
                    {t("estate.openIssues").replace("{n}", String(group.findings.critical + group.findings.warning))}
                  </Link>
                </>
              )}
            </p>
          </div>
          <Link to={`/databases?family=${group.family}`} className="shrink-0 text-xs font-medium text-accent hover:underline">
            {t("estate.openType")}
          </Link>
        </div>
        <HealthBar counts={group.counts} total={total} />
        {info && <p className="text-xs leading-relaxed text-muted">{lang === "ar" ? info.about_ar : info.about_en}</p>}
      </header>

      <div className="flex-1 space-y-3 border-t border-border px-2 pb-2 pt-2">
        {group.kinds.map((k) => {
          const combined = k.nodes.length > 1 ? combine(k) : [];
          return (
            <div key={k.kind}>
              {(group.kinds.length > 1 || combined.length > 0) && (
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 px-2 pb-1 pt-1">
                  <h3 className="flex items-center gap-1.5 text-xs font-semibold text-text">
                    <EngineIcon kind={k.kind} family={group.family} size={14} className="text-accent" />
                    {k.spec?.label ?? k.kind} <span className="font-normal text-muted">{k.nodes.length}</span>
                  </h3>
                  {combined.length > 0 && (
                    <p className="flex flex-wrap gap-x-3 text-[12px] text-muted">
                      {combined.map((c) => {
                        const v = formatMetric(c.value, c.spec.unit, lang);
                        return (
                          <span key={c.spec.key} title={t(c.how === "total" ? "estate.combinedTotal" : "estate.combinedWorst")}>
                            {c.spec.label[lang]}{" "}
                            <span dir="ltr" className="font-data text-text">{v.value}{v.unit}</span>
                            {c.how === "worst" && <span className="ms-0.5">{t("estate.worstMark")}</span>}
                          </span>
                        );
                      })}
                    </p>
                  )}
                </div>
              )}
              <ul>
                {k.nodes.slice(0, ROWS).map((n) => (
                  <InstanceRow key={n.name} node={n} spec={k.spec} />
                ))}
              </ul>
              {k.nodes.length > ROWS && (
                <Link to={`/databases?family=${group.family}`} className="block px-2 py-1 text-xs text-accent hover:underline">
                  {t("estate.more").replace("{n}", String(k.nodes.length - ROWS))}
                </Link>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
