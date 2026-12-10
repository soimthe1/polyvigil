import { CircleCheck, CircleMinus, CircleX, Clock, TriangleAlert, type LucideIcon } from "lucide-react";

import type { SysState } from "../../api/types";
import { useI18n } from "../../i18n/I18nContext";

// Shared pieces of the System pages: a state pill (icon + word + colour, never colour alone),
// a page header and a titled panel.
const TOKEN: Record<SysState, string> = {
  ok: "var(--ok)", warning: "var(--warning)", down: "var(--critical)", off: "var(--paused)", pending: "var(--text-muted)",
};
const ICON: Record<SysState, LucideIcon> = { ok: CircleCheck, warning: TriangleAlert, down: CircleX, off: CircleMinus, pending: Clock };

export const sysColor = (s: SysState) => TOKEN[s];

export function SysPill({ state, size = "md" }: { state: SysState; size?: "sm" | "md" }) {
  const { t } = useI18n();
  const Icon = ICON[state];
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full font-medium ${size === "sm" ? "px-2 py-0.5 text-[12px]" : "px-2.5 py-1 text-xs"}`}
      style={{ color: TOKEN[state], background: `color-mix(in srgb, ${TOKEN[state]} 14%, transparent)` }}
    >
      <Icon size={size === "sm" ? 12 : 14} aria-hidden="true" />
      {t(`sys.state.${state}`)}
    </span>
  );
}

export function PageHeader({ title, subtitle, children }: { title: string; subtitle: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold text-text">{title}</h1>
        <p className="mt-0.5 text-sm text-muted">{subtitle}</p>
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  );
}

export function Panel({ title, hint, action, children, flush = false }: {
  title: string; hint?: string; action?: React.ReactNode; children: React.ReactNode; flush?: boolean;
}) {
  return (
    <section className="overflow-hidden rounded-xl border border-border bg-surface">
      <header className="flex flex-wrap items-baseline justify-between gap-3 border-b border-border px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-text">{title}</h2>
          {hint && <p className="text-[12px] text-muted">{hint}</p>}
        </div>
        {action}
      </header>
      <div className={flush ? "" : "p-4"}>{children}</div>
    </section>
  );
}

export function GhostButton({ onClick, busy, children }: { onClick: () => void; busy?: boolean; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={busy}
      className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-border bg-surface px-3 text-sm text-muted transition-colors hover:border-accent hover:text-text disabled:opacity-60"
    >
      {children}
    </button>
  );
}
