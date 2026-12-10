import { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Layers, Link2, Wrench } from "lucide-react";

import { api } from "../api/client";
import type { Finding, FindingCorrelation } from "../api/types";
import { useI18n } from "../i18n/I18nContext";
import { useFleet } from "./estate/FleetContext";
import { EngineIcon } from "./fleet/visuals";

import { FindingCard } from "./FindingCard";

const SEVERITY_DOT: Record<string, string> = {
  critical: "bg-critical",
  warning: "bg-warning",
  info: "bg-accent",
};

// Fetches ALL open findings (not just whichever category tab the page
// happens to be on) so a correlation group's related_finding_ids can be
// resolved regardless of which tab the user is viewing - correlation rules
// (engine/analyzers/correlation.py) currently only ever group "immediate"
// findings, but this stays correct even if that changes later.
export function CorrelationInsights({ server, scope }: { server?: string; scope?: "all" } = {}) {
  const { t, lang } = useI18n();
  const [correlations, setCorrelations] = useState<FindingCorrelation[]>([]);
  const [findingsById, setFindingsById] = useState<Map<number, Finding>>(new Map());
  const [expanded, setExpanded] = useState<number | null>(null);
  const [showAll, setShowAll] = useState(false);
  const { nodes } = useFleet();
  const kindOf = new Map((nodes ?? []).map((n) => [n.name, n] as const));
  const compact = scope === "all";  // the estate list: short narratives, worst groups first, the rest on request
  const LIMIT = 6;

  useEffect(() => {
    const wide = Boolean(server || scope);  // other databases' findings live in the estate-wide list
    Promise.all([api.getCorrelations({ server, scope }), api.getFindings({ status: "open", ...(wide ? { scope: "all" as const } : {}) })])
      .then(([correlationRows, findingRows]) => {
        setCorrelations(correlationRows);
        setFindingsById(new Map(findingRows.map((f) => [f.id, f])));
      })
      .catch(() => {});
  }, [server, scope]);

  if (correlations.length === 0) return null;

  return (
    <div className="overflow-hidden rounded-xl border border-border bg-surface">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <Link2 size={15} strokeWidth={2.25} className="text-accent" />
        <h2 className="text-[15px] font-semibold text-text">{t("correlations.title")}</h2>
      </div>
      <div className="space-y-3 p-4">
        <p className="-mt-1 text-sm text-muted">{t("correlations.subtitle")}</p>
        {(compact && !showAll ? correlations.slice(0, LIMIT) : correlations).map((c) => {
          const title = lang === "ar" ? c.title_ar : c.title_en;
          const narrative = lang === "ar" ? c.narrative_ar : c.narrative_en;
          const related = c.related_finding_ids.map((id) => findingsById.get(id)).filter((f): f is Finding => !!f);
          const fixCount = related.filter((f) => f.fix_sql).length;
          const isOpen = expanded === c.id;

          return (
            <div key={c.id} className="rounded-lg border border-accent/25 bg-surface p-3.5">
              <div className="mb-1.5 flex items-center gap-2">
                <span className={`h-2 w-2 shrink-0 rounded-full ${SEVERITY_DOT[c.severity] ?? "bg-muted"}`} />
                <h3 className="text-sm font-semibold text-text">{title}</h3>
                {c.server_name && (scope === "all" || c.server_name === "estate") && (() => {
                  const owner = kindOf.get(c.server_name);
                  return (
                    <span className="inline-flex items-center gap-1 rounded-md border border-border bg-surface2 px-1.5 py-0.5 text-[12px] font-medium text-muted">
                      {c.server_name === "estate" ? <Layers size={12} aria-hidden="true" />
                        : owner && <EngineIcon kind={owner.kind} family={owner.family} size={12} />}
                      <span dir="auto">{c.server_name === "estate" ? t("correlations.estate") : c.server_name}</span>
                      {owner && <span className="text-muted/80">· {owner.kind_label}</span>}
                    </span>
                  );
                })()}
                <span className="ms-auto font-data text-[11px] text-muted">
                  {c.related_finding_ids.length} {t("correlations.relatedCount")}
                </span>
              </div>
              <p className={`text-sm leading-relaxed text-text/90 ${compact && !isOpen ? "line-clamp-2" : ""}`}>{narrative}</p>

              {related.length > 0 && (
                <div className="mt-3">
                  <button
                    onClick={() => setExpanded(isOpen ? null : c.id)}
                    className="flex items-center gap-1.5 text-xs font-medium text-accent hover:underline"
                  >
                    {isOpen ? <ChevronDown size={13} strokeWidth={2.25} /> : <ChevronRight size={13} strokeWidth={2.25} />}
                    {isOpen ? t("correlations.hideRelated") : t("correlations.showRelated")}
                    {fixCount > 0 && (
                      <span className="inline-flex items-center gap-1 rounded border border-ok/40 bg-ok/10 px-1.5 py-0.5 font-data text-[12px] text-ok">
                        <Wrench size={10} strokeWidth={2.25} />
                        {t("findings.fixAvailableCount").replace("{count}", String(fixCount))}
                      </span>
                    )}
                  </button>
                  {isOpen && (
                    <div className="mt-2.5 space-y-2">
                      {related.map((f) => (
                        <FindingCard key={f.id} finding={f} />
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
        {compact && correlations.length > LIMIT && (
          <button type="button" onClick={() => setShowAll(!showAll)} className="text-xs font-medium text-accent hover:underline">
            {showAll ? t("correlations.showFewer") : t("correlations.showAll").replace("{n}", String(correlations.length))}
          </button>
        )}
      </div>
    </div>
  );
}
