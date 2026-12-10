import type { OutlookItem } from "../../api/types";
import { useI18n } from "../../i18n/I18nContext";
import { formatMetric } from "../fleet/format";
import { STATUS_TOKEN } from "../fleet/visuals";

// Where capacity runs out: the trend of each capacity metric projected to its critical level.
// Sorted soonest first; "no limit in sight" when the trend points away from the limit.
export function Outlook({ items, limit = 8 }: { items: OutlookItem[]; limit?: number }) {
  const { t, lang } = useI18n();
  if (!items.length) return <p className="py-6 text-center text-sm text-muted">{t("estate.noOutlook")}</p>;
  return (
    <ul className="divide-y divide-border">
      {items.slice(0, limit).map((o) => {
        const urgent = o.days_left !== null && o.days_left <= 14;
        const soon = o.days_left !== null && o.days_left <= 60;
        const color = urgent ? STATUS_TOKEN.critical : soon ? STATUS_TOKEN.warning : STATUS_TOKEN.ok;
        const cur = formatMetric(o.current, o.unit, lang);
        const lim = o.limit !== null ? formatMetric(o.limit, o.unit, lang) : null;
        const fill = o.unit === "pct" ? Math.max(2, Math.min(100, o.metric === "disk_free_pct" ? 100 - o.current : o.current)) : 0;
        return (
          <li key={`${o.database}-${o.label.en}`} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 py-2.5">
            <div className="min-w-0">
              <p className="truncate text-[13px] text-text">
                <span dir="auto" className="font-medium">{o.database}</span>
                <span className="text-muted"> · {o.label[lang]}</span>
              </p>
              {o.unit === "pct" && (
                <span className="mt-1.5 block h-1.5 overflow-hidden rounded-full bg-surface2" aria-hidden="true">
                  <span className="block h-full rounded-full" style={{ width: `${fill}%`, background: color }} />
                </span>
              )}
              <p className="mt-1 text-[12px] text-muted">
                <span dir="ltr" className="font-data">{cur.value}{cur.unit}</span>
                {lim && <> · {t("estate.limit")} <span dir="ltr" className="font-data">{lim.value}{lim.unit}</span></>}
              </p>
            </div>
            <div className="text-end">
              {o.days_left === null ? (
                <span className="text-xs text-ok">{t("estate.stable")}</span>
              ) : (
                <>
                  <span className="block font-data text-lg leading-none tabular-nums" style={{ color }}>
                    {o.days_left === 0 ? "0" : o.days_left < 1 ? "<1" : Math.round(o.days_left)}
                  </span>
                  <span className="text-[11px] text-muted">{t("estate.daysLeft")}</span>
                </>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
