import { useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";

import type { InventoryColumn } from "../../api/types";
import { useI18n } from "../../i18n/I18nContext";
import { formatBytes, formatMetric } from "../fleet/format";

// What is inside a database (its databases, collections, labels...), sortable by any column.
// Numbers are right-aligned with tabular digits so columns compare at a glance.
type Row = Record<string, unknown>;

function cell(v: unknown, unit: InventoryColumn["unit"], lang: string): string {
  if (v === null || v === undefined || v === "") return "—";
  if (unit === "bytes_rate" && typeof v === "number") return `${formatBytes(v, lang)}/s`;
  if (unit === "text") return String(v);
  const f = formatMetric(v, unit as never, lang);
  return `${f.value}${f.unit ? ` ${f.unit}` : ""}`;
}

export function InventoryTable({ label, columns, rows }: { label: string; columns: InventoryColumn[]; rows: Row[] }) {
  const { t, lang } = useI18n();
  const [sort, setSort] = useState<{ key: string; desc: boolean } | null>(null);
  const sorted = sort
    ? [...rows].sort((a, b) => {
        const x = a[sort.key], y = b[sort.key];
        const r = typeof x === "number" && typeof y === "number" ? x - y : String(x ?? "").localeCompare(String(y ?? ""));
        return sort.desc ? -r : r;
      })
    : rows;
  return (
    <section aria-labelledby="inv-title" className="overflow-hidden rounded-xl border border-border bg-surface">
      <header className="flex items-baseline justify-between gap-3 border-b border-border px-4 py-3">
        <h2 id="inv-title" className="text-sm font-semibold text-text">
          {label} <span className="font-normal text-muted">{rows.length}</span>
        </h2>
        <p className="text-[12px] text-muted">{t("inventory.hint")}</p>
      </header>
      <div className="scroll-thin max-h-[420px] overflow-auto">
        <table className="w-full text-[13px]">
          <thead className="sticky top-0 bg-surface2/95 backdrop-blur">
            <tr>
              {columns.map((c) => {
                const numeric = c.unit !== "text";
                const active = sort?.key === c.key;
                return (
                  <th
                    key={c.key}
                    scope="col"
                    aria-sort={active ? (sort!.desc ? "descending" : "ascending") : "none"}
                    className={`whitespace-nowrap px-3 py-2 font-medium text-muted ${numeric ? "text-end" : "text-start"}`}
                  >
                    <button
                      type="button"
                      onClick={() => setSort({ key: c.key, desc: active ? !sort!.desc : numeric })}
                      className="inline-flex items-center gap-1 hover:text-text"
                    >
                      {c.label[lang]}
                      {active && (sort!.desc ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {sorted.map((r, i) => (
              <tr key={String(r.name ?? i)} className="hover:bg-surface2/60">
                {columns.map((c, j) => {
                  const v = r[c.key];
                  const status = c.key === "status" ? String(v ?? "") : "";
                  const bad = status && !["online", "green", "ok"].includes(status);
                  return (
                    <td
                      key={c.key}
                      dir={c.unit === "text" ? "auto" : "ltr"}
                      className={`px-3 py-2 ${c.unit === "text" ? "text-start" : "whitespace-nowrap text-end font-data tabular-nums"} ${
                        j === 0 ? "font-medium text-text" : bad ? "text-warning" : "text-text/90"
                      }`}
                    >
                      {cell(v, c.unit, lang)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
