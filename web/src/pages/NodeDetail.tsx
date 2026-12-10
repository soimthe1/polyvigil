import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ChevronLeft, LoaderCircle, Pause, Pencil, Play, RefreshCw, Trash2 } from "lucide-react";

import { api } from "../api/client";
import type { KindsResponse, MetricGroup, MetricSpec, NodeDetail as Detail, NodeStatus } from "../api/types";
import { FindingCard } from "../components/FindingCard";
import { MetricTile } from "../components/fleet/MetricTile";
import { NodeDrawer } from "../components/fleet/NodeDrawer";
import { ago, formatMetric } from "../components/fleet/format";
import { FamilyGlyph, STATUS_TOKEN, StatusPill } from "../components/fleet/visuals";
import { InventoryTable } from "../components/estate/InventoryTable";
import { DbaBrief } from "../components/estate/DbaBrief";
import { CorrelationInsights } from "../components/CorrelationInsights";
import { useI18n } from "../i18n/I18nContext";
import { useFleet } from "../components/estate/FleetContext";

const WINDOWS = [1, 6, 24, 72];

// Metrics are shown in sections, the same five for every type, so any database page reads alike.
const SECTIONS: MetricGroup[] = ["health", "workload", "resources", "data", "about"];

export function NodeDetail({ nodeId: fixedId, embedded = false }: { nodeId?: number; embedded?: boolean } = {}) {
  const { id } = useParams();
  const nodeId = fixedId ?? Number(id);
  const navigate = useNavigate();
  const { t, lang } = useI18n();
  const { role } = useFleet();
  const isAdmin = role === "admin";  // only admins change or remove a database
  const canOperate = isAdmin || role === "operator";  // operators also run checks and pause
  const [hours, setHours] = useState(6);
  const [data, setData] = useState<Detail | null>(null);
  const [kinds, setKinds] = useState<KindsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<"" | "check" | "pause" | "delete">("");
  const [confirmDelete, setConfirmDelete] = useState(false);

  const load = useCallback(() => {
    api
      .getNode(nodeId, hours)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [nodeId, hours]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 15000);
    return () => clearInterval(timer);
  }, [load]);
  useEffect(() => {
    api.getKinds().then(setKinds).catch(() => {});
  }, []);

  const spec = useMemo(() => kinds?.kinds.find((k) => k.kind === data?.node.kind), [kinds, data]);

  if (error && !data) {
    return (
      <div className="space-y-3">
        <BackLink />
        <p role="alert" className="text-critical">{error}</p>
      </div>
    );
  }
  if (!data || !spec) {
    return <div className="h-64 animate-pulse rounded-2xl bg-surface" aria-busy="true" />;
  }

  const node = data.node;
  const status = (node.status ?? "pending") as NodeStatus;
  const latency = spec.metrics.find((m) => m.key === "latency_ms");
  const checkMs = spec.metrics.find((m) => m.key === "check_ms");
  const body = spec.metrics.filter((m) => m.key !== "latency_ms" && m.key !== "check_ms");
  const numeric = body.filter((m) => m.unit !== "text");
  const reported = (m: MetricSpec) => node.metrics[m.key] !== null && node.metrics[m.key] !== undefined;
  const sections = SECTIONS.map((g) => ({
    group: g,
    metrics: numeric.filter((m) => (m.group ?? "data") === g && reported(m)).sort((a, b) => Number(b.chart) - Number(a.chart)),
  })).filter((sec) => sec.metrics.length > 0);
  const missing = numeric.filter((m) => !reported(m));
  const about = kinds?.families[node.family];
  const text = body.filter((m) => m.unit === "text");

  async function act(kind: "check" | "pause" | "delete") {
    setBusy(kind);
    try {
      if (kind === "check") await api.checkNodeNow(nodeId);
      if (kind === "pause") await api.pauseNode(nodeId, !node.enabled);
      if (kind === "delete") {
        await api.deleteNode(nodeId);
        navigate("/databases");
        return;
      }
      setTimeout(load, kind === "check" ? 4000 : 300);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="space-y-6">
      {!embedded && <BackLink />}

      <header
        className="relative overflow-hidden rounded-2xl border border-border bg-surface p-5"
        style={{ borderColor: ["critical", "down"].includes(status) ? `color-mix(in srgb, ${STATUS_TOKEN[status]} 50%, var(--border))` : undefined }}
      >
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 start-0 w-1"
          style={{ background: `var(--fam-${node.family})` }}
        />
        <div className="flex flex-wrap items-start gap-4">
          <FamilyGlyph family={node.family} kind={node.kind} size={52} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-3">
              <h1 dir="auto" className="truncate text-2xl font-semibold tracking-tight text-text">{node.name}</h1>
              <StatusPill status={status} label={t(`fleet.status.${status}`)} />
            </div>
            <p className="mt-1 text-sm text-muted">
              {node.kind_label}
              {node.version ? ` ${node.version}` : ""} · <span className="font-data" dir="ltr">{node.host}:{node.port}</span>
            </p>
            {about && !embedded && <p className="mt-1 text-sm text-muted">{lang === "ar" ? about.about_ar : about.about_en}</p>}
            <p className="mt-1 text-xs text-muted">
              {t("fleet.lastCheck")} {ago(node.last_checked_at, lang)} ·{" "}
              {t("fleet.form.every").replace("{n}", node.interval_seconds < 60 ? `${node.interval_seconds} s` : `${node.interval_seconds / 60} min`)}
              {node.updated_by ? ` · ${t("fleet.changedBy").replace("{u}", node.updated_by)}` : ""}
            </p>
            {node.tags.length > 0 && (
              <ul className="mt-2 flex flex-wrap gap-1.5">
                {node.tags.map((tag) => (
                  <li key={tag} className="rounded-full border border-border px-2 py-0.5 text-[12px] text-muted">
                    {tag}
                  </li>
                ))}
              </ul>
            )}
          </div>
          {canOperate && <div className="flex flex-wrap items-center gap-2">
            <ActionButton onClick={() => act("check")} busy={busy === "check"} icon={<RefreshCw size={15} />} label={t("fleet.checkNow")} />
            {isAdmin && <ActionButton onClick={() => setEditing(true)} icon={<Pencil size={15} />} label={t("fleet.edit")} />}
            <ActionButton
              onClick={() => act("pause")}
              busy={busy === "pause"}
              icon={node.enabled ? <Pause size={15} /> : <Play size={15} />}
              label={node.enabled ? t("fleet.pause") : t("fleet.resume")}
            />
            {isAdmin && <span className="mx-1 h-6 w-px bg-border" aria-hidden="true" />}
            {!isAdmin ? null : confirmDelete ? (
              <span className="flex items-center gap-2 rounded-lg bg-critical/10 px-2 py-1 text-xs text-critical">
                {t("fleet.confirmDelete")}
                <button type="button" onClick={() => act("delete")} className="rounded bg-critical px-2 py-1 font-semibold text-white">
                  {busy === "delete" ? <LoaderCircle size={14} className="animate-spin" /> : t("fleet.delete")}
                </button>
                <button type="button" onClick={() => setConfirmDelete(false)} className="px-1 text-muted hover:text-text">
                  {t("fleet.cancel")}
                </button>
              </span>
            ) : (
              <ActionButton onClick={() => setConfirmDelete(true)} icon={<Trash2 size={15} />} label={t("fleet.delete")} danger />
            )}
          </div>}
        </div>
        {status === "down" && node.error && (
          <p role="alert" className="mt-4 rounded-lg bg-critical/10 px-3 py-2 text-sm text-critical">
            {node.error}
          </p>
        )}
      </header>

      <DbaBrief data={data} />
      <CorrelationInsights server={node.name} />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-text">{t("fleet.health")}</h2>
        <div role="radiogroup" aria-label={t("fleet.window")} className="flex rounded-lg border border-border bg-surface p-1">
          {WINDOWS.map((h) => (
            <button
              key={h}
              type="button"
              role="radio"
              aria-checked={hours === h}
              onClick={() => setHours(h)}
              className={`min-h-[30px] rounded-md px-3 text-xs font-medium ${hours === h ? "bg-surface2 text-text" : "text-muted hover:text-text"}`}
            >
              {h < 24 ? `${h}h` : `${h / 24}d`}
            </button>
          ))}
        </div>
      </div>

      <section className="grid gap-3 md:grid-cols-[1.2fr_1fr_1fr]">
        <div className="rounded-xl border border-border bg-surface p-4">
          <h3 className="text-xs font-medium text-muted">{t("fleet.availability")}</h3>
          <p className="mt-1 font-data text-[28px] font-medium leading-none tabular-nums text-text">
            {data.availability_pct === null ? "—" : formatMetric(data.availability_pct, "pct", lang).value}
            <span className="ms-1 text-sm font-normal text-muted">%</span>
          </p>
          <StatusTimeline statuses={data.statuses} />
          <p className="mt-2 text-xs text-muted">
            {t("fleet.availabilityHint").replace("{n}", String(data.samples)).replace("{h}", String(hours))}
          </p>
        </div>
        {latency && <MetricTile spec={latency} value={node.metrics.latency_ms} series={data.series.latency_ms} />}
        {checkMs && <MetricTile spec={checkMs} value={node.metrics.check_ms} series={data.series.check_ms} />}
      </section>

      {text.length > 0 && (
        <dl className="flex flex-wrap gap-x-8 gap-y-3 rounded-xl border border-border bg-surface px-5 py-4">
          {text.map((m) => (
            <div key={m.key}>
              <dt className="text-xs text-muted">{m.label[lang]}</dt>
              <dd className="font-data text-base text-text">{String(node.metrics[m.key] ?? "—")}</dd>
              {m.hint[lang] && <dd className="max-w-xs text-[12px] text-muted">{m.hint[lang]}</dd>}
            </div>
          ))}
        </dl>
      )}

      {sections.map((sec) => (
        <section key={sec.group} aria-labelledby={`sec-${sec.group}`} className="space-y-3">
          <div>
            <h2 id={`sec-${sec.group}`} className="text-sm font-semibold text-text">{t(`metricGroup.${sec.group}`)}</h2>
            <p className="text-xs text-muted">{t(`metricGroup.${sec.group}Hint`)}</p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {sec.metrics.map((m) => (
              <MetricTile key={m.key} spec={m} value={node.metrics[m.key]} series={data.series[m.key]} />
            ))}
          </div>
        </section>
      ))}
      {spec.inventory && (data.info.inventory?.length ?? 0) > 0 && (
        <InventoryTable label={spec.inventory.label[lang]} columns={spec.inventory.columns} rows={data.info.inventory ?? []} />
      )}
      {missing.length > 0 && status !== "down" && (
        <p className="text-xs text-muted">
          {t("metricGroup.notReported")} {missing.map((m) => m.label[lang]).join(", ")}
        </p>
      )}
      {node.kind === "influxdb" && (
        <Link to={`/queries?engine=${encodeURIComponent(node.name)}`} className="inline-block text-sm font-medium text-accent hover:underline">
          {t("queryHub.seeSlowest")}
        </Link>
      )}

      <section aria-labelledby="issues-title" className="space-y-3">
        <h2 id="issues-title" className="text-sm font-semibold text-text">
          {t("fleet.openIssues")} <span className="font-normal text-muted">{data.findings.length}</span>
        </h2>
        {data.findings.length === 0 ? (
          <p className="rounded-xl border border-border bg-surface p-5 text-sm text-muted">{t("fleet.noIssues")}</p>
        ) : (
          <div className="space-y-3">
            {data.findings.map((f) => (
              <FindingCard key={f.id} finding={f} onResolved={load} />
            ))}
          </div>
        )}
      </section>

      {editing && kinds && (
        <NodeDrawer
          kinds={kinds}
          editing={node}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            load();
          }}
        />
      )}
    </div>
  );
}

