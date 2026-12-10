import { Link } from "react-router-dom";

import type { EstateResponse, FleetNode, NodeStatus } from "../../api/types";
import { instanceHref } from "../../estate";
import { useI18n } from "../../i18n/I18nContext";
import { EngineIcon, STATUS_TOKEN, StarShape } from "../fleet/visuals";

// One row per database, one cell per hour: the worst state seen in that hour. Shape carries the
// state as well as colour (circle healthy, diamond warning, triangle critical, cross down).
function Cell({ status, label }: { status: NodeStatus | null; label: string }) {
  if (!status) {
    return <span title={label} className="block h-6 rounded-[3px] border border-dashed border-border/70" />;
  }
  const color = STATUS_TOKEN[status];
  return (
    <span
      title={label}
      className="flex h-6 items-center justify-center rounded-[3px]"
      style={{ background: `color-mix(in srgb, ${color} ${status === "ok" ? 22 : 30}%, transparent)` }}
    >
      {status !== "ok" && (
        <svg width="10" height="10" viewBox="-8 -8 16 16" aria-hidden="true">
          <StarShape status={status} r={5} />
        </svg>
      )}
    </span>
  );
}

export function Heatmap({ data, nodes, rows }: { data: EstateResponse; nodes: FleetNode[]; rows?: string[] }) {
  const { t, lang } = useI18n();
  const byName = Object.fromEntries(nodes.map((n) => [n.name, n]));
  const list = data.heatmap.filter((r) => !rows || rows.includes(r.database));
  const hourOf = (iso: string) => new Date(iso + "Z").toLocaleTimeString(lang === "ar" ? "ar" : "en-GB", { hour: "2-digit", minute: "2-digit" });
  const n = data.buckets.length;
  return (
    <div className="scroll-thin overflow-x-auto">
      <table className="w-full min-w-[640px] table-fixed border-separate" style={{ borderSpacing: "3px" }}>
        <caption className="sr-only">{t("estate.heatmapCaption").replace("{h}", String(data.hours))}</caption>
        <thead>
          <tr>
            <th scope="col" className="w-64" />
            {data.buckets.map((b, i) => (
              <th key={b} scope="col" className="overflow-visible whitespace-nowrap p-0 text-start font-data text-[11px] font-normal text-muted">
                {i % 6 === 0 ? hourOf(b) : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {list.map((r) => {
            const node = byName[r.database];
            const worstIdx = r.cells.filter((c) => c && c !== "ok").length;
            return (
              <tr key={r.database}>
                <th scope="row" className="pe-2 text-start font-normal">
                  {node ? (
                    <Link to={instanceHref(node)} className="block truncate text-[13px] text-text hover:text-accent" dir="auto" title={r.database}>
                      <EngineIcon kind={node.kind} family={node.family} size={12} className="me-1.5 inline-block align-[-2px] text-muted" />
                      {r.database}
                      <span className="ms-1.5 text-[11px] text-muted">{node.kind_label}</span>
                    </Link>
                  ) : (
                    <span className="block truncate text-xs text-text">{r.database}</span>
                  )}
                  <span className="sr-only">{t("estate.heatmapRowSummary").replace("{n}", String(worstIdx))}</span>
                </th>
                {r.cells.map((c, i) => (
                  <td key={i} className="p-0">
                    <Cell
                      status={c}
                      label={`${r.database} · ${hourOf(data.buckets[i])}: ${c ? t(`fleet.status.${c}`) : t("estate.noData")}`}
                    />
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-2 text-end font-data text-[11px] text-muted">
        {t("estate.hoursAgo").replace("{h}", String(n))} → {t("estate.now")}
      </p>
    </div>
  );
}
