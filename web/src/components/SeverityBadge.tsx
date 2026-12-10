import { useI18n } from "../i18n/I18nContext";
import type { Severity } from "../api/types";

const COLORS: Record<Severity, string> = {
  critical: "bg-critical/12 text-critical border-critical/35",
  warning: "bg-warning/12 text-warning border-warning/35",
  info: "bg-accent/12 text-accent border-accent/35",
};

const DOT: Record<Severity, string> = {
  critical: "bg-critical",
  warning: "bg-warning",
  info: "bg-accent",
};

export function SeverityBadge({ severity }: { severity: Severity }) {
  const { t } = useI18n();
  return (
    <span className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-xs font-medium tracking-wide ${COLORS[severity]}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${DOT[severity]}`} />
      {t(`severity.${severity}`)}
    </span>
  );
}
