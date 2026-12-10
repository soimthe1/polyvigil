import { useEffect, useState } from "react";
import { AlertOctagon, CheckCircle2, TriangleAlert } from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { HealthSummaryData } from "../api/types";
import { useI18n } from "../i18n/I18nContext";

const POLL_MS = 30000;

const STYLES: Record<HealthSummaryData["status"], { card: string; iconBg: string; badge: string }> = {
  healthy: { card: "border-ok/30 bg-ok/6", iconBg: "bg-ok/15 text-ok", badge: "bg-ok/12 text-ok" },
  warning: { card: "border-warning/30 bg-warning/6", iconBg: "bg-warning/15 text-warning", badge: "bg-warning/12 text-warning" },
  critical: { card: "border-critical/30 bg-critical/6", iconBg: "bg-critical/15 text-critical", badge: "bg-critical/12 text-critical" },
};

const ICONS: Record<HealthSummaryData["status"], typeof CheckCircle2> = {
  healthy: CheckCircle2,
  warning: TriangleAlert,
  critical: AlertOctagon,
};

export function HealthVerdictBanner() {
  const { t, lang } = useI18n();
  const [data, setData] = useState<HealthSummaryData | null>(null);
  const [notReady, setNotReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    function tick() {
      api
        .getHealthSummary()
        .then((d) => !cancelled && setData(d))
        .catch(() => !cancelled && setNotReady(true));
    }
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  if (notReady && !data) {
    return (
      <div className="rounded-xl border border-border bg-surface p-5 text-sm text-muted">
        {t("health.notReadyYet")}
      </div>
    );
  }
  if (!data) return null;

  const style = STYLES[data.status];
  const Icon = ICONS[data.status];
  const summary = lang === "ar" ? data.summary_ar : data.summary_en;
  const totalOpen = data.critical_count + data.warning_count + data.info_count;

  return (
    <div className={`rounded-xl border p-5 ${style.card}`}>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3.5 min-w-0">
          <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${style.iconBg}`}>
            <Icon size={20} strokeWidth={2} />
          </span>
          <div className="min-w-0">
            <div className="flex items-center gap-2 mb-1">
              <span className={`inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider ${style.badge}`}>
                {t(`health.${data.status}`)}
              </span>
              {totalOpen > 0 && (
                <span className="font-data text-[12px] text-muted">
                  {data.critical_count} {t("severity.critical")} · {data.warning_count} {t("severity.warning")} · {data.info_count} {t("severity.info")}
                </span>
              )}
            </div>
            <p className="text-text text-[15px] leading-relaxed">{summary}</p>
          </div>
        </div>
        {data.status !== "healthy" && (
          <Link
            to="/databases/sqlserver/findings"
            className="shrink-0 self-start rounded-lg bg-accent px-4 py-2 text-sm font-medium text-bg transition-colors hover:bg-accent/90 sm:self-center"
          >
            {t("health.viewFindings")}
          </Link>
        )}
      </div>
    </div>
  );
}
