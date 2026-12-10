import { useEffect, useState } from "react";
import { AlertTriangle, X } from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { UnacknowledgedAlerts } from "../api/types";
import { useI18n } from "../i18n/I18nContext";

const POLL_MS = 20000;

const SEVERITY_DOT: Record<string, string> = {
  critical: "bg-critical",
  warning: "bg-warning",
  info: "bg-accent",
};

// The in-app half of the alert feature (config: alerts.channels.in_app).
// Deliberately a persistent, always-visible banner rather than a
// disappearing toast - a critical finding staying invisible after a toast
// auto-fades would defeat the entire point of "gets tapped on the
// shoulder." Polls the same severity threshold the email channel uses
// (alerts.min_severity) but tracks its own acknowledged_at state, so
// dismissing something here never implies (or requires) an email having
// been sent.
export function AlertBanner() {
  const { t, lang } = useI18n();
  const [data, setData] = useState<UnacknowledgedAlerts | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    function tick() {
      api
        .getUnacknowledgedAlerts()
        .then((d) => !cancelled && setData(d))
        .catch(() => {});
    }
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  if (!data || !data.enabled || data.count === 0) return null;

  const shown = data.findings.slice(0, 3);
  const worst = shown[0]?.severity ?? "warning";
  const remaining = data.count - shown.length;

  async function dismissAll() {
    setBusy(true);
    try {
      await api.acknowledgeAllAlerts();
      setData((prev) => (prev ? { ...prev, count: 0, findings: [] } : prev));
    } finally {
      setBusy(false);
    }
  }

  async function dismissOne(id: number) {
    setData((prev) =>
      prev ? { ...prev, count: prev.count - 1, findings: prev.findings.filter((f) => f.id !== id) } : prev
    );
    try {
      await api.acknowledgeFinding(id);
    } catch {
      // best-effort - next poll cycle will resync if this silently failed
    }
  }

  return (
    <div className="flex items-start gap-3 border-b border-critical/25 bg-critical/8 px-5 py-3">
      <span className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${worst === "critical" ? "bg-critical/15 text-critical" : "bg-warning/15 text-warning"}`}>
        <AlertTriangle size={15} strokeWidth={2.25} />
      </span>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <span className="text-sm font-semibold text-text">
            {t("alerts.bannerTitle").replace("{count}", String(data.count))}
          </span>
          <Link to="/findings" className="text-xs font-medium text-accent hover:underline">
            {t("alerts.viewLink")} →
          </Link>
        </div>
        <ul className="mt-1.5 space-y-1">
          {shown.map((f) => (
            <li key={f.id} className="flex items-center gap-2 text-xs text-muted">
              <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${SEVERITY_DOT[f.severity] ?? "bg-warning"}`} />
              <span className="truncate">{lang === "ar" ? f.title_ar : f.title_en}</span>
              <button
                onClick={() => dismissOne(f.id)}
                className="shrink-0 text-muted hover:text-text"
                aria-label={t("alerts.dismiss")}
                title={t("alerts.dismiss")}
              >
                <X size={12} strokeWidth={2} />
              </button>
            </li>
          ))}
        </ul>
        {remaining > 0 && (
          <p className="mt-1 text-[12px] text-muted">{t("alerts.andMore").replace("{count}", String(remaining))}</p>
        )}
      </div>

      <button
        onClick={dismissAll}
        disabled={busy}
        className="shrink-0 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-50"
      >
        {t("alerts.dismissAll")}
      </button>
    </div>
  );
}
