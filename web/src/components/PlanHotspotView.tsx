import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Copy, Info, Sparkles, Wrench } from "lucide-react";

import { api } from "../api/client";
import type { Finding, PlanGraphNode, QueryPlanResponse, Severity } from "../api/types";
import { useI18n } from "../i18n/I18nContext";

import { SeverityBadge } from "./SeverityBadge";

// Deliberately a small, indented-tree renderer, NOT a full plan-diagram
// (no zoom/pan/drag, no edges drawn as lines):
// "keep implementation deliberately small... do NOT attempt to recreate the
// full SSMS execution-plan viewer."
//
// UX pass: the previous version required the user to
// already know to click an operator before anything useful showed up - "the
// plan is there but it signifies nothing" was the exact complaint. Two
// changes address that: (1) the worst-severity operator is now selected
// automatically the moment the plan loads, so a recommendation is visible
// without any click at all, and (2) the tree and the selected operator's
// detail live side-by-side (not tree-then-scroll-down-to-findings), so
// clicking a different operator updates the answer in place instead of
// requiring a scroll.
const SEVERITY_RANK: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };

const NODE_ACCENT: Record<Severity, string> = {
  critical: "border-critical bg-critical/5",
  warning: "border-warning bg-warning/5",
  info: "border-accent bg-accent/5",
};

interface TreeNode extends PlanGraphNode {
  children: TreeNode[];
}

function buildTree(nodes: PlanGraphNode[]): TreeNode[] {
  const byId = new Map<string, TreeNode>();
  nodes.forEach((n) => {
    if (n.node_id != null) byId.set(n.node_id, { ...n, children: [] });
  });
  const roots: TreeNode[] = [];
  byId.forEach((node) => {
    if (node.parent_node_id != null && byId.has(node.parent_node_id)) {
      byId.get(node.parent_node_id)!.children.push(node);
    } else {
      roots.push(node);
    }
  });
  return roots;
}

function worstSeverityFor(findings: Finding[]): Severity | null {
  if (findings.length === 0) return null;
  return findings.reduce<Severity>(
    (worst, f) => (SEVERITY_RANK[f.severity] < SEVERITY_RANK[worst] ? f.severity : worst),
    findings[0].severity
  );
}

function OperatorRow({
  node,
  depth,
  findingsByNode,
  selectedNodeId,
  onSelect,
}: {
  node: TreeNode;
  depth: number;
  findingsByNode: Map<string, Finding[]>;
  selectedNodeId: string | null;
  onSelect: (nodeId: string) => void;
}) {
  const { t } = useI18n();
  const related = (node.node_id && findingsByNode.get(node.node_id)) || [];
  const severity = worstSeverityFor(related);
  const isSelected = selectedNodeId === node.node_id;

  return (
    <div>
      <button
        onClick={() => node.node_id && onSelect(node.node_id)}
        style={{ paddingInlineStart: `${depth * 20 + 12}px` }}
        // Every operator is now selectable (not just flagged ones) - see
        // OperatorDetail below, which shows raw cost/rows evidence for a
        // clean operator instead of the click doing nothing.
        className={`flex w-full cursor-pointer items-center gap-2 border-s-4 py-1.5 pe-3 text-start transition-colors hover:bg-surface2 ${
          severity ? NODE_ACCENT[severity] : "border-transparent"
        } ${isSelected ? "bg-surface2 ring-1 ring-inset ring-accent/40" : ""}`}
      >
        {severity && <AlertTriangle size={13} strokeWidth={2.25} className="shrink-0 text-critical" />}
        <span className="font-data text-xs font-semibold text-text">{node.physical_op || "?"}</span>
        {node.logical_op && node.logical_op !== node.physical_op && (
          <span className="font-data text-[12px] text-muted">({node.logical_op})</span>
        )}
        {node.object_label && <span className="truncate font-data text-[12px] text-muted">{node.object_label}</span>}
        <span className="ms-auto flex shrink-0 items-center gap-2 font-data text-[12px] text-muted">
          {node.estimated_rows != null && (
            <span>
              ~{node.estimated_rows.toLocaleString()} {t("plan.rows")}
            </span>
          )}
          {related.length > 0 && (
            <span className="rounded border border-critical/40 bg-critical/10 px-1.5 py-0.5 text-critical">
              {t("plan.issueCount").replace("{count}", String(related.length))}
            </span>
          )}
        </span>
      </button>
      {node.children.length > 0 && (
        // Guide line under the parent's own indent depth, so nested
        // operators visually read as a subtree rather than just a flatter
        // list of increasingly-indented rows.
        <div className="border-s border-border/50" style={{ marginInlineStart: `${depth * 20 + 18}px` }}>
          {node.children.map((child) => (
            <OperatorRow
              key={child.node_id}
              node={child}
              depth={depth + 1}
              findingsByNode={findingsByNode}
              selectedNodeId={selectedNodeId}
              onSelect={onSelect}
            />
          ))}
        </div>
      )}
    </div>
  );
}

