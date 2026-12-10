import { CalendarClock, Clock, Search, TriangleAlert, Wrench } from "lucide-react";
import { Link } from "react-router-dom";

import type { FindingsSummary } from "../api/types";
import { useI18n } from "../i18n/I18nContext";

const CATS = ["immediate", "1_3_months", "3_6_months", "query_analysis"] as const;

const CAT_ICON: Record<(typeof CATS)[number], typeof TriangleAlert> = {
  immediate: TriangleAlert,
  "1_3_months": Clock,
  "3_6_months": CalendarClock,
  query_analysis: Search,
};

// Previously this sat at the very bottom of the Overview page, after top
// waits/tempdb/etc, as a low-key gray box with three unlabeled colored
// numbers - easy to miss even though "what's actually wrong right now" is
// the single most important thing this page shows. Now mounted right under
// the health verdict banner (see Overview.tsx), with labeled severity chips
// instead of bare numbers, and a visible escalation (red border/tint) the
// moment any category has an open critical finding.
export function FindingsSummaryCard({ summary }: { summary: FindingsSummary }) {
  const { t } = useI18n();

  return (
    <div>
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h3 className="text-sm font-semibold text-text">{t("overview.findingsSummary")}</h3>
        <p className="text-[12px] text-muted">{t("overview.findingsSummaryHint")}</p>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {CATS.map((cat) => {
          const counts = summary[cat] ?? { critical: 0, warning: 0, info: 0, with_fix: 0 };
          const total = counts.critical + counts.warning + counts.info;
          const Icon = CAT_ICON[cat];
          const hasCritical = counts.critical > 0;
          // Each category tile must land on ITS OWN tab, not just the page -
          // PainPoints.tsx reads ?category= to pick the initial tab (see
          // that file). Previously every immediate/1-3mo/3-6mo tile linked
          // to the same bare "/pain-points", which always opened on the
          // "immediate" tab regardless of which tile was clicked - so a fix
          // sitting in 1-3 or 3-6 months looked like it didn't exist.
          const linkTo = cat === "query_analysis" ? "/databases/sqlserver/queries" : `/databases/sqlserver/findings?category=${cat}`;
          return (
            <Link
              key={cat}
              to={linkTo}
              className={`group rounded-xl border p-4 transition-colors hover:border-accent/50 ${
                hasCritical ? "border-critical/35 bg-critical/6" : "border-border bg-surface"
              }`}
            >
              <div className="mb-3 flex items-center justify-between">
                <span
                  className={`flex h-8 w-8 items-center justify-center rounded-lg ${
                    hasCritical ? "bg-critical/15 text-critical" : "bg-accent/10 text-accent"
                  }`}
                >
                  <Icon size={16} strokeWidth={2} />
                </span>
                <span className="font-data text-xl font-semibold text-text">{total}</span>
              </div>
              <div className="text-sm font-medium text-text mb-2.5">{t(`category.${cat}`)}</div>
              <div className="flex flex-wrap gap-1.5">
                <span className="inline-flex items-center gap-1 rounded border border-critical/30 bg-critical/8 px-1.5 py-0.5 font-data text-[12px] text-critical">
                  {counts.critical} {t("severity.critical")}
                </span>
                <span className="inline-flex items-center gap-1 rounded border border-warning/30 bg-warning/8 px-1.5 py-0.5 font-data text-[12px] text-warning">
                  {counts.warning} {t("severity.warning")}
                </span>
                <span className="inline-flex items-center gap-1 rounded border border-accent/30 bg-accent/8 px-1.5 py-0.5 font-data text-[12px] text-accent">
                  {counts.info} {t("severity.info")}
                </span>
              </div>
              {counts.with_fix > 0 && (
                <div
                  className="mt-2.5 inline-flex items-center gap-1 rounded border border-ok/30 bg-ok/10 px-1.5 py-0.5 font-data text-[12px] text-ok"
                  title={t("findings.fixAvailableHint")}
                >
                  <Wrench size={10} strokeWidth={2.25} />
                  {t("findings.fixAvailableCount").replace("{count}", String(counts.with_fix))}
                </div>
              )}
            </Link>
          );
        })}
      </div>
    </div>
  );
}
