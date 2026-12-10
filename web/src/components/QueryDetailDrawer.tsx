import { useEffect, useState } from "react";
import { Check, Copy, Database, Info, Sparkles, Wand2, X } from "lucide-react";

import { api } from "../api/client";
import type { Finding, QuerySample, Severity } from "../api/types";
import { useI18n } from "../i18n/I18nContext";
import { relativeTime } from "../utils/time";

import { inferQueryType, shortId } from "../utils/queryDisplay";

import { FindingCard } from "./FindingCard";
import { PlanHotspotView } from "./PlanHotspotView";
import { SeverityBadge } from "./SeverityBadge";

// Side-sheet replacing the old "expand the row in place" pattern. Opening a query used to unfold a full SQL block + the whole
// plan hotspot view + every related finding, all stacked in the same column
// as the list itself - browsing more than one or two queries meant a lot of
// scrolling up and down past content you'd already seen. This is a fixed
// overlay instead: the list stays put and scrollable on its own, and the
// query's own detail is organized into tabs so each one is short on its own
// rather than one long page.
const SEVERITY_RANK: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };

type TabKey = "overview" | "sql" | "plan" | "findings";

function CopyButton({ text }: { text: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          setTimeout(() => setCopied(false), 2000);
        } catch {
          // clipboard can fail silently in some contexts - nothing more to do
        }
      }}
      className="flex items-center gap-1 rounded border border-border px-2 py-0.5 text-[12px] font-medium text-muted transition-colors hover:border-accent hover:text-accent"
    >
      {copied ? <Check size={11} strokeWidth={2.5} /> : <Copy size={11} strokeWidth={2.25} />}
      {copied ? t("findings.fixCopied") : t("findings.fixCopy")}
    </button>
  );
}

function MetricTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-border bg-surface2 p-3" title={hint}>
      <div className="mb-1 text-[11px] font-medium uppercase tracking-wider text-muted">{label}</div>
      <div className="font-data text-lg text-text">{value}</div>
    </div>
  );
}

type ExplainState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "done"; answer: string; source: "llm" | "unavailable" }
  | { status: "error" };

// On-demand "explain this query" AI action.
// Deliberately NOT auto-fetched when the drawer/tab opens - the button is
// the trigger, so opening a query's details never itself costs an LLM call.
// Self-contained state rather than routed through useAskAi()/AiPanel: that
// hook's state is per-instance (see the hook's own docstring), so a second
// call site never surfaces its answer in the docked assistant anyway -
// simplest correct option is a panel that owns its own request here.
function ExplainQueryCard({ queryHash }: { queryHash: string }) {
  const { t, lang } = useI18n();
  const [state, setState] = useState<ExplainState>({ status: "idle" });

  async function explain() {
    setState({ status: "loading" });
    try {
      const result = await api.explainQuery(queryHash, lang);
      setState({ status: "done", answer: result.answer, source: result.source });
    } catch {
      setState({ status: "error" });
    }
  }

  if (state.status === "idle") {
    return (
      <button
        onClick={explain}
        className="flex w-full items-center justify-center gap-2 rounded-lg border border-dashed border-accentDim bg-accent/5 px-4 py-3 text-sm font-medium text-accent transition-colors hover:bg-accent/10"
      >
        <Wand2 size={15} strokeWidth={2.25} />
        {t("queries.explainButton")}
      </button>
    );
  }

  return (
    <div className="rounded-lg border border-accentDim bg-accent/6 p-3.5">
      <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
        <span className="flex items-center gap-1 text-[12px] font-semibold uppercase tracking-wider text-accent">
          <Wand2 size={12} strokeWidth={2.25} />
          {t("queries.explainButton")}
        </span>
        {state.status === "done" && state.source === "unavailable" && (
          <span className="rounded border border-border bg-surface2 px-1.5 py-0.5 text-[11px] font-medium text-muted">
            {t("ask.unavailableTag")}
          </span>
        )}
      </div>
      {state.status === "loading" && <p className="text-sm text-muted">{t("queries.explainLoading")}</p>}
      {state.status === "error" && <p className="text-sm text-critical">{t("ask.error")}</p>}
      {state.status === "done" && (
        <>
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-text/90">{state.answer}</p>
          {state.source === "llm" && <p className="mt-2 text-[12px] text-muted">{t("ask.disclaimer")}</p>}
        </>
      )}
    </div>
  );
}

