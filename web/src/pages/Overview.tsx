import { useEffect, useRef, useState } from "react";
import { Cpu, Database, HardDrive, RefreshCw, Users } from "lucide-react";

import { api } from "../api/client";
import type { FindingsSummary, Snapshot, WaitTypeExplanations } from "../api/types";
import { FindingsSummaryCard } from "../components/FindingsSummaryCard";
import { HealthVerdictBanner } from "../components/HealthVerdictBanner";
import { PulseStrip, type PulsePoint } from "../components/PulseStrip";
import { ResourceTile, type TileStatus } from "../components/ResourceTile";
import { StatCard } from "../components/StatCard";
import { TrendCharts } from "../components/TrendCharts";
import { useI18n } from "../i18n/I18nContext";
import { Loading } from "../components/Loading";

const POLL_MS = 10000;
const MAX_POINTS = 40;

// One shared per-poll snapshot point, extended from the original
// batchRequests/blocked pair (still used by PulseStrip) to also carry
// whichever real resource numbers the Resource overview tiles trend below -
// same in-memory accumulation technique, just more fields per tick. Nothing
// here is fabricated: every field is read straight off GET /api/state, the
// same response the rest of this page already renders.
interface HistoryPoint extends PulsePoint {
  cpuPct: number | null;
  sessionsTotal: number | null;
  tempdbTotalMb: number | null;
  storageUsedPct: number | null;
}

function formatBytesFromKb(kb?: number) {
  if (!kb) return "—";
  const gb = kb / 1024 / 1024;
  return `${gb.toFixed(1)} GB`;
}

