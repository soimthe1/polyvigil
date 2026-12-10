import { Sparkles } from "lucide-react";

import type { Finding, NodeDetail } from "../../api/types";
import { useI18n } from "../../i18n/I18nContext";
import { ago } from "../fleet/format";

// The AI-DBA view of one database: the written assessment (engine/telemetry/intelligence.py) and the
// seven duties a DBA answers for, each green or flagged from this database's open findings.
export const DUTIES = ["availability", "performance", "capacity", "security", "resilience", "configuration", "queries"] as const;
type Duty = (typeof DUTIES)[number];
const RANK = { critical: 2, warning: 1, info: 0 } as const;

export function areaOf(f: Finding): Duty {
  const a = (f.raw_data as { area?: string } | null)?.area;
  if (a && (DUTIES as readonly string[]).includes(a)) return a as Duty;
  return f.category === "query_analysis" ? "queries" : "availability";
}

export function DbaBrief({ data }: { data: NodeDetail }) {
  const { t, lang } = useI18n();
  const a = data.assessment;
  const worst: Record<Duty, { n: number; rank: number }> = Object.fromEntries(DUTIES.map((d) => [d, { n: 0, rank: -1 }])) as never;
  for (const f of data.findings) {
    const w = worst[areaOf(f)];
    w.n += 1;
    w.rank = Math.max(w.rank, RANK[f.severity as keyof typeof RANK] ?? 0);
  }
  const tone = (rank: number) => (rank === 2 ? "critical" : rank === 1 ? "warning" : rank === 0 ? "accent" : "ok");
  return (
    <section aria-labelledby="dba-brief" className="rounded-xl border border-border bg-surface">
      <div className="flex flex-col gap-3 p-5 md:flex-row md:items-start">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-ai" style={{ background: "color-mix(in srgb, var(--ai) 14%, transparent)" }}>
          <Sparkles size={18} aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <h2 id="dba-brief" className="text-sm font-semibold text-text">{t("dba.title")}</h2>
          {a ? (
            <>
              <p dir="auto" className="mt-1.5 text-[15px] leading-relaxed text-text">{lang === "ar" ? a.ar : a.en}</p>
              <p className="mt-2 text-[12px] text-muted">
                {a.source === "llm" ? t("dba.byAi") : t("dba.byRules")}
                {a.generated_at && <> · {ago(a.generated_at, lang)}</>}
              </p>
            </>
          ) : (
            <p className="mt-1.5 text-sm text-muted">{t("dba.pending")}</p>
          )}
        </div>
      </div>
      <ul className="grid grid-cols-2 gap-px border-t border-border bg-border sm:grid-cols-4 lg:grid-cols-7" aria-label={t("dba.duties")}>
        {DUTIES.map((d) => {
          const w = worst[d];
          const c = tone(w.rank);
          return (
            <li key={d} className="bg-surface px-4 py-3">
              <span className="flex items-center gap-1.5 text-xs font-medium text-text">
                <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: `var(--${c})` }} aria-hidden="true" />
                {t(`dba.duty.${d}`)}
              </span>
              <span className="mt-0.5 block text-[12px] text-muted">
                {w.n === 0 ? t("dba.clear") : t("dba.open").replace("{n}", String(w.n))}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