function BackLink() {
  const { t } = useI18n();
  return (
    <Link to="/databases" className="inline-flex items-center gap-1 text-sm text-muted hover:text-text">
      <ChevronLeft size={16} className="rtl:rotate-180" aria-hidden="true" />
      {t("fleet.title")}
    </Link>
  );
}

function ActionButton({
  onClick,
  icon,
  label,
  busy,
  danger,
}: {
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
  busy?: boolean;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={busy}
      className={`inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border px-3 text-sm font-medium transition-colors disabled:opacity-50 ${
        danger ? "border-critical/40 text-critical hover:bg-critical/10" : "border-border text-text hover:bg-surface2"
      }`}
    >
      {busy ? <LoaderCircle size={15} className="animate-spin" /> : icon}
      {label}
    </button>
  );
}

function StatusTimeline({ statuses }: { statuses: [string, NodeStatus][] }) {
  const { t, lang } = useI18n();
  if (statuses.length === 0) return <div className="mt-3 h-6 rounded bg-surface2" />;
  return (
    <div className="mt-3">
      <div className="flex h-6 items-stretch gap-px overflow-hidden rounded" aria-hidden="true">
        {statuses.map(([at, s], i) => (
          <span
            key={`${at}-${i}`}
            className="flex-1"
            title={`${new Date(at + "Z").toLocaleString(lang === "ar" ? "ar" : "en")} · ${t(`fleet.status.${s}`)}`}
            style={{ background: STATUS_TOKEN[s], opacity: s === "ok" ? 0.5 : 1 }}
          />
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-muted">
        <span>{new Date(statuses[0][0] + "Z").toLocaleTimeString(lang === "ar" ? "ar" : "en", { hour: "2-digit", minute: "2-digit" })}</span>
        <span>{t("fleet.now")}</span>
      </div>
    </div>
  );
}