function formatUptime(seconds?: number): string {
  if (seconds === undefined || seconds === null) return "—";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

// Cumulative SQL Server wait totals never reset on their own, so a raw
// number is meaningless without a time window - this always shows "how
// much accumulated in roughly the last minute" instead.
function formatWaitDelta(deltaMs: number): string {
  const totalSeconds = deltaMs / 1000;
  if (totalSeconds < 60) return `${totalSeconds.toFixed(1)}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = Math.round(totalSeconds % 60);
  if (minutes < 60) return `${minutes}m ${seconds}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

function pluck(history: HistoryPoint[], key: keyof HistoryPoint): number[] {
  return history.map((p) => p[key]).filter((v): v is number => v !== null && v !== undefined);
}

export function Overview({ embedded = false }: { embedded?: boolean }) {
  const { t, lang } = useI18n();
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [summary, setSummary] = useState<FindingsSummary | null>(null);
  const [error, setError] = useState(false);
  const historyRef = useRef<HistoryPoint[]>([]);
  const [history, setHistory] = useState<HistoryPoint[]>([]);
  const [waitExplanations, setWaitExplanations] = useState<WaitTypeExplanations>({});
  const [explaining, setExplaining] = useState(false);
  const explainedRef = useRef<Set<string>>(new Set());
  const [refreshing, setRefreshing] = useState(false);

  async function tick() {
    try {
      const [state, findingsSummary] = await Promise.all([api.getState(), api.getFindingsSummary()]);
      setSnapshot(state);
      setSummary(findingsSummary);
      setError(false);

      const cpuPct = state.data.cpu_utilization?.SQLProcessUtilization ?? null;
      const sessionsTotal = state.data.sessions.total ?? null;
      const tempdb = state.data.tempdb;
      const tempdbTotalMb =
        tempdb.user_objects_mb != null || tempdb.internal_objects_mb != null || tempdb.version_store_mb != null
          ? (tempdb.user_objects_mb ?? 0) + (tempdb.internal_objects_mb ?? 0) + (tempdb.version_store_mb ?? 0)
          : null;
      const volumes = state.data.disk_free.filter((v) => v.pct_free != null);
      const storageUsedPct =
        volumes.length > 0 ? 100 - volumes.reduce((sum, v) => sum + v.pct_free, 0) / volumes.length : null;

      const point: HistoryPoint = {
        t: Date.now(),
        batchRequests: state.data.counters["Batch Requests/sec"] ?? 0,
        blocked: state.data.sessions.blocked ?? 0,
        cpuPct,
        sessionsTotal,
        tempdbTotalMb,
        storageUsedPct,
      };
      historyRef.current = [...historyRef.current, point].slice(-MAX_POINTS);
      setHistory(historyRef.current);
    } catch {
      setError(true);
    }
  }

  useEffect(() => {
    let cancelled = false;
    async function guardedTick() {
      if (cancelled) return;
      await tick();
    }
    guardedTick();
    const id = setInterval(guardedTick, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Fetch plain-language explanations for whichever wait types are
  // currently showing - only for names we haven't already asked about.
  // The backend caches by wait_type name forever, so repeat visits are
  // instant; only genuinely new wait types trigger a real (LLM) lookup.
  useEffect(() => {
    if (!snapshot) return;
    const names = snapshot.data.top_waits.map((w) => w.wait_type);
    const unexplained = names.filter((n) => !explainedRef.current.has(n));
    if (unexplained.length === 0) return;

    unexplained.forEach((n) => explainedRef.current.add(n));
    setExplaining(true);
    api
      .explainWaitTypes(unexplained)
      .then((result) => setWaitExplanations((prev) => ({ ...prev, ...result })))
      .catch(() => {})
      .finally(() => setExplaining(false));
  }, [snapshot]);

  async function handleRefresh() {
    setRefreshing(true);
    try {
      await tick();
    } finally {
      setRefreshing(false);
    }
  }

  if (error && !snapshot) {
    return <p className="text-muted">{t("overview.noData")}</p>;
  }
  if (!snapshot) {
    return <Loading />;
  }

  const { counters, sessions, top_waits, tempdb, sys_info, disk_free } = snapshot.data;
  const latest = history[history.length - 1];

  const cpuStatus: TileStatus = latest?.cpuPct == null ? "unknown" : latest.cpuPct >= 80 ? "elevated" : "normal";
  const sessionsStatus: TileStatus = sessions.blocked ? "elevated" : "normal";
  const worstDiskPct = disk_free.length > 0 ? Math.min(...disk_free.map((v) => v.pct_free)) : null;
  const storageStatus: TileStatus =
    worstDiskPct == null ? "unknown" : worstDiskPct < 5 ? "critical" : worstDiskPct < 15 ? "elevated" : "normal";

  const totalWaitMs = top_waits.reduce((sum, w) => sum + (w.delta_ms ?? 0), 0);

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-3">
        {embedded ? <span /> : (
          <div>
            <h1 className="text-xl font-semibold text-text">{t("overview.title")}</h1>
            <p className="mt-0.5 text-sm text-muted">{t("overview.subtitle")}</p>
          </div>
        )}
        <div className="flex items-center gap-2">
          <button
            onClick={handleRefresh}
            disabled={refreshing}
            className="flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-2 text-xs font-medium text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-50"
          >
            <RefreshCw size={13} strokeWidth={2.25} className={refreshing ? "animate-spin" : ""} />
            {t("common.refresh")}
          </button>
        </div>
      </div>

      <HealthVerdictBanner />

      {summary && <FindingsSummaryCard summary={summary} />}

      <PulseStrip data={history} />

      <div>
        <h3 className="mb-3 text-sm font-semibold text-text">{t("overview.resourceOverview")}</h3>
        <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
          <ResourceTile
            icon={Cpu}
            label={t("overview.cpuUtilization")}
            value={latest?.cpuPct != null ? latest.cpuPct.toFixed(0) : "—"}
            unit="%"
            status={cpuStatus}
            statusLabel={cpuStatus === "elevated" ? t("overview.statusElevated") : cpuStatus === "normal" ? t("overview.statusNormal") : undefined}
            history={pluck(history, "cpuPct")}
            hint={t("overview.cpuUtilizationHint")}
          />
          <ResourceTile
            icon={Users}
            label={t("overview.sessions")}
            value={sessions.total != null ? String(sessions.total) : "—"}
            status={sessionsStatus}
            statusLabel={sessionsStatus === "elevated" ? t("overview.statusBlocked") : t("overview.statusNormal")}
            history={pluck(history, "sessionsTotal")}
            hint={t("overview.sessionsTotalHint")}
          />
          <ResourceTile
            icon={Database}
            label={t("overview.tempdb")}
            value={latest?.tempdbTotalMb != null ? latest.tempdbTotalMb.toFixed(0) : "—"}
            unit="MB"
            status="unknown"
            history={pluck(history, "tempdbTotalMb")}
          />
          <ResourceTile
            icon={HardDrive}
            label={t("overview.storage")}
            value={latest?.storageUsedPct != null ? latest.storageUsedPct.toFixed(0) : "—"}
            unit="%"
            status={storageStatus}
            statusLabel={
              storageStatus === "critical"
                ? t("overview.statusCritical")
                : storageStatus === "elevated"
                  ? t("overview.statusElevated")
                  : storageStatus === "normal"
                    ? t("overview.statusNormal")
                    : undefined
            }
            history={pluck(history, "storageUsedPct")}
          />
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatCard label={t("overview.cpuCount")} value={sys_info.cpu_count ?? "—"} hint={t("overview.cpuCountHint")} />
        <StatCard label={t("overview.memory")} value={formatBytesFromKb(sys_info.physical_memory_kb)} hint={t("overview.memoryHint")} />
        <StatCard label={t("overview.uptime")} value={formatUptime(sys_info.uptime_seconds)} hint={t("overview.uptimeHint")} />
        <StatCard
          label={t("overview.pageLifeExpectancy")}
          value={counters["Page life expectancy"]?.toFixed(0) ?? "—"}
          unit="s"
          hint={t("overview.pageLifeExpectancyTooltip")}
        />
      </div>

      <TrendCharts />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-xl border border-border bg-surface p-4">
          <h3 className="text-sm font-semibold text-text">{t("overview.topWaits")}</h3>
          <p className="mt-1 mb-3 text-xs text-muted">{t("overview.topWaitsCaption")}</p>
          {top_waits.length === 0 ? (
            <p className="text-sm text-muted">{t("overview.topWaitsCollecting")}</p>
          ) : (
            <div className="space-y-3.5">
              {top_waits.map((w) => {
                const exp = waitExplanations[w.wait_type];
                const pct = totalWaitMs > 0 && w.delta_ms != null ? (w.delta_ms / totalWaitMs) * 100 : 0;
                return (
                  <div key={w.wait_type}>
                    <div
                      className="mb-1 flex items-center justify-between font-data text-sm"
                      title={
                        w.window_seconds != null
                          ? t("overview.topWaitsRowTooltip").replace("{seconds}", w.window_seconds.toFixed(0))
                          : undefined
                      }
                    >
                      <span className="text-text/90">{w.wait_type}</span>
                      <span className="text-muted">{w.delta_ms != null ? formatWaitDelta(w.delta_ms) : "—"}</span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface2">
                      <div className="h-full rounded-full bg-accent" style={{ width: `${Math.max(pct, 2)}%` }} />
                    </div>
                    {exp ? (
                      <p className="mt-1 text-[12px] leading-snug text-muted">
                        {lang === "ar" ? exp.explanation_ar : exp.explanation_en}{" "}
                        {lang === "ar" ? exp.guidance_ar : exp.guidance_en}
                      </p>
                    ) : (
                      <p className="mt-1 text-[12px] italic text-muted/60">{t("overview.waitExplanationLoading")}</p>
                    )}
                  </div>
                );
              })}
              {explaining && <p className="text-[12px] italic text-muted">{t("overview.waitExplanationFirstTimeNote")}</p>}
            </div>
          )}
        </div>

        <div className="space-y-4">
          <div className="rounded-xl border border-border bg-surface p-4">
            <h3 className="text-sm font-semibold text-text">{t("overview.sessions")}</h3>
            <div className="mt-3 grid grid-cols-3 gap-3 font-data text-lg">
              <div title={t("overview.sessionsRunningHint")}>
                <div className="text-xs text-muted">{t("overview.running")}</div>
                {sessions.running ?? 0}
              </div>
              <div title={t("overview.sessionsBlockedHint")}>
                <div className="text-xs text-muted">{t("overview.blocked")}</div>
                <span className={sessions.blocked ? "text-warning" : ""}>{sessions.blocked ?? 0}</span>
              </div>
              <div title={t("overview.sessionsTotalHint")}>
                <div className="text-xs text-muted">{t("overview.total")}</div>
                {sessions.total ?? 0}
              </div>
            </div>
            <p className="mt-3 text-[12px] leading-snug text-muted">{t("overview.sessionsBlockedHint")}</p>
          </div>

          <div className="rounded-xl border border-border bg-surface p-4">
            <h3 className="text-sm font-semibold text-text">{t("overview.tempdb")}</h3>
            <div className="mt-3 grid grid-cols-3 gap-3 font-data text-sm">
              <div title={t("overview.tempdbUserHint")}>
                <div className="text-xs text-muted">User objects</div>
                {tempdb.user_objects_mb?.toFixed(0) ?? "—"} MB
              </div>
              <div title={t("overview.tempdbInternalHint")}>
                <div className="text-xs text-muted">Internal</div>
                {tempdb.internal_objects_mb?.toFixed(0) ?? "—"} MB
              </div>
              <div title={t("overview.tempdbVersionStoreHint")}>
                <div className="text-xs text-muted">Version store</div>
                {tempdb.version_store_mb?.toFixed(0) ?? "—"} MB
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-border bg-surface p-4">
            <h3 className="text-sm font-semibold text-text">{t("overview.diskFree")}</h3>
            <p className="mt-1 mb-3 text-xs text-muted">{t("overview.diskFreeHint")}</p>
            {disk_free.length === 0 ? (
              <p className="text-sm text-muted">{t("overview.diskFreeNone")}</p>
            ) : (
              <div className="grid grid-cols-2 gap-3">
                {disk_free.map((vol) => (
                  <div key={vol.volume_mount_point} className="rounded-lg border border-border p-3">
                    <div className="mb-1 truncate font-data text-xs text-muted" title={vol.volume_mount_point}>
                      {vol.volume_mount_point}
                    </div>
                    <div
                      className={`font-data text-xl ${
                        vol.pct_free < 5 ? "text-critical" : vol.pct_free < 15 ? "text-warning" : "text-text"
                      }`}
                    >
                      {vol.pct_free?.toFixed(0) ?? "—"}
                      <span className="ms-1 text-sm text-muted">%</span>
                    </div>
                    <div className="mt-0.5 text-[12px] text-muted">
                      {vol.available_gb?.toFixed(0) ?? "—"} / {vol.total_gb?.toFixed(0) ?? "—"} GB
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
