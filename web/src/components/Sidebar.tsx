import { useEffect, useMemo, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import type { LucideIcon } from "lucide-react";
import {
  Bot, Database, Layers, HeartPulse, LayoutDashboard, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen,
  FileText, ScrollText, Search, Settings, ShieldAlert, Users as UsersIcon, Workflow,
} from "lucide-react";

import type { FleetNode } from "../api/types";
import { brand, logoUrl, wordmarkUrl } from "../brand";
import { SQL_BASE, groupEstate, statusOf } from "../estate";
import { useI18n } from "../i18n/I18nContext";
import { useTheme } from "../theme/ThemeContext";
import { useFleet } from "./estate/FleetContext";
import { StatusDot } from "./estate/TypeLane";
import { EngineIcon, FAMILY_ICON } from "./fleet/visuals";

// Sidebar in the suite's pattern (pg-presentation-manager AppShell): brand, then flat groups with a
// small heading and a divider, one readable row per destination, collapse to an icon rail at the
// bottom. Databases are listed by type; the open type shows its engines underneath, and each
// engine's instances are tabs on its page, so the sidebar never grows into a deep tree.
const RAIL_KEY = "polyvigil-sidebar-collapsed";

function useNarrow(query = "(max-width: 1023px)") {
  const [narrow, setNarrow] = useState(() => window.matchMedia?.(query).matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return;
    const on = () => setNarrow(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [query]);
  return narrow;
}

const issuesOf = (n: FleetNode) => (n.findings?.critical ?? 0) + (n.findings?.warning ?? 0);

function Badge({ n, critical, solid }: { n: number; critical?: boolean; solid?: boolean }) {
  if (!n) return null;
  const tone = critical ? "critical" : "warning";
  // On a selected (accent-filled) row a tinted badge disappears: solid fill, white figures.
  return (
    <span className={`side-badge shrink-0 rounded-full px-1.5 font-data text-[12px] font-semibold tabular-nums ${solid ? "text-white" : `text-${tone}`}`}
      style={{ background: solid ? `var(--${tone})` : `color-mix(in srgb, var(--${tone}) 16%, transparent)` }}>
      {n > 99 ? "99+" : n}
    </span>
  );
}

export function Sidebar() {
  const { t, lang } = useI18n();
  const { theme } = useTheme();
  const { nodes, kinds, specs, role } = useFleet();
  const b = brand();
  const { pathname } = useLocation();
  const [railPref, setRailPref] = useState(() => {
    try { return localStorage.getItem(RAIL_KEY) === "true"; } catch { return false; }
  });
  const narrow = useNarrow();
  const rail = railPref || narrow;

  const all = useMemo(() => nodes ?? [], [nodes]);
  const groups = useMemo(() => groupEstate(all, specs, true), [all, specs]);
  const crit = all.reduce((s, n) => s + (n.findings?.critical ?? 0), 0);
  const open = all.reduce((s, n) => s + issuesOf(n), 0);

  function toggleRail() {
    setRailPref((r) => {
      try { localStorage.setItem(RAIL_KEY, String(!r)); } catch { /* private mode */ }
      return !r;
    });
  }

  const linkClass = (active: boolean, sub = false) =>
    `side-link group relative flex items-center gap-3 rounded-[10px] border transition-colors ${
      rail ? "justify-center p-2.5" : sub ? "min-h-[32px] px-3 py-1 ps-[46px] text-[13.5px] font-medium" : "min-h-[40px] px-3 py-1.5 text-[14.5px] font-semibold"
    } ${
      active
        ? sub ? "border-transparent bg-accentDim text-text" : "border-transparent bg-accent text-onAccent shadow-elevated"
        : "border-transparent text-muted hover:bg-surface2 hover:text-text"
    }`;
  const iconClass = (active: boolean) => `shrink-0 ${active ? "text-onAccent" : "text-accent"}`;
  const label = (text: ReactNode) => (rail ? <span className="sr-only">{text}</span> : <span className="min-w-0 flex-1 truncate">{text}</span>);

  const item = (to: string, key: string, Icon: LucideIcon, opts: { end?: boolean; extra?: ReactNode } = {}) => (
    <NavLink key={to} to={to} end={opts.end} title={rail ? t(key) : undefined} className={({ isActive }) => linkClass(isActive)}>
      {({ isActive }) => (
        <>
          <Icon size={19} strokeWidth={2} className={iconClass(isActive)} aria-hidden="true" />
          {label(t(key))}
          {opts.extra && <span className={rail ? "absolute -top-1 end-0" : ""}>{opts.extra}</span>}
        </>
      )}
    </NavLink>
  );

  const heading = (key: string) =>
    rail ? null : <p className="mx-3 mb-1 text-[12px] font-semibold uppercase tracking-[0.14em] text-muted rtl:text-[12.5px] rtl:normal-case rtl:tracking-normal">{t(key)}</p>;
  const group = "grid gap-0.5 border-t border-border/70 py-2.5 first:border-t-0 first:pt-0";

  return (
    <aside className={`${rail ? "w-[80px] px-3" : "w-[264px] px-4"} side-art flex shrink-0 flex-col border-e border-border bg-surface py-5 transition-[width] duration-200`}>
      <NavLink to="/" aria-label={b.name} className={`mb-4 flex items-center gap-3 rounded-[10px] ${rail ? "justify-center" : "px-1.5"}`}>
        {!rail && wordmarkUrl(theme) ? (
          // The brand's own lockup (artwork, not retyped text), at the kit's sidebar size.
          <img src={wordmarkUrl(theme)!} alt="" className="h-[52px] w-auto max-w-full object-contain object-left rtl:object-right" />
        ) : (
          <img src={logoUrl(theme)} alt="" className="h-10 w-10 shrink-0 object-contain" />
        )}
        {!rail && !wordmarkUrl(theme) && (
          <span className="grid min-w-0 leading-[1.1]">
            <span className="truncate text-[19px] font-bold tracking-[0.12em] text-text">{b.name}</span>
            {b.name_ar && b.name_ar !== b.name && <span lang="ar" className="truncate text-[15px] font-medium text-muted">{b.name_ar}</span>}
          </span>
        )}
      </NavLink>

      <nav aria-label={t("nav.main")} className="scroll-thin -mx-1 flex-1 overflow-y-auto px-1">
        <div className={group}>
          {item("/", "nav.overview", LayoutDashboard, { end: true })}
          {item("/findings", "nav.findings", ShieldAlert, { extra: <Badge n={open} critical={crit > 0} solid={pathname === "/findings"} /> })}
          {item("/queries", "nav.queryAnalysis", Search)}
          {item("/report", "nav.report", FileText)}
        </div>

        <div className={group}>
          {heading("nav.databases")}
          {item("/databases", "nav.allDatabases", Layers, {
            end: true,
            extra: !rail && all.length ? <span className="font-data text-[12px] text-muted">{all.length}</span> : null,
          })}
          {groups.map((g) => {
            const famPath = `/types/${g.family}`;
            const inFamily = pathname.startsWith(famPath) || (g.kinds.some((k) => k.kind === "sqlserver") && pathname.startsWith(SQL_BASE));
            const Icon = FAMILY_ICON[g.family] ?? Database;
            const name = kinds?.families[g.family]?.[lang] ?? g.family;
            const issues = g.findings.critical + g.findings.warning;
            const none = g.nodes.length === 0;
            return (
              <div key={g.family} className="grid gap-0.5">
                <NavLink to={famPath} title={rail ? name : undefined}
                  className={() => `${linkClass(pathname === famPath)}${none && pathname !== famPath ? " opacity-70" : ""}`}>
                  <Icon size={19} strokeWidth={2} className={iconClass(pathname === famPath)} aria-hidden="true" />
                  {label(name)}
                  {none ? (
                    !rail && <span className={`text-[12px] font-medium ${pathname === famPath ? "text-onAccent opacity-80" : "text-muted"}`}>{t("nav.noneAdded")}</span>
                  ) : (
                    <span className={rail ? "absolute end-1 top-1" : "flex items-center gap-1.5"}>
                      {!rail && <Badge n={issues} critical={g.findings.critical > 0} solid={pathname === famPath} />}
                      <StatusDot status={g.worst!} size={rail ? 10 : 12} />
                    </span>
                  )}
                </NavLink>
                {inFamily && !rail &&
                  g.kinds.map((k) => {
                    const to = k.kind === "sqlserver" ? SQL_BASE : `${famPath}/${k.kind}`;
                    const active = k.kind === "sqlserver" ? pathname.startsWith(SQL_BASE) : pathname === to;
                    return (
                      <NavLink key={k.kind} to={to} className={() => linkClass(active, true)}>
                        <EngineIcon kind={k.kind} family={g.family} size={16} className={active ? "text-text" : "text-accent"} />
                        <span className="min-w-0 flex-1 truncate">{k.spec?.label ?? k.kind}</span>
                        {k.nodes.length > 1 && <span className="font-data text-[12px] text-muted">{k.nodes.length}</span>}
                        <StatusDot status={statusOf(k.nodes[0])} size={10} />
                      </NavLink>
                    );
                  })}
              </div>
            );
          })}
        </div>

        {role === "admin" && (
          <div className={group}>
            {heading("nav.system")}
            {item("/system/health", "nav.sysHealth", HeartPulse)}
            {item("/system/flow", "nav.sysFlow", Workflow)}
            {item("/system/ai", "nav.sysAi", Bot)}
            {item("/system/users", "nav.sysUsers", UsersIcon)}
            {item("/system/audit", "nav.sysAudit", ScrollText)}
            {item("/settings", "nav.settings", Settings)}
          </div>
        )}
      </nav>

      <button type="button" onClick={toggleRail} aria-expanded={!rail}
        className={`mt-3 flex items-center gap-3 rounded-[10px] text-start border border-border bg-bg/40 text-[13.5px] font-semibold text-muted hover:text-text max-lg:hidden ${rail ? "justify-center p-2.5" : "px-3 py-2.5"}`}>
        {(() => {
          const Icon = lang === "ar" ? (rail ? PanelRightOpen : PanelRightClose) : rail ? PanelLeftOpen : PanelLeftClose;
          return <Icon size={19} aria-hidden="true" />;
        })()}
        {label(t(rail ? "sidebar.expand" : "sidebar.collapse"))}
      </button>
    </aside>
  );
}

