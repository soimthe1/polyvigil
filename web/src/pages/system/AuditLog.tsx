import { useCallback, useEffect, useMemo, useState } from "react";
import { RefreshCw, Search } from "lucide-react";

import { api } from "../../api/client";
import type { AuditEntry } from "../../api/types";
import { ago } from "../../components/fleet/format";
import { GhostButton, PageHeader, Panel } from "../../components/system/ui";
import { Loading } from "../../components/Loading";
import { useI18n } from "../../i18n/I18nContext";

// Who changed what, when and from where (api/audit.py). Sign-ins and every change; reads are not logged.
export function AuditLog() {
  const { t, lang } = useI18n();
  const [rows, setRows] = useState<AuditEntry[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [filter, setFilter] = useState("");

  const load = useCallback(() => {
    api.getAudit().then((d) => (setRows(d.entries), setFailed(false)), () => setFailed(true));
  }, []);
  useEffect(load, [load]);

  const shown = useMemo(() => {
    const f = filter.trim().toLowerCase();
    return (rows ?? []).filter((r) => !f || [r.user, r.target, r.ip, r.action].some((v) => (v ?? "").toLowerCase().includes(f)));
  }, [rows, filter]);

  if (!rows) return failed ? <p className="text-muted">{t("sys.unavailable")}</p> : <Loading />;

  const label = (a: string) => {
    const refused = a.endsWith("_refused");
    const key = refused ? a.slice(0, -"_refused".length) : a;
    const text = t(`audit.action.${key}`);
    const base = text === `audit.action.${key}` ? key.replace(/_/g, " ") : text;
    return refused ? `${base} — ${t("audit.refused")}` : base;
  };
  const tone = (a: string) =>
    a.endsWith("_refused") || a === "sign_in_failed" ? "text-critical"
      : a.includes("removed") || a.includes("reset") ? "text-warning" : "text-text";

  return (
    <div className="space-y-5">
      <PageHeader title={t("audit.title")} subtitle={t("audit.subtitle")}>
        <GhostButton onClick={load}><RefreshCw size={15} /> {t("fleet.refresh")}</GhostButton>
      </PageHeader>
      <Panel title={`${t("audit.entries")} · ${shown.length}`} hint={t("audit.hint")} flush
        action={
          <label className="relative block">
            <Search size={14} className="pointer-events-none absolute start-2.5 top-1/2 -translate-y-1/2 text-muted" aria-hidden="true" />
            <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={t("audit.filter")}
              aria-label={t("audit.filter")} className="h-9 w-64 rounded-lg border border-border bg-bg ps-8 pe-3 text-sm text-text" />
          </label>
        }>
        {shown.length === 0 ? (
          <p className="px-4 py-6 text-sm text-muted">{t("audit.none")}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-start text-[12px] text-muted">
                  <th className="px-4 py-2.5 text-start font-medium">{t("audit.when")}</th>
                  <th className="px-4 py-2.5 text-start font-medium">{t("audit.who")}</th>
                  <th className="px-4 py-2.5 text-start font-medium">{t("audit.what")}</th>
                  <th className="px-4 py-2.5 text-start font-medium">{t("audit.target")}</th>
                  <th className="px-4 py-2.5 text-start font-medium">{t("audit.from")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {shown.map((r) => (
                  <tr key={r.id}>
                    <td className="whitespace-nowrap px-4 py-2.5 text-muted" title={r.at ?? ""}>{r.at ? ago(r.at, lang) : "—"}</td>
                    <td className="px-4 py-2.5">
                      <span dir="ltr" className="font-medium text-text">{r.user}</span>
                      {r.role && <span className="ms-2 text-[12px] text-muted">{t(`sys.roles.${r.role}`)}</span>}
                    </td>
                    <td className={`px-4 py-2.5 ${tone(r.action)}`}>{label(r.action)}</td>
                    <td className="px-4 py-2.5 text-text" dir="auto">{r.target ?? "—"}</td>
                    <td className="whitespace-nowrap px-4 py-2.5 font-data text-[12px] text-muted" dir="ltr">{r.ip ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
