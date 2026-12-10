export function StatCard({
  label,
  value,
  unit,
  hint,
}: {
  label: string;
  value: string | number;
  unit?: string;
  hint?: string;
}) {
  return (
    <div className="rounded-xl border border-border bg-surface p-4" title={hint}>
      <div className="text-[12px] uppercase tracking-wider text-muted mb-1">{label}</div>
      <div className="font-data text-2xl text-text">
        {value}
        {unit && <span className="text-sm text-muted ms-1">{unit}</span>}
      </div>
      {hint && <p className="text-[12px] text-muted mt-1.5 leading-snug">{hint}</p>}
    </div>
  );
}