// A deliberately compact, non-responsive-grid finding card for this side
// panel only - NOT the shared FindingCard. FindingCard's own layout uses a
// viewport-width `lg:` breakpoint to lay its recommendation out in a side
// column, which is correct when it's rendered at page width (the drawer's
// Findings tab), but this side panel is only ~320px wide regardless of
// viewport size, and a *viewport*-based breakpoint doesn't know that: at a
// normal desktop width it would still force a 280px column INSIDE this
// 320px panel, squeezing the recommendation text into a handful of usable
// pixels and wrapping every word onto its own line (caught in a Playwright
// screenshot before shipping, not by inspection).
// Kept intentionally simple (always stacked, no grid) so it can't repeat
// that failure regardless of how narrow its container is.
function PlanFixSqlBlock({ sql }: { sql: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(sql);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // clipboard can fail silently in some contexts - nothing more to do
    }
  }

  return (
    <div className="overflow-hidden rounded-lg border border-ok/35">
      <div className="flex items-center justify-between bg-ok/10 px-2.5 py-1.5">
        <span className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-ok">
          <Wrench size={10} strokeWidth={2.25} />
          {t("findings.fixReadyToRun")}
        </span>
        <button
          onClick={copy}
          className="flex items-center gap-1 rounded border border-ok/40 bg-bg/40 px-1.5 py-0.5 text-[11px] font-medium text-ok transition-colors hover:bg-ok/20"
        >
          {copied ? <Check size={10} strokeWidth={2.5} /> : <Copy size={10} strokeWidth={2.25} />}
          {copied ? t("findings.fixCopied") : t("findings.fixCopy")}
        </button>
      </div>
      <pre className="scroll-thin m-0 overflow-x-auto whitespace-pre-wrap bg-bg p-2.5 font-data text-[12px] text-text/90">{sql}</pre>
    </div>
  );
}

function PlanFindingCard({ finding }: { finding: Finding }) {
  const { t, lang } = useI18n();
  const title = lang === "ar" ? finding.title_ar : finding.title_en;
  const description = lang === "ar" ? finding.description_ar : finding.description_en;
  const recommendation = lang === "ar" ? finding.recommendation_ar : finding.recommendation_en;

  return (
    <div className="space-y-2.5 rounded-xl border border-border bg-surface p-3.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <SeverityBadge severity={finding.severity} />
        {finding.narrative_source === "llm" && (
          <span className="inline-flex items-center gap-1 rounded border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-[11px] font-medium text-accent">
            <Sparkles size={9} strokeWidth={2.25} />
            {t("findings.narrativeLlm")}
          </span>
        )}
      </div>
      <h4 className="text-sm font-semibold leading-snug text-text">{title}</h4>
      <p className="text-xs leading-relaxed text-text/80">{description}</p>
      {recommendation && (
        <div className="rounded-lg border border-accentDim bg-accent/5 p-2.5">
          <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-accent">
            <Sparkles size={10} strokeWidth={2.25} />
            {t("findings.recommendation")}
          </div>
          <p className="text-xs leading-relaxed text-text/90">{recommendation}</p>
        </div>
      )}
      {finding.fix_sql && <PlanFixSqlBlock sql={finding.fix_sql} />}
    </div>
  );
}

// Side panel for whichever operator is currently selected. When it has real
// findings, this shows PlanFindingCard above (same content as everywhere
// else, laid out safely for this narrow panel). When it doesn't, selecting
// it is still useful - it shows the operator's own plan evidence
// (cost/rows/object) rather than a dead end, which is what made the old
// "click a flagged node or nothing happens" version feel inert.
function OperatorDetail({ node, findings }: { node: PlanGraphNode | null; findings: Finding[] }) {
  const { t } = useI18n();

  if (!node) {
    return <p className="text-sm text-muted">{t("plan.selectNode")}</p>;
  }

  if (findings.length > 0) {
    return (
      <div className="space-y-2">
        {findings.map((f) => (
          <PlanFindingCard key={f.id} finding={f} />
        ))}
      </div>
    );
  }

  return (
    <div className="rounded-lg border border-border bg-surface2 p-3">
      <div className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-wider text-muted">
        <Info size={12} strokeWidth={2.25} />
        {t("plan.operatorDetails")}
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-2 font-data text-xs">
        <div>
          <dt className="text-muted/70">{t("plan.operator")}</dt>
          <dd className="text-text/90">{node.physical_op || "—"}</dd>
        </div>
        {node.logical_op && node.logical_op !== node.physical_op && (
          <div>
            <dt className="text-muted/70">{t("plan.logicalOp")}</dt>
            <dd className="text-text/90">{node.logical_op}</dd>
          </div>
        )}
        {node.object_label && (
          <div className="col-span-2 min-w-0">
            <dt className="text-muted/70">{t("plan.object")}</dt>
            <dd className="truncate text-text/90" title={node.object_label}>
              {node.object_label}
            </dd>
          </div>
        )}
        {node.estimated_rows != null && (
          <div>
            <dt className="text-muted/70">{t("plan.estimatedRows")}</dt>
            <dd className="text-text/90">{node.estimated_rows.toLocaleString()}</dd>
          </div>
        )}
        {node.estimated_cost != null && (
          <div>
            <dt className="text-muted/70">{t("plan.estimatedCost")}</dt>
            <dd className="text-text/90">{node.estimated_cost.toFixed(2)}</dd>
          </div>
        )}
      </dl>
      <p className="mt-2.5 border-t border-border pt-2 text-[12px] leading-snug text-muted">{t("plan.noIssues")}</p>
    </div>
  );
}

