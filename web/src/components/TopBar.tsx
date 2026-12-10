import { useEffect, useState } from "react";
import { Bell, LogOut, Moon, Sun, UserRound } from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { FleetNode, UnacknowledgedAlerts } from "../api/types";
import { statusOf } from "../estate";
import { useI18n } from "../i18n/I18nContext";
import { useTheme } from "../theme/ThemeContext";
import { useFleet } from "./estate/FleetContext";
import { StatusDot } from "./estate/TypeLane";

const POLL_MS = 20000;

// Estate status at a glance (how many databases, how many need attention), the alert bell
// (unacknowledged alert-worthy findings, same source as AlertBanner) and, with auth on, the user.
export function TopBar() {
  const { t, lang, setLang } = useI18n();
  const { theme, setTheme } = useTheme();
  const { role } = useFleet();
  const [nodes, setNodes] = useState<FleetNode[] | null>(null);
  const [alerts, setAlerts] = useState<UnacknowledgedAlerts | null>(null);
  const [user, setUser] = useState<string | null>(null);

  useEffect(() => {
    api.authStatus().then((s) => setUser(s.user)).catch(() => {});
  }, []);

  function signOut() {
    api.logout().catch(() => {}).finally(() => window.dispatchEvent(new Event("polyvigil-signin-required")));
  }

  useEffect(() => {
    let cancelled = false;
    function tick() {
      api.getFleet().then((f) => !cancelled && setNodes(f.nodes)).catch(() => {});
      api.getUnacknowledgedAlerts().then((a) => !cancelled && setAlerts(a)).catch(() => {});
    }
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  const count = alerts?.enabled ? alerts.count : 0;

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-border bg-surface px-5">
      <Link to="/" className="flex min-w-0 items-center gap-2 rounded-lg px-1 py-1 hover:bg-surface2">
        {nodes ? (
          (() => {
            const bad = nodes.filter((n) => ["down", "critical", "warning"].includes(statusOf(n)));
            const worst = bad.find((n) => statusOf(n) === "down") ?? bad.find((n) => statusOf(n) === "critical") ?? bad[0];
            // "all healthy" only when every database has really been checked and is ok
            const waiting = nodes.filter((n) => ["pending", "paused"].includes(statusOf(n)) || !n.status).length;
            const allOk = nodes.length > 0 && nodes.every((n) => statusOf(n) === "ok");
            return (
              <>
                <StatusDot status={worst ? statusOf(worst) : allOk ? "ok" : "pending"} />
                <span className="truncate text-sm font-medium text-text">
                  {t("topbar.databases").replace("{n}", String(nodes.length))}
                </span>
                <span className="hidden truncate text-xs text-muted sm:inline">
                  · {bad.length ? t("topbar.attention").replace("{n}", String(bad.length))
                    : allOk ? t("topbar.allHealthy") : t("topbar.waiting").replace("{n}", String(waiting))}
                </span>
              </>
            );
          })()
        ) : (
          <span className="h-4 w-32 animate-pulse rounded bg-surface2" />
        )}
      </Link>

      <div className="flex items-center gap-1.5 shrink-0">
        <Link
          to="/findings"
          aria-label={t("topbar.notificationsAria")}
          title={t("topbar.notificationsAria")}
          className="relative flex h-9 w-9 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface2 hover:text-text"
        >
          <Bell size={17} strokeWidth={2} />
          {count > 0 && (
            <span className="absolute -top-0.5 end-[3px] flex h-4 min-w-[16px] items-center justify-center rounded-full bg-critical px-1 font-data text-[11px] font-semibold text-white">
              {count > 99 ? "99+" : count}
            </span>
          )}
        </Link>
        {/* Theme and language in the suite's order (pg-presentation-manager / pg-agent-studio). */}
        <div role="group" aria-label={t("theme.label")} className="ms-1 inline-flex h-9 overflow-hidden rounded-lg border border-border">
          {([["light", Sun], ["dark", Moon]] as const).map(([value, Icon]) => (
            <button key={value} type="button" aria-pressed={theme === value} title={t(`theme.${value}`)} onClick={() => setTheme(value)}
              className={`flex items-center gap-1.5 px-2.5 text-[13px] font-semibold transition-colors first:border-e first:border-border ${
                theme === value ? "bg-accent text-onAccent" : "bg-surface2 text-muted hover:text-text"}`}>
              <Icon size={15} aria-hidden="true" /><span className="max-xl:hidden">{t(`theme.${value}`)}</span>
            </button>
          ))}
        </div>
        <button type="button" onClick={() => setLang(lang === "ar" ? "en" : "ar")} aria-label={t("lang.label")} title={t("lang.label")}
          className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-border bg-surface2 px-3 text-[13px] font-semibold text-muted hover:border-accent">
          <span lang="en" className={lang !== "ar" ? "font-extrabold text-text" : ""}>EN</span>
          <span aria-hidden="true">/</span>
          <span lang="ar" className={lang === "ar" ? "font-extrabold text-text" : ""}>عربي</span>
        </button>
        <span className="ms-1 inline-flex h-9 items-center gap-2 rounded-full border border-border bg-surface ps-1 pe-3" title={user ?? t("topbar.localWorkspace")}>
          <span className="flex h-7 w-7 items-center justify-center rounded-full bg-surface2 text-[12px] font-bold text-text" aria-hidden="true">
            {user ? user.split(/[\\\s._@-]+/).filter(Boolean).slice(-2).map((w) => w[0]).join("").toUpperCase() : <UserRound size={15} />}
          </span>
          <span className="grid leading-tight max-sm:hidden">
            <b dir="auto" className="max-w-[140px] truncate text-[12.5px] font-semibold text-text">{user ?? t("topbar.localWorkspace")}</b>
            {role && <small className="text-[12px] text-muted">{t(`role.${role}`)}</small>}
          </span>
        </span>
        {user && (
          <button
            type="button"
            onClick={signOut}
            aria-label={t("topbar.signOut")}
            title={t("topbar.signOut")}
            className="flex h-9 w-9 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface2 hover:text-text"
          >
            <LogOut size={17} strokeWidth={2} />
          </button>
        )}
      </div>
    </header>
  );
}
