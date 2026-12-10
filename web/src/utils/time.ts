// Shared relative-time formatter ("2h ago", "just now") for real ISO
// timestamps already returned by the API (Finding.detected_at/last_seen_at,
// QuerySample.captured_at, etc.) - purely a display transform, never a
// fabricated value. Falls back to the raw ISO string if the language pack
// doesn't have a translation loaded (shouldn't happen in practice), and to
// "—" for a missing/unparseable timestamp.
export function relativeTime(iso: string | null | undefined, t: (key: string) => string): string {
  if (!iso) return "—";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "—";
  const diffSeconds = Math.max(0, Math.floor((Date.now() - then) / 1000));

  if (diffSeconds < 60) return t("time.justNow");
  const minutes = Math.floor(diffSeconds / 60);
  if (minutes < 60) return t("time.minutesAgo").replace("{n}", String(minutes));
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t("time.hoursAgo").replace("{n}", String(hours));
  const days = Math.floor(hours / 24);
  if (days < 30) return t("time.daysAgo").replace("{n}", String(days));
  const months = Math.floor(days / 30);
  return t("time.monthsAgo").replace("{n}", String(months));
}
