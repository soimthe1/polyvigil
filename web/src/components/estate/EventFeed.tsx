import { CircleCheck, CircleX, TriangleAlert } from "lucide-react";

import type { EstateEvent } from "../../api/types";
import { useI18n } from "../../i18n/I18nContext";
import { ago } from "../fleet/format";
import { STATUS_TOKEN, StatusPill } from "../fleet/visuals";

type Grouped = EstateEvent & { count: number };

/** A burst of findings opened or resolved on one database within 5 minutes reads as one line. */
function group(events: EstateEvent[]): Grouped[] {
  const out: Grouped[] = [];
  for (const e of events) {
    const last = out[out.length - 1];
    const close = last && Math.abs(new Date(last.at).getTime() - new Date(e.at).getTime()) < 5 * 60_000;
    if (last && close && e.type !== "status" && last.type === e.type && last.database === e.database) last.count += 1;
    else out.push({ ...e, count: 1 });
  }
  return out;
}

// What changed: status transitions and findings opened or resolved, newest first.
export function EventFeed({ events, limit = 12 }: { events: EstateEvent[]; limit?: number }) {
  const { t, lang } = useI18n();
  if (!events.length) return <p className="py-6 text-center text-sm text-muted">{t("estate.noEvents")}</p>;
  return (
    <ol className="space-y-0.5">
      {group(events).slice(0, limit).map((e, i) => {
        const title = e.count > 1
          ? t(e.type === "opened" ? "estate.ev.openedMany" : "estate.ev.resolvedMany").replace("{n}", String(e.count))
          : lang === "ar" ? e.title_ar : e.title_en;
        const Icon = e.type === "resolved" ? CircleCheck : e.type === "opened" ? TriangleAlert : e.to === "down" ? CircleX : TriangleAlert;
        const color =
          e.type === "resolved" || e.to === "ok"
            ? STATUS_TOKEN.ok
            : STATUS_TOKEN[(e.type === "opened" ? e.severity : e.to) === "critical" || e.to === "down" ? "critical" : "warning"];
        return (
          <li key={i} className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-2.5 rounded-md px-2 py-1.5 hover:bg-surface2">
            <Icon size={15} className="mt-0.5" style={{ color }} aria-hidden="true" />
            <span className="min-w-0 text-[13px] leading-snug">
              <span dir="auto" className="font-medium text-text">{e.database}</span>{" "}
              {e.type === "status" && e.from && e.to ? (
                <span className="inline-flex items-center gap-1 text-muted">
                  {t("estate.ev.changed")} <StatusPill status={e.from} label={t(`fleet.status.${e.from}`)} size="sm" /> →{" "}
                  <StatusPill status={e.to} label={t(`fleet.status.${e.to}`)} size="sm" />
                </span>
              ) : (
                <span className="text-muted">
                  {t(e.type === "opened" ? "estate.ev.opened" : "estate.ev.resolved")}: <span dir="auto" className="text-text/90">{title}</span>
                </span>
              )}
            </span>
            <time dateTime={e.at} className="whitespace-nowrap font-data text-[12px] text-muted">{ago(e.at, lang)}</time>
          </li>
        );
      })}
    </ol>
  );
}
