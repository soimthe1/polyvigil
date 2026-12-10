import { useEffect, useMemo, useState } from "react";
import { CalendarClock, Clock, Search, TriangleAlert, Wrench } from "lucide-react";
import { useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { Category, Finding, FindingsSummary, Severity } from "../api/types";
import { CorrelationInsights } from "../components/CorrelationInsights";
import { FindingCard } from "../components/FindingCard";
import { useI18n } from "../i18n/I18nContext";
import { Loading } from "../components/Loading";

const TABS: Category[] = ["immediate", "1_3_months", "3_6_months"];
const TAB_ICON = { immediate: TriangleAlert, "1_3_months": Clock, "3_6_months": CalendarClock } as const;
const SEVERITIES: Severity[] = ["critical", "warning", "info"];
type StatusFilter = "open" | "resolved" | "";

function initialTab(param: string | null): Category {
  return (TABS as string[]).includes(param ?? "") ? (param as Category) : "immediate";
}

export function PainPoints({ embedded = false }: { embedded?: boolean }) {
  const { t, lang } = useI18n();
  // Reads ?category= so links into this page (e.g. FindingsSummaryCard's
  // per-category tiles) land on the right tab instead of always defaulting
  // to "immediate" - previously every tile pointed at the bare /pain-points,
  // so a fix sitting in 1-3 or 3-6 months looked like it wasn't there at all.
  const [searchParams, setSearchParams] = useSearchParams();
  const [tab, setTabState] = useState<Category>(() => initialTab(searchParams.get("category")));
  const [findings, setFindings] = useState<Finding[] | null>(null);
  const [error, setError] = useState(false);
  const [summary, setSummary] = useState<FindingsSummary | null>(null);
  // Findings pages routinely run into the hundreds (121 warnings in one
  // real deployment) with only a couple carrying a fix - scrolling every
  // card to spot those few isn't reasonable, hence this filter.
  const [fixesOnly, setFixesOnly] = useState(false);
  const [search, setSearch] = useState("");
  const [severityFilter, setSeverityFilter] = useState<Severity | "">("");
  const [status, setStatus] = useState<StatusFilter>("open");

  function setTab(next: Category) {
    setTabState(next);
    setSearchParams(next === "immediate" ? {} : { category: next });
  }

  // Syncs local tab state if ?category= changes while this page is already
  // mounted - e.g. clicking a different FindingsSummaryCard tile while
  // already on /pain-points doesn't remount this component (same route,
  // just a different search param), so without this the tab would silently
  // stay put instead of following the link.
  useEffect(() => {
    setTabState(initialTab(searchParams.get("category")));
  }, [searchParams]);

  // Fetched once (not per-tab) purely to show a fix count on each tab
  // button, so it's visible which category has fixes before switching to
  // it - same counts the Overview page's FindingsSummaryCard tiles use.
  useEffect(() => {
    api.getFindingsSummary().then(setSummary).catch(() => {});
  }, []);

  useEffect(() => {
    setFindings(null);
    setError(false);
    setFixesOnly(false);
    setSearch("");
    setSeverityFilter("");
    api
      .getFindings({ category: tab, status })
      .then(setFindings)
      .catch(() => setError(true));
  }, [tab, status]);

  function handleResolved(id: number) {
    setFindings((prev) => prev?.filter((f) => f.id !== id) ?? prev);
    setSummary((prev) => {
      if (!prev) return prev;
      const resolved = findings?.find((f) => f.id === id);
      if (!resolved) return prev;
      const cat = prev[resolved.category];
      if (!cat) return prev;
      return {
        ...prev,
        [resolved.category]: {
          ...cat,
          [resolved.severity]: Math.max(0, (cat[resolved.severity] ?? 0) - 1),
          with_fix: resolved.fix_sql ? Math.max(0, cat.with_fix - 1) : cat.with_fix,
        },
      };
    });
  }

  const tabFixCount = summary?.[tab]?.with_fix ?? 0;

  const displayedFindings = useMemo(() => {
    let rows = findings ?? [];
    if (fixesOnly) rows = rows.filter((f) => f.fix_sql);
    if (severityFilter) rows = rows.filter((f) => f.severity === severityFilter);
    const q = search.trim().toLowerCase();
    if (q) {
      rows = rows.filter((f) => {
        const title = (lang === "ar" ? f.title_ar : f.title_en).toLowerCase();
        return title.includes(q) || f.finding_key.toLowerCase().includes(q);
      });
    }
    return rows;
  }, [findings, fixesOnly, severityFilter, search, lang]);

  const filtersActive = fixesOnly || severityFilter !== "" || search.trim() !== "" || status !== "open";

  return (
    <div className="space-y-5">
      {!embedded && (
        <div>
          <h1 className="text-xl font-semibold text-text">{t("nav.painPoints")}</h1>
          <p className="mt-0.5 text-sm text-muted">{t("findings.pageSubtitle")}</p>
        </div>
      )}

      <CorrelationInsights />

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {TABS.map((c) => {
          const counts = summary?.[c];
          const total = counts ? counts.critical + counts.warning + counts.info : null;
          const Icon = TAB_ICON[c as keyof typeof TAB_ICON];
          const active = tab === c;
          return (
            <button
              key={c}
              onClick={() => setTab(c)}
              className={`rounded-xl border p-4 text-start transition-colors ${
                active ? "border-accent bg-accent/6" : "border-border bg-surface hover:border-accent/40"
              }`}
            >
              <div className="mb-2 flex items-center justify-between">
                <span className={`flex h-8 w-8 items-center justify-center rounded-lg ${active ? "bg-accent/15 text-accent" : "bg-surface2 text-muted"}`}>
                  <Icon size={16} strokeWidth={2} />
                </span>
                <span className="font-data text-xl font-semibold text-text">{total ?? "—"}</span>
              </div>
              <div className={`text-sm font-medium ${active ? "text-accent" : "text-text"}`}>{t(`category.${c}`)}</div>
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-surface p-2.5">
        <div className="relative min-w-[220px] flex-1">
          <Search size={14} strokeWidth={2} className="pointer-events-none absolute start-3 top-1/2 -translate-y-1/2 text-muted" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t("findings.searchPlaceholder")}
            className="w-full rounded-lg border border-border bg-bg py-2 ps-9 pe-3 text-sm text-text placeholder:text-muted outline-none focus:border-accent"
          />
        </div>
        <select
          value={severityFilter}
          onChange={(e) => setSeverityFilter(e.target.value as Severity | "")}
          className="rounded-lg border border-border bg-bg px-2.5 py-2 text-sm text-text outline-none focus:border-accent"
        >
          <option value="">{t("findings.severityAll")}</option>
          {SEVERITIES.map((s) => (
            <option key={s} value={s}>
              {t(`severity.${s}`)}
            </option>
          ))}
        </select>
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value as StatusFilter)}
          className="rounded-lg border border-border bg-bg px-2.5 py-2 text-sm text-text outline-none focus:border-accent"
        >
          <option value="open">{t("findings.statusOpen")}</option>
          <option value="resolved">{t("findings.statusResolved")}</option>
          <option value="">{t("findings.statusAll")}</option>
        </select>
        {tabFixCount > 0 && (
          <button
            onClick={() => setFixesOnly((v) => !v)}
            className={`flex items-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition-colors ${
              fixesOnly ? "border-ok/50 bg-ok/10 text-ok" : "border-border text-muted hover:border-ok/40 hover:text-ok"
            }`}
            title={t("findings.fixAvailableCount").replace("{count}", String(tabFixCount))}
          >
            <Wrench size={12} strokeWidth={2.25} />
            {t("findings.fixesOnlyToggle").replace("{count}", String(tabFixCount))}
          </button>
        )}
        {filtersActive && (
          <button
            onClick={() => {
              setFixesOnly(false);
              setSeverityFilter("");
              setSearch("");
              setStatus("open");
            }}
            className="text-xs font-medium text-muted hover:text-accent"
          >
            {t("findings.clearFilters")}
          </button>
        )}
      </div>

      {error && <p className="text-muted">{t("common.error")}</p>}
      {!error && !findings && <Loading />}
      {findings && findings.length === 0 && <p className="text-muted">{t("findings.empty")}</p>}
      {findings && findings.length > 0 && displayedFindings.length === 0 && (
        <p className="text-muted">{t("findings.fixesOnlyEmpty")}</p>
      )}

      <div className="space-y-3">
        {displayedFindings.map((f) => (
          <FindingCard key={f.id} finding={f} onResolved={handleResolved} />
        ))}
      </div>
    </div>
  );
}
