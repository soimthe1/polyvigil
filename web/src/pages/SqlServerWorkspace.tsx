import { useEffect, useState } from "react";
import { ChevronLeft, Settings2 } from "lucide-react";
import { Link, NavLink, useLocation } from "react-router-dom";

import { api } from "../api/client";
import type { FleetNode } from "../api/types";
import { FamilyGlyph, StatusPill } from "../components/fleet/visuals";
import { SQL_BASE, statusOf } from "../estate";
import { useI18n } from "../i18n/I18nContext";
import { Overview } from "./Overview";
import { PainPoints } from "./PainPoints";
import { QueryAnalysis } from "./QueryAnalysis";

// The SQL Server database's own workspace: the in-depth analysis that only SQL Server has
// (health and live signals, findings with planning horizons and fix scripts, query plans).
const TABS = [
  { to: SQL_BASE, key: "sqlws.health" },
  { to: `${SQL_BASE}/findings`, key: "sqlws.findings" },
  { to: `${SQL_BASE}/queries`, key: "sqlws.queries" },
] as const;

export function SqlServerWorkspace() {
  const { t } = useI18n();
  const { pathname } = useLocation();
  const [node, setNode] = useState<FleetNode | null>(null);
  useEffect(() => {
    api.getFleet().then((f) => setNode(f.nodes.find((n) => n.deep) ?? null), () => {});
  }, []);
  const tab = pathname.endsWith("/findings") ? "findings" : pathname.endsWith("/queries") ? "queries" : "health";

  return (
    <div className="space-y-5">
      <Link to="/databases" className="inline-flex items-center gap-1 text-sm text-muted hover:text-text">
        <ChevronLeft size={16} className="rtl:rotate-180" /> {t("nav.databases")}
      </Link>
      <header className="flex flex-wrap items-start gap-4 rounded-xl border border-border bg-surface p-5" style={{ borderInlineStart: "4px solid var(--fam-relational)" }}>
        <FamilyGlyph family="relational" kind="sqlserver" size={44} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 dir="auto" className="text-xl font-semibold text-text">{node?.name ?? "SQL Server"}</h1>
            {node && <StatusPill status={statusOf(node)} label={t(`fleet.status.${statusOf(node)}`)} />}
            <span className="rounded border border-accent/40 px-1.5 py-px text-[12px] font-medium text-accent">{t("fleet.deep")}</span>
          </div>
          <p className="mt-1 text-sm text-muted">
            SQL Server{node?.version ? ` ${node.version}` : ""}
            {node && (
              <>
                {" · "}
                <span dir="ltr" className="font-data">{node.host}{node.port ? `:${node.port}` : ""}</span>
              </>
            )}
          </p>
          <p className="mt-1 text-xs text-muted">{t("sqlws.about")}</p>
        </div>
        <Link to="/settings" className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm text-muted hover:border-accent hover:text-accent">
          <Settings2 size={15} /> {t("sqlws.connection")}
        </Link>
      </header>

      <nav aria-label={t("sqlws.sections")} className="flex gap-1 border-b border-border">
        {TABS.map((tb) => (
          <NavLink
            key={tb.to}
            to={tb.to}
            end
            className={({ isActive }) =>
              `-mb-px border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                isActive ? "border-accent text-text" : "border-transparent text-muted hover:text-text"
              }`
            }
          >
            {t(tb.key)}
          </NavLink>
        ))}
      </nav>

      {tab === "health" && <Overview embedded />}
      {tab === "findings" && <PainPoints embedded />}
      {tab === "queries" && <QueryAnalysis embedded />}
    </div>
  );
}
