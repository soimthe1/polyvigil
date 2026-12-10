import { useEffect, useState } from "react";
import { AlertTriangle, Sparkles, X } from "lucide-react";

import { api } from "../api/client";
import type { Meta } from "../api/types";
import { useI18n } from "../i18n/I18nContext";

const POLL_MS = 30000;
const DISMISS_KEY = "polyvigil-ai-banner-dismissed";

type Status = "active" | "offline" | "disabled" | "loading";

function deriveStatus(meta: Meta | null): Status {
  if (!meta) return "loading";
  if (!meta.llm_enabled) return "disabled";
  return meta.llm_reachable ? "active" : "offline";
}

const STYLES: Record<Exclude<Status, "loading">, { bar: string; icon: string; dot: string }> = {
  active: { bar: "border-border [background:color-mix(in_srgb,var(--ai)_9%,transparent)]", icon: "text-ai", dot: "bg-ai" },
  offline: { bar: "border-border [background:color-mix(in_srgb,var(--warning)_9%,transparent)]", icon: "text-warning", dot: "bg-warning" },
  disabled: { bar: "bg-surface2 border-border", icon: "text-muted", dot: "bg-muted" },
};

const quietWhenWorking = (s: string): boolean => s === "active";

export function AiStatusBanner() {
  const { t } = useI18n();
  const [meta, setMeta] = useState<Meta | null>(null);
  const [dismissed, setDismissed] = useState(() => {
    try {
      return sessionStorage.getItem(DISMISS_KEY) === "1";
    } catch {
      return false;
    }
  });

  useEffect(() => {
    let cancelled = false;
    function tick() {
      api.getMeta().then((m) => !cancelled && setMeta(m)).catch(() => {});
    }
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  const status = deriveStatus(meta);
  if (status === "loading") return null;
  // A dismissal only ever suppresses the reassuring "active" state for the
  // rest of this browser session - if the LLM later goes offline or the
  // model goes missing, that's worth surfacing again regardless of an
  // earlier dismiss, so it's never silenced.
  if (status === "active" && dismissed) return null;
  if (quietWhenWorking(status)) return null;  // working AI needs no banner; the assistant panel shows it. Problems still show.

  let message = "";
  if (status === "active") message = t("ai.active");
  else if (status === "disabled") message = t("ai.disabled");
  else if (meta?.llm_status === "model_missing") message = t("ai.modelMissing").replace("{model}", meta.llm_provider ?? "");
  else message = t("ai.offline");

  const style = STYLES[status];
  const Icon = status === "offline" ? AlertTriangle : Sparkles;

  return (
    <div className={`flex items-center gap-2.5 border-b px-5 py-2 text-xs ${style.bar}`}>
      <Icon size={14} strokeWidth={2.25} className={`shrink-0 ${style.icon}`} />
      <span className="flex-1 font-medium text-text/90">{message}</span>
      {status === "active" && (
        <button
          onClick={() => {
            setDismissed(true);
            try {
              sessionStorage.setItem(DISMISS_KEY, "1");
            } catch {
              // session-only, fine if it can't persist
            }
          }}
          aria-label={t("alerts.dismiss")}
          title={t("alerts.dismiss")}
          className="shrink-0 rounded p-0.5 text-muted transition-colors hover:text-text"
        >
          <X size={13} strokeWidth={2} />
        </button>
      )}
    </div>
  );
}
