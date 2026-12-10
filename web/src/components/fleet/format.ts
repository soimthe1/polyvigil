import type { MetricSpec } from "../../api/types";

// Latin digits in both languages, like the rest of the console (data reads the same for everyone).
const nf = (_lang: string, digits = 0) => new Intl.NumberFormat("en-US", { maximumFractionDigits: digits });

export function formatBytes(v: number, lang: string): string {
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${nf(lang, v < 10 && i > 0 ? 1 : 0).format(v)} ${units[i]}`;
}

export function formatDuration(seconds: number, lang: string): string {
  const ar = lang === "ar";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const f = nf(lang);
  if (d) return ar ? `${f.format(d)} ي ${f.format(h)} س` : `${d}d ${h}h`;
  if (h) return ar ? `${f.format(h)} س ${f.format(m)} د` : `${h}h ${m}m`;
  if (m) return ar ? `${f.format(m)} د` : `${m}m`;
  return ar ? `${f.format(Math.round(seconds))} ث` : `${Math.round(seconds)}s`;
}

/** Value and unit split, so the number can be large and the unit small. */
export function formatMetric(value: unknown, unit: MetricSpec["unit"], lang: string): { value: string; unit: string } {
  if (value === null || value === undefined || value === "") return { value: "—", unit: "" };
  if (typeof value === "string") return { value, unit: "" };
  const v = Number(value);
  switch (unit) {
    case "pct":
      return { value: nf(lang, 1).format(v), unit: "%" };
    case "ms":
      return { value: nf(lang, v < 10 ? 1 : 0).format(v), unit: "ms" };
    case "s":
      return { value: formatDuration(v, lang), unit: "" };
    case "bytes": {
      const [num, u] = formatBytes(v, lang).split(" ");
      return { value: num, unit: u };
    }
    case "bytes_rate": {
      const [num, u] = formatBytes(v, lang).split(" ");
      return { value: num, unit: `${u}/s` };
    }
    case "per_sec":
      return { value: nf(lang, v < 10 ? 2 : 0).format(v), unit: "/s" };
    case "ratio":
      return { value: nf(lang, 2).format(v), unit: "×" };
    default:
      return {
        value: Math.abs(v) >= 10000
          ? new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(v)
          : nf(lang, 1).format(v),
        unit: "",
      };
  }
}

export function metricLevel(spec: MetricSpec, value: unknown): "ok" | "warning" | "critical" | null {
  if (typeof value !== "number") return null;
  const breached = (limit: number | null) =>
    limit !== null && (spec.dir === "above" ? value >= limit : value <= limit);
  if (breached(spec.crit)) return "critical";
  if (breached(spec.warn)) return "warning";
  return spec.warn !== null || spec.crit !== null ? "ok" : null;
}

export function ago(iso: string | null, lang: string): string {
  if (!iso) return "—";
  const seconds = Math.max(0, (Date.now() - new Date(iso + (iso.endsWith("Z") ? "" : "Z")).getTime()) / 1000);
  const rtf = new Intl.RelativeTimeFormat(lang === "ar" ? "ar" : "en", { numeric: "auto" });
  if (seconds < 60) return rtf.format(-Math.round(seconds), "second");
  if (seconds < 3600) return rtf.format(-Math.round(seconds / 60), "minute");
  if (seconds < 86400) return rtf.format(-Math.round(seconds / 3600), "hour");
  return rtf.format(-Math.round(seconds / 86400), "day");
}
