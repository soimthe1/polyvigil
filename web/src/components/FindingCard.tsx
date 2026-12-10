import { useState } from "react";
import { Check, ChevronDown, Copy, History, Sparkles, Wrench } from "lucide-react";

import { api } from "../api/client";
import type { Finding } from "../api/types";
import { useI18n } from "../i18n/I18nContext";
import { useFleet } from "./estate/FleetContext";
import { relativeTime } from "../utils/time";

import { SeverityBadge } from "./SeverityBadge";

export function FixSqlBlock({ sql }: { sql: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(sql);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard API can fail silently in some contexts (e.g. non-HTTPS) -
      // nothing more useful to do than leave the text selectable.
    }
  }

  return (
    <div className="overflow-hidden rounded-lg border border-ok/35">
      <div className="flex items-center justify-between bg-ok/10 px-3 py-1.5">
        <span className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-wider text-ok">
          <Wrench size={11} strokeWidth={2.25} />
          {t("findings.fixReadyToRun")}
        </span>
        <button
          onClick={copy}
          className="flex items-center gap-1 rounded border border-ok/40 bg-bg/40 px-2 py-0.5 text-[12px] font-medium text-ok transition-colors hover:bg-ok/20"
        >
          {copied ? <Check size={11} strokeWidth={2.5} /> : <Copy size={11} strokeWidth={2.25} />}
          {copied ? t("findings.fixCopied") : t("findings.fixCopy")}
        </button>
      </div>
      <pre className="scroll-thin m-0 overflow-x-auto whitespace-pre-wrap bg-bg p-3 font-data text-xs text-text/90">{sql}</pre>
      <p className="border-t border-ok/20 bg-ok/5 px-3 py-1.5 text-[11px] text-muted">{t("findings.fixReviewNote")}</p>
    </div>
  );
}

export function FindingCard({ finding, onResolved }: { finding: Finding; onResolved?: (id: number) => void }) {
  const { t, lang } = useI18n();
  const { role } = useFleet();
  const canResolve = role === "admin" || role === "operator";
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const title = lang === "ar" ? finding.title_ar : finding.title_en;
  const description = lang === "ar" ? finding.description_ar : finding.description_en;
  const recommendation = lang === "ar" ? finding.recommendation_ar : finding.recommendation_en;

  async function resolve() {
    setBusy(true);
    try {
      await api.resolveFinding(finding.id);
      onResolved?.(finding.id);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-xl border border-border bg-surface p-4">
      <div className="flex items-start justify-between gap-3 mb-2.5">
        <div className="space-y-1.5 min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <SeverityBadge severity={finding.severity} />
            {finding.is_regression && (
              // Loudly distinct from every other badge here on purpose - a
              // finding_key that already went through detect -> fix ->
              // resolved and is back again is a materially different signal
              // than "first time we've seen this," and "resolved" in the
              // history easily reads as "handled" without this.
              <span
                className="inline-flex items-center gap-1 rounded border border-warning/40 bg-warning/10 px-2 py-0.5 text-[12px] font-medium text-warning"
                title={
                  finding.previous_resolution_at
                    ? `${t("findings.regressionBadge")} - ${t("findings.regressionDetail").replace("{time}", relativeTime(finding.previous_resolution_at, t))}`
                    : t("findings.regressionBadge")
                }
              >
                <History size={11} strokeWidth={2.25} />
                {t("findings.regressionBadge")}
              </span>
            )}
            {finding.fix_sql && (
              // At-a-glance signal for long lists (Findings page can easily
              // have 100+ warnings) - without this, spotting which few
              // findings have a fix means opening/reading every single card.
              <span
                className="inline-flex items-center rounded border border-ok/40 bg-ok/10 px-1.5 py-0.5 text-ok"
                title={t("findings.fixAvailableHint")}
              >
                <Wrench size={11} strokeWidth={2.25} />
              </span>
            )}
            {finding.narrative_source === "llm" ? (
              <span className="inline-flex items-center gap-1 rounded border border-accent/40 bg-accent/10 px-2 py-0.5 text-[12px] font-medium text-accent">
                <Sparkles size={10} strokeWidth={2.25} />
                {t("findings.narrativeLlm")}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded border border-border bg-surface2 px-2 py-0.5 text-[12px] font-medium text-muted">
                {t("findings.narrativeTemplate")}
              </span>
            )}
          </div>
          <h3 className="text-[15px] font-semibold text-text">{title}</h3>
        </div>
        {finding.status === "open" ? (!canResolve ? null :
          <button
            onClick={resolve}
            disabled={busy}
            className="shrink-0 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-50"
          >
            {t("findings.resolve")}
          </button>
        ) : (
          <span className="shrink-0 rounded-lg border border-ok/40 bg-ok/10 px-3 py-1.5 text-xs text-ok">{t("findings.resolved")}</span>
        )}
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[1fr_280px]">
        <div className="space-y-3 min-w-0">
          <p className="text-sm leading-relaxed text-text/90">{description}</p>
          {finding.fix_sql && <FixSqlBlock sql={finding.fix_sql} />}
        </div>

        {recommendation && (
          <div className="rounded-lg border border-accentDim bg-accent/5 p-3 h-fit">
            <div className="mb-1 flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-wider text-accent">
              <Sparkles size={11} strokeWidth={2.25} />
              {t("findings.recommendation")}
            </div>
            <p className="text-sm leading-relaxed text-text/90">{recommendation}</p>
          </div>
        )}
      </div>

      <div className="mt-3 border-t border-border pt-2.5">
        <button
          onClick={() => setExpanded((v) => !v)}
          className="flex items-center gap-1 text-xs font-medium text-muted transition-colors hover:text-accent"
        >
          <ChevronDown size={13} strokeWidth={2.25} className={`transition-transform ${expanded ? "rotate-180" : ""}`} />
          {expanded ? t("findings.hideDetails") : t("findings.viewDetails")}
        </button>
        {expanded && (
          <dl className="mt-2.5 grid grid-cols-2 gap-x-4 gap-y-1.5 font-data text-[12px] text-muted sm:grid-cols-4">
            <div>
              <dt className="text-muted/70">{t("findings.detectedAt")}</dt>
              <dd className="text-text/80">{relativeTime(finding.detected_at, t)}</dd>
            </div>
            <div>
              <dt className="text-muted/70">{t("findings.lastSeenAt")}</dt>
              <dd className="text-text/80">{relativeTime(finding.last_seen_at, t)}</dd>
            </div>
            <div>
              <dt className="text-muted/70">{t("category.label")}</dt>
              <dd className="text-text/80">{t(`category.${finding.category}`)}</dd>
            </div>
            <div className="min-w-0">
              <dt className="text-muted/70">{t("findings.findingKey")}</dt>
              <dd className="truncate text-text/80" title={finding.finding_key}>{finding.finding_key}</dd>
            </div>
            {finding.baseline_metric_value != null && (
              <div>
                <dt className="text-muted/70">{t("findings.baselineValue")}</dt>
                <dd className="text-text/80">
                  {finding.baseline_metric_value.toFixed(2)}
                  {finding.metric_unit ? ` ${finding.metric_unit}` : ""}
                </dd>
              </div>
            )}
            {finding.is_regression && finding.previous_resolution_at && (
              <div className="min-w-0 sm:col-span-2">
                <dt className="text-muted/70">{t("findings.regressionBadge")}</dt>
                <dd className="text-warning/90">
                  {t("findings.regressionDetail").replace("{time}", relativeTime(finding.previous_resolution_at, t))}
                </dd>
              </div>
            )}
          </dl>
        )}
      </div>
    </div>
  );
}
