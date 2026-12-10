import { useCallback, useEffect, useState } from "react";
import { Lock, Trash2, UserPlus } from "lucide-react";

import { api } from "../../api/client";
import type { AppUser, UsersResponse } from "../../api/types";
import { ago } from "../../components/fleet/format";
import { PageHeader, Panel } from "../../components/system/ui";
import { useI18n } from "../../i18n/I18nContext";
import { Loading } from "../../components/Loading";

// Users and roles. Sign-in is the directory account (LDAP); this page only decides what each
// person may do. Grouped by role, most powerful first, with an access meter per role.
const ORDER = ["admin", "operator", "viewer"] as const;
const LEVEL = { admin: 3, operator: 2, viewer: 1 } as const;

function Meter({ level }: { level: number }) {
  return (
    <span className="inline-flex items-end gap-0.5" aria-hidden="true">
      {[1, 2, 3].map((i) => (
        <span key={i} className="w-1.5 rounded-sm" style={{ height: 4 + i * 4, background: i <= level ? "var(--accent)" : "var(--border)" }} />
      ))}
    </span>
  );
}

function initials(u: AppUser) {
  const src = u.display_name || u.username;
  return src.split(/[\s.\\_@-]+/).filter(Boolean).slice(0, 2).map((p) => p[0]?.toUpperCase()).join("");
}

export function Users() {
  const { t, lang } = useI18n();
  const [data, setData] = useState<UsersResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({ username: "", display_name: "", role: "viewer" });
  const [confirm, setConfirm] = useState<string | null>(null);

  const load = useCallback(() => {
    api.getUsers().then(setData, (e) => setError(String(e)));
  }, []);
  useEffect(load, [load]);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  if (!data) return (error ? <p className="text-muted">{error}</p> : <Loading />);
  const field = "h-10 rounded-lg border border-border bg-bg px-3 text-sm text-text";

  return (
    <div className="space-y-5">
      <PageHeader title={t("sys.users.title")} subtitle={t("sys.users.subtitle")} />

      {(!data.auth_enabled || data.everyone_admin) && (
        <p className="rounded-xl border border-border bg-surface px-4 py-3 text-sm text-muted" style={{ borderInlineStart: "4px solid var(--warning)" }}>
          {t("sys.users.authOff")}
        </p>
      )}
      {error && <p role="alert" className="rounded-lg px-3 py-2 text-sm text-critical" style={{ background: "color-mix(in srgb, var(--critical) 10%, transparent)" }}>{error}</p>}

      <Panel title={t("sys.users.add")} hint={t("sys.users.addHint")}>
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            act(() => api.addUser(form)).then(() => setForm({ username: "", display_name: "", role: "viewer" }));
          }}
        >
          <label className="block">
            <span className="mb-1 block text-xs text-muted">{t("sys.users.username")}</span>
            <input dir="ltr" required value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} className={`${field} w-56`} placeholder="DOMAIN\name" />
          </label>
          <label className="block">
            <span className="mb-1 block text-xs text-muted">{t("sys.users.displayName")}</span>
            <input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} className={`${field} w-56`} />
          </label>
          <label className="block">
            <span className="mb-1 block text-xs text-muted">{t("sys.users.role")}</span>
            <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} className={field}>
              {ORDER.map((r) => <option key={r} value={r}>{t(`sys.roles.${r}`)}</option>)}
            </select>
          </label>
          <button type="submit" className="inline-flex h-10 items-center gap-2 rounded-lg bg-accent px-4 text-sm font-semibold text-onAccent hover:brightness-110">
            <UserPlus size={16} /> {t("sys.users.addButton")}
          </button>
        </form>
      </Panel>

      {ORDER.map((role) => {
        const people = data.users.filter((u) => u.role === role);
        return (
          <Panel
            key={role}
            title={`${t(`sys.roles.${role}`)} · ${people.length}`}
            hint={t(`sys.roles.${role}Hint`)}
            action={<Meter level={LEVEL[role]} />}
            flush
          >
            {people.length === 0 ? (
              <p className="px-4 py-4 text-sm text-muted">{t("sys.users.none")}</p>
            ) : (
              <ul className="divide-y divide-border">
                {people.map((u) => {
                  const self = u.username === data.me;
                  const locked = u.fixed || self;
                  return (
                    <li key={u.username} className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3 px-4 py-3">
                      <span className="flex h-9 w-9 items-center justify-center rounded-full bg-surface2 text-xs font-semibold text-text">{initials(u)}</span>
                      <span className="min-w-0">
                        <span className="block truncate text-sm font-medium text-text" dir="auto">{u.display_name || u.username}{self && <span className="ms-2 text-xs text-accent">{t("sys.users.you")}</span>}</span>
                        <span className="block truncate text-xs text-muted">
                          <span dir="ltr" className="font-data">{u.username}</span>
                          {" · "}
                          {u.fixed ? t("sys.users.fromConfig") : u.last_login_at ? `${t("sys.users.lastSignIn")} ${ago(u.last_login_at, lang)}` : t("sys.users.neverSignedIn")}
                        </span>
                      </span>
                      <span className="flex items-center gap-2">
                        {locked ? (
                          <span className="inline-flex items-center gap-1 text-xs text-muted" title={u.fixed ? t("sys.users.fromConfig") : t("sys.users.selfLocked")}>
                            <Lock size={13} /> {t(`sys.roles.${u.role}`)}
                          </span>
                        ) : (
                          <>
                            <select
                              aria-label={t("sys.users.roleOf").replace("{name}", u.username)}
                              value={u.role}
                              onChange={(e) => act(() => api.setUserRole(u.username, e.target.value))}
                              className="h-9 rounded-lg border border-border bg-bg px-2 text-sm text-text"
                            >
                              {ORDER.map((r) => <option key={r} value={r}>{t(`sys.roles.${r}`)}</option>)}
                            </select>
                            {confirm === u.username ? (
                              <span className="flex items-center gap-1 text-xs">
                                <button type="button" onClick={() => act(() => api.removeUser(u.username)).then(() => setConfirm(null))}
                                  className="rounded bg-critical px-2 py-1 font-semibold text-white">{t("sys.users.remove")}</button>
                                <button type="button" onClick={() => setConfirm(null)} className="px-1 text-muted">{t("fleet.cancel")}</button>
                              </span>
                            ) : (
                              <button type="button" onClick={() => setConfirm(u.username)} aria-label={t("sys.users.removeAria").replace("{name}", u.username)}
                                className="flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface2 hover:text-critical">
                                <Trash2 size={15} />
                              </button>
                            )}
                          </>
                        )}
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}
          </Panel>
        );
      })}
    </div>
  );
}
