import { useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, Database, Search, Zap } from "lucide-react";

import { api } from "../api/client";
import type { Finding, QuerySample, Severity } from "../api/types";
import { QueryDetailDrawer } from "../components/QueryDetailDrawer";
import { SeverityBadge } from "../components/SeverityBadge";
import { useI18n } from "../i18n/I18nContext";
import { relativeTime } from "../utils/time";
import { inferQueryType, shortId } from "../utils/queryDisplay";
import { Loading } from "../components/Loading";

const SEVERITY_RANK: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };
const SEVERITIES: Severity[] = ["critical", "warning", "info"];
const PAGE_SIZE = 10;

// "Severity" (default, unchanged behavior) surfaces whatever's riskiest to
// correctness/stability first. "Impact" is a different, deliberately
// independent lens - it ranks by total_cpu_ms, cumulative CPU time since
// each query's plan was cached (see QuerySample.total_cpu_ms), which
// surfaces what's costing the SERVER the most overall regardless of
// severity. A query with zero flagged findings can still be the single
// biggest CPU consumer purely by running constantly - Impact mode is how a
// DBA finds that one, which Severity mode alone would bury under "no
// issues" at the bottom of the list.
type SortMode = "severity" | "impact";

// Logical (RTL-aware) start-side border accent, matching the severity tokens
// used everywhere else - this is the fix for "can't tell which query needs
// attention just by looking at the list."
const ROW_ACCENT: Record<Severity, string> = {
  critical: "border-s-critical",
  warning: "border-s-warning",
  info: "border-s-accent",
};