export function PlanHotspotView({ queryHash, findings }: { queryHash: string; findings: Finding[] }) {
  const { t } = useI18n();
  const [plan, setPlan] = useState<QueryPlanResponse | null>(null);
  const [error, setError] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  useEffect(() => {
    setPlan(null);
    setError(false);
    setSelectedNodeId(null);
    api
      .getQueryPlan(queryHash)
      .then(setPlan)
      .catch(() => setError(true));
  }, [queryHash]);

  // Only findings carrying a node_id are plan-operator-specific (see
  // engine/analyzers/plan_analysis.py) - text-only patterns and
  // plan-level ones like missing_index have node_id: null and simply
  // won't highlight any operator here (they still show in "Related
  // findings" above, unaffected).
  const findingsByNode = useMemo(() => {
    const map = new Map<string, Finding[]>();
    for (const f of findings) {
      const nodeId = f.raw_data?.node_id;
      if (typeof nodeId === "string") {
        const list = map.get(nodeId) || [];
        list.push(f);
        map.set(nodeId, list);
      }
    }
    return map;
  }, [findings]);

  const tree = useMemo(() => (plan?.available ? buildTree(plan.nodes) : []), [plan]);

  // Auto-select the worst-severity operator as soon as the plan loads, so
  // the detail panel shows a real answer immediately - see the file-level
  // comment above. Guarded on `!selectedNodeId` so it only runs once per
  // plan load and never fights a manual click.
  useEffect(() => {
    if (selectedNodeId || !plan?.available || plan.nodes.length === 0) return;
    let best: { id: string; rank: number } | null = null;
    for (const n of plan.nodes) {
      if (!n.node_id) continue;
      const related = findingsByNode.get(n.node_id) || [];
      if (related.length === 0) continue;
      const rank = Math.min(...related.map((f) => SEVERITY_RANK[f.severity]));
      if (!best || rank < best.rank) best = { id: n.node_id, rank };
    }
    const fallback = plan.nodes.find((n) => n.node_id)?.node_id ?? null;
    setSelectedNodeId(best?.id ?? fallback);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plan, findingsByNode]);

  const selectedNode = useMemo(
    () => (selectedNodeId ? plan?.nodes.find((n) => n.node_id === selectedNodeId) ?? null : null),
    [plan, selectedNodeId]
  );
  const selectedFindings = selectedNodeId ? findingsByNode.get(selectedNodeId) || [] : [];

  if (error) {
    return <p className="text-sm text-muted">{t("plan.error")}</p>;
  }
  if (!plan) {
    return <p className="text-sm text-muted">{t("plan.loading")}</p>;
  }
  if (!plan.available) {
    return (
      <p className="flex items-start gap-1.5 text-sm text-muted">
        <Info size={14} strokeWidth={2} className="mt-0.5 shrink-0" />
        {plan.reason === "no_cached_plan" ? t("plan.noCachedPlan") : t("plan.pendingAnalysis")}
      </p>
    );
  }

  // Distinct from "pending" above: this plan WAS analyzed, it just genuinely
  // has nothing graphable in it (e.g. a trivially simple plan, or a
  // real-world plan shape plan_analysis.py's parser doesn't recognize yet -
  // see that module's HONESTY CAVEAT). Nothing will ever change this on its
  // own, so it must never be worded as "still waiting."
  if (plan.nodes.length === 0) {
    return (
      <p className="flex items-start gap-1.5 text-sm text-muted">
        <Info size={14} strokeWidth={2} className="mt-0.5 shrink-0" />
        {t("plan.noOperators")}
      </p>
    );
  }

  return (
    <div className="space-y-2.5">
      <p className="flex items-start gap-1.5 text-[12px] text-muted">
        <Info size={12} strokeWidth={2} className="mt-0.5 shrink-0" />
        {t("plan.estimatedNotice")}
      </p>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[1fr_320px] lg:items-start">
        <div className="scroll-thin max-h-[440px] overflow-y-auto rounded-lg border border-border bg-bg">
          {tree.map((root) => (
            <OperatorRow
              key={root.node_id}
              node={root}
              depth={0}
              findingsByNode={findingsByNode}
              selectedNodeId={selectedNodeId}
              onSelect={setSelectedNodeId}
            />
          ))}
        </div>
        <div className="lg:sticky lg:top-0">
          <OperatorDetail node={selectedNode} findings={selectedFindings} />
        </div>
      </div>
    </div>
  );
}
