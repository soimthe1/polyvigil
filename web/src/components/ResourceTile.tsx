import type { LucideIcon } from "lucide-react";

import { Sparkline } from "./Sparkline";

export type TileStatus = "normal" | "elevated" | "critical" | "unknown";

const STATUS_DOT: Record<TileStatus, string> = {
  normal: "bg-ok",
  elevated: "bg-warning",
  critical: "bg-critical",
  unknown: "bg-muted",
};

const STATUS_TOKEN: Record<TileStatus, string> = {
  normal: "ok",
  elevated: "warning",
  critical: "critical",
  unknown: "accent",
};

export function ResourceTile({
  icon: Icon,
  label,
  value,
  unit,
  statusLabel,
  status = "unknown",
  history,
  hint,
}: {
  icon: LucideIcon;
  label: string;
  value: string;
  unit?: string;
  statusLabel?: string;
  status?: TileStatus;
  history: number[];
  hint?: string;
}) {
  return (
    <div className="rounded-xl border border-border bg-surface p-4" title={hint}>
      <div className="mb-3 flex items-center justify-between">
        <span className="flex items-center gap-2 text-xs font-medium text-muted">
          <Icon size={14} strokeWidth={2} />
          {label}
        </span>
      </div>
      <div className="font-data text-2xl text-text">
        {value}
        {unit && <span className="ms-1 text-sm text-muted">{unit}</span>}
      </div>
      <div className="my-2 -mx-1">
        <Sparkline data={history} token={STATUS_TOKEN[status]} />
      </div>
      {statusLabel && (
        <div className="flex items-center gap-1.5">
          <span className={`h-1.5 w-1.5 rounded-full ${STATUS_DOT[status]}`} />
          <span className="text-[12px] text-muted">{statusLabel}</span>
        </div>
      )}
    </div>
  );
}