export function QueryAnalysis({ embedded = false }: { embedded?: boolean }) {
  const { t, lang } = useI18n();
  const [queries, setQueries] = useState<QuerySample[] | null>(null);
  const [findings, setFindings] = useState<Finding[]>([]);
  // The list used to expand a row in place with the full SQL text + plan +
  // findings all stacked underneath it - browsing a
  // few queries meant a lot of scrolling up and down past content already
  // seen. Selecting a query now opens QueryDetailDrawer as an overlay
  // instead, so the list itself stays put and short.
  const [selectedQuery, setSelectedQuery] = useState<QuerySample | null>(null);
  const [error, setError] = useState(false);
  const [search, setSearch] = useState("");
  const [severityFilter, setSeverityFilter] = useState<Severity | "">("");
  const [databaseFilter, setDatabaseFilter] = useState("");
  const [sortMode, setSortMode] = useState<SortMode>("severity");
  const [page, setPage] = useState(0);

  useEffect(() => {
    Promise.all([api.getQueries(50), api.getFindings({ category: "query_analysis", status: "open" })])
      .then(([q, f]) => {
        setQueries(q);
        setFindings(f);
      })
      .catch(() => setError(true));
  }, []);

  function findingsFor(hash: string) {
    return findings.filter((f) => f.raw_data?.query_hash === hash);
  }

  function worstSeverity(list: Finding[]): Severity | null {
    if (list.length === 0) return null;
    return list.reduce<Severity>(
      (worst, f) => (SEVERITY_RANK[f.severity] < SEVERITY_RANK[worst] ? f.severity : worst),
      list[0].severity
    );
  }

  // Shared between the list (PainPoints.tsx uses the same shape of update
  // for its own findings state) so resolving a finding from inside the
  // drawer's Findings tab is reflected immediately, both in the drawer
  // itself (re-derived from this same `findings` state) and in the list's
  // severity badges/sort order behind it.
  function handleResolved(id: number) {
    setFindings((prev) => prev.filter((f) => f.id !== id));
  }

  const databases = useMemo(() => {
    if (!queries) return [];
    return Array.from(new Set(queries.map((q) => q.database_name).filter((d): d is string => !!d))).sort();
  }, [queries]);

  // Worst-first ordering, so anything critical surfaces at the top instead
  // of being buried in a recency-sorted list; filters run before pagination.
  const filteredQueries = useMemo(() => {
    if (!queries) return [];
    let rows = queries;
    if (databaseFilter) rows = rows.filter((q) => q.database_name === databaseFilter);
    if (severityFilter) rows = rows.filter((q) => worstSeverity(findingsFor(q.query_hash)) === severityFilter);
    const query = search.trim().toLowerCase();
    if (query) {
      rows = rows.filter(
        (q) => q.sql_text.toLowerCase().includes(query) || q.query_hash.toLowerCase().includes(query)
      );
    }
    if (sortMode === "impact") {
      // Nulls (never captured a total_cpu_ms - shouldn't normally happen,
      // but the column is nullable) sort last rather than first, so a
      // handful of incomplete rows don't drown out genuinely high-impact
      // queries at the top of the list.
      return [...rows].sort((a, b) => (b.total_cpu_ms ?? -1) - (a.total_cpu_ms ?? -1));
    }
    return [...rows].sort((a, b) => {
      const sa = worstSeverity(findingsFor(a.query_hash));
      const sb = worstSeverity(findingsFor(b.query_hash));
      const ra = sa ? SEVERITY_RANK[sa] : 99;
      const rb = sb ? SEVERITY_RANK[sb] : 99;
      return ra - rb;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queries, findings, databaseFilter, severityFilter, search, sortMode]);

  useEffect(() => {
    setPage(0);
  }, [databaseFilter, severityFilter, search]);

  if (error) return <p className="text-muted">{t("common.error")}</p>;
  if (!queries) return <Loading />;

  const totalPages = Math.max(1, Math.ceil(filteredQueries.length / PAGE_SIZE));
  const pageRows = filteredQueries.slice(page * PAGE_SIZE, page * PAGE_SIZE + PAGE_SIZE);
  const filtersActive = search.trim() !== "" || severityFilter !== "" || databaseFilter !== "";

  return (
    <div className="space-y-4">
      {!embedded && (
        <div>
          <h1 className="text-xl font-semibold text-text">{t("nav.queryAnalysis")}</h1>
          <p className="mt-0.5 text-sm text-muted">{t("queries.pageSubtitle")}</p>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-surface p-2.5">
        <div className="relative min-w-[220px] flex-1">
          <Search size={14} strokeWidth={2} className="pointer-events-none absolute start-3 top-1/2 -translate-y-1/2 text-muted" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t("queries.searchPlaceholder")}
            className="w-full rounded-lg border border-border bg-bg py-2 ps-9 pe-3 text-sm text-text placeholder:text-muted outline-none focus:border-accent"
          />
        </div>
        {databases.length > 1 && (
          <select
            value={databaseFilter}
            onChange={(e) => setDatabaseFilter(e.target.value)}
            className="rounded-lg border border-border bg-bg px-2.5 py-2 text-sm text-text outline-none focus:border-accent"
          >
            <option value="">{t("queries.databaseAll")}</option>
            {databases.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        )}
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
        {filtersActive && (
          <button
            onClick={() => {
              setSearch("");
              setSeverityFilter("");
              setDatabaseFilter("");
            }}
            className="text-xs font-medium text-muted hover:text-accent"
          >
            {t("findings.clearFilters")}
          </button>
        )}
        <div className="ms-auto flex items-center gap-1.5">
          <span className="text-xs text-muted">{t("queries.sortBy")}</span>
          <div className="flex rounded-lg border border-border bg-bg p-0.5">
            <button
              onClick={() => setSortMode("severity")}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                sortMode === "severity" ? "bg-accent/15 text-accent" : "text-muted hover:text-text"
              }`}
            >
              {t("queries.sortSeverity")}
            </button>
            <button
              onClick={() => setSortMode("impact")}
              className={`flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                sortMode === "impact" ? "bg-accent/15 text-accent" : "text-muted hover:text-text"
              }`}
              title={t("queries.totalCpuHint")}
            >
              <Zap size={11} strokeWidth={2.25} />
              {t("queries.sortImpact")}
            </button>
          </div>
        </div>
        <span className="font-data text-xs text-muted">
          {t("queries.showingCount").replace("{shown}", String(filteredQueries.length)).replace("{total}", String(queries.length))}
        </span>
      </div>

      {filteredQueries.length === 0 ? (
        <p className="text-muted">{t("queries.none")}</p>
      ) : (
        <>
          <div className="space-y-2">
            {pageRows.map((q) => {
              const related = findingsFor(q.query_hash);
              const severity = worstSeverity(related);
              return (
                <button
                  key={q.query_hash}
                  onClick={() => setSelectedQuery(q)}
                  className={`flex w-full flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface border-s-4 px-4 py-3 text-start transition-colors hover:border-accent/40 hover:bg-surface2 ${
                    severity ? ROW_ACCENT[severity] : "border-s-transparent"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-3">
                    {severity ? <SeverityBadge severity={severity} /> : (
                      <span className="rounded border border-border bg-surface2 px-2 py-0.5 text-xs text-muted">{t("queries.clean")}</span>
                    )}
                    <span className="font-data text-xs text-muted">{shortId(q.query_hash)}</span>
                    <span className="truncate font-data text-sm text-text/90">
                      {q.sql_text.replace(/\s+/g, " ").slice(0, 70)}
                    </span>
                  </span>
                  <span className="flex shrink-0 items-center gap-3 font-data text-xs text-muted">
                    {q.database_name && (
                      <span className="hidden items-center gap-1 sm:flex">
                        <Database size={11} strokeWidth={2} />
                        {q.database_name}
                      </span>
                    )}
                    <span className="hidden rounded border border-border px-1.5 py-0.5 md:inline">{inferQueryType(q.sql_text)}</span>
                    <span className="hidden lg:inline" title={sortMode === "impact" ? t("queries.totalCpuHint") : undefined}>
                      {sortMode === "impact"
                        ? `${t("queries.totalCpu")}: ${q.total_cpu_ms != null ? Math.round(q.total_cpu_ms).toLocaleString() : "—"} ms`
                        : `${t("queries.avgDuration")}: ${q.avg_duration_ms?.toFixed(0) ?? "—"} ms`}
                    </span>
                    <span>{relativeTime(q.captured_at, t)}</span>
                    <ChevronRight
                      size={14}
                      strokeWidth={2.25}
                      className={`shrink-0 text-muted ${lang === "ar" ? "rotate-180" : ""}`}
                    />
                  </span>
                </button>
              );
            })}
          </div>

          {totalPages > 1 && (
            <div className="flex items-center justify-between border-t border-border pt-3">
              <span className="text-xs text-muted">
                {t("queries.pageInfo").replace("{page}", String(page + 1)).replace("{total}", String(totalPages))}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  disabled={page === 0}
                  aria-label={t("queries.prevPage")}
                  className="flex h-8 w-8 items-center justify-center rounded-lg border border-border text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-40"
                >
                  {lang === "ar" ? <ChevronRight size={14} strokeWidth={2.25} /> : <ChevronLeft size={14} strokeWidth={2.25} />}
                </button>
                <button
                  onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                  disabled={page >= totalPages - 1}
                  aria-label={t("queries.nextPage")}
                  className="flex h-8 w-8 items-center justify-center rounded-lg border border-border text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-40"
                >
                  {lang === "ar" ? <ChevronLeft size={14} strokeWidth={2.25} /> : <ChevronRight size={14} strokeWidth={2.25} />}
                </button>
              </div>
            </div>
          )}
        </>
      )}

      {selectedQuery && (
        <QueryDetailDrawer
          query={selectedQuery}
          findings={findingsFor(selectedQuery.query_hash)}
          onClose={() => setSelectedQuery(null)}
          onResolved={handleResolved}
        />
      )}
    </div>
  );
}