// The one thing the old view made you hunt for by clicking around: what's
// actually wrong here and what should I do about it. Always visible, right
// under the header, regardless of which tab is active - this is the "smart
// assistant verdict" the UI was missing.
function TopIssueBanner({ findings, onViewAll }: { findings: Finding[]; onViewAll: () => void }) {
  const { t, lang } = useI18n();

  if (findings.length === 0) {
    return (
      <div className="mx-5 mt-4 rounded-lg border border-ok/35 bg-ok/8 px-3.5 py-2.5 text-sm text-text/90">
        {t("queries.none")}
      </div>
    );
  }

  const top = findings.reduce<Finding>(
    (worst, f) => (SEVERITY_RANK[f.severity] < SEVERITY_RANK[worst.severity] ? f : worst),
    findings[0]
  );
  const title = lang === "ar" ? top.title_ar : top.title_en;
  const recommendation = lang === "ar" ? top.recommendation_ar : top.recommendation_en;
  const rest = findings.length - 1;

  return (
    <div className="mx-5 mt-4 rounded-lg border border-accentDim bg-accent/6 p-3.5">
      <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
        <span className="flex items-center gap-1 text-[12px] font-semibold uppercase tracking-wider text-accent">
          <Sparkles size={12} strokeWidth={2.25} />
          {t("queries.topIssueTitle")}
        </span>
        <SeverityBadge severity={top.severity} />
        {top.narrative_source === "llm" && (
          <span className="inline-flex items-center gap-1 rounded border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-[11px] font-medium text-accent">
            {t("findings.narrativeLlm")}
          </span>
        )}
      </div>
      <p className="text-sm font-medium text-text">{title}</p>
      {recommendation && <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-text/80">{recommendation}</p>}
      {rest > 0 && (
        <button onClick={onViewAll} className="mt-2 text-xs font-medium text-accent hover:underline">
          {t("queries.topIssueMoreCount").replace("{count}", String(rest))}
        </button>
      )}
    </div>
  );
}

export function QueryDetailDrawer({
  query,
  findings,
  onClose,
  onResolved,
}: {
  query: QuerySample;
  findings: Finding[];
  onClose: () => void;
  onResolved: (id: number) => void;
}) {
  const { t, lang } = useI18n();
  const [tab, setTab] = useState<TabKey>("overview");

  useEffect(() => {
    setTab("overview");
  }, [query.query_hash]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    document.addEventListener("keydown", onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
    };
  }, [onClose]);

  const worst = findings.reduce<Severity | null>(
    (acc, f) => (acc === null || SEVERITY_RANK[f.severity] < SEVERITY_RANK[acc] ? f.severity : acc),
    null
  );
  const lines = query.sql_text.split("\n");

  const TABS: { key: TabKey; label: string }[] = [
    { key: "overview", label: t("queries.tabOverview") },
    { key: "sql", label: t("queries.tabQueryText") },
    { key: "plan", label: t("queries.tabPlan") },
    { key: "findings", label: `${t("queries.tabFindings")} (${findings.length})` },
  ];

  return (
    <div
      className="drawer-backdrop fixed inset-0 z-40 flex justify-end bg-bg/60 backdrop-blur-[2px]"
      onClick={onClose}
      role="presentation"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        className="drawer-panel flex h-full w-full max-w-3xl flex-col border-s border-border bg-surface shadow-elevated"
      >
        <div className="flex items-center justify-between gap-3 border-b border-border px-5 py-4">
          <div className="flex min-w-0 items-center gap-2.5">
            {worst ? (
              <SeverityBadge severity={worst} />
            ) : (
              <span className="rounded border border-border bg-surface2 px-2 py-0.5 text-xs text-muted">{t("queries.clean")}</span>
            )}
            <span className="font-data text-xs text-muted">{shortId(query.query_hash)}</span>
            <span className="hidden rounded border border-border px-1.5 py-0.5 font-data text-[12px] text-muted sm:inline">
              {inferQueryType(query.sql_text)}
            </span>
            {query.database_name && (
              <span className="hidden items-center gap-1 font-data text-xs text-muted md:flex">
                <Database size={11} strokeWidth={2} />
                {query.database_name}
              </span>
            )}
          </div>
          <button
            onClick={onClose}
            aria-label={t("queries.closeDrawerAria")}
            title={t("queries.closeDrawerAria")}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface2 hover:text-text"
          >
            <X size={18} strokeWidth={2} />
          </button>
        </div>

        <TopIssueBanner findings={findings} onViewAll={() => setTab("findings")} />

        <div className="mt-3 flex gap-1 border-b border-border px-5">
          {TABS.map((tb) => (
            <button
              key={tb.key}
              onClick={() => setTab(tb.key)}
              className={`relative px-3 py-2.5 text-sm font-medium transition-colors ${
                tab === tb.key ? "text-accent" : "text-muted hover:text-text"
              }`}
            >
              {tb.label}
              {tab === tb.key && <span className="absolute inset-x-0 -bottom-px h-0.5 rounded-full bg-accent" />}
            </button>
          ))}
        </div>

        <div className="scroll-thin flex-1 overflow-y-auto p-5">
          {tab === "overview" && (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
                <MetricTile label={t("queries.avgDuration")} value={query.avg_duration_ms != null ? `${query.avg_duration_ms.toFixed(0)} ms` : "—"} />
                <MetricTile label={t("queries.avgCpu")} value={query.avg_cpu_ms != null ? `${query.avg_cpu_ms.toFixed(0)} ms` : "—"} />
                <MetricTile label={t("queries.avgReads")} value={query.avg_logical_reads != null ? query.avg_logical_reads.toFixed(0) : "—"} />
                <MetricTile label={t("queries.executions")} value={query.execution_count != null ? String(query.execution_count) : "—"} />
                <MetricTile
                  label={t("queries.totalCpu")}
                  value={query.total_cpu_ms != null ? `${Math.round(query.total_cpu_ms).toLocaleString()} ms` : "—"}
                  hint={t("queries.totalCpuHint")}
                />
              </div>
              <p className="flex items-center gap-1.5 text-xs text-muted">
                <Info size={12} strokeWidth={2} />
                {t("queries.lastCaptured")}: {relativeTime(query.captured_at, t)}
              </p>

              {/* key forces a fresh instance (and thus fresh idle state) whenever
                  the drawer is reused for a different query, matching the tab-reset
                  effect above - otherwise a stale answer for the PREVIOUS query would
                  stay visible right after switching queries. */}
              <ExplainQueryCard key={query.query_hash} queryHash={query.query_hash} />

              <div>
                <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">{t("queries.relatedFindings")}</h4>
                {findings.length === 0 ? (
                  <p className="text-sm text-muted">{t("queries.none")}</p>
                ) : (
                  <div className="space-y-1.5">
                    {findings.map((f) => (
                      <button
                        key={f.id}
                        onClick={() => setTab("findings")}
                        className="flex w-full items-center gap-2.5 rounded-lg border border-border bg-surface2 px-3 py-2 text-start transition-colors hover:border-accent/40"
                      >
                        <SeverityBadge severity={f.severity} />
                        <span className="min-w-0 flex-1 truncate text-sm text-text/90">
                          {lang === "ar" ? f.title_ar : f.title_en}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {tab === "sql" && (
            <div className="overflow-hidden rounded-lg border border-border">
              <div className="flex items-center justify-between bg-surface2 px-3 py-1.5">
                <span className="text-[12px] font-semibold uppercase tracking-wider text-muted">{t("queries.sqlText")}</span>
                <CopyButton text={query.sql_text} />
              </div>
              <div className="scroll-thin overflow-x-auto bg-bg">
                <table className="w-full border-collapse font-data text-xs">
                  <tbody>
                    {lines.map((line, i) => (
                      <tr key={i}>
                        <td className="w-10 select-none px-3 py-0.5 text-end align-top text-muted/50">{i + 1}</td>
                        <td className="whitespace-pre px-2 py-0.5 text-text/90">{line || " "}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === "plan" && (
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">{t("plan.title")}</h4>
              <PlanHotspotView queryHash={query.query_hash} findings={findings} />
            </div>
          )}

          {tab === "findings" && (
            <div>
              {findings.length === 0 ? (
                <p className="text-sm text-muted">{t("queries.none")}</p>
              ) : (
                <div className="space-y-2">
                  {findings.map((f) => (
                    <FindingCard key={f.id} finding={f} onResolved={onResolved} />
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
