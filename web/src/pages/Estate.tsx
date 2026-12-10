import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Plus, RefreshCw } from "lucide-react";

import { api } from "../api/client";
import type { EstateResponse, Finding, FleetResponse, KindSpec, KindsResponse, NodeStatus } from "../api/types";
import { EventFeed } from "../components/estate/EventFeed";
import { Heatmap } from "../components/estate/Heatmap";
import { Outlook } from "../components/estate/Outlook";
import { HealthBar, StatusDot, TypeLane } from "../components/estate/TypeLane";
import { StatusPill, STATUS_TOKEN } from "../components/fleet/visuals";
import { groupEstate, statusOf } from "../estate";
import { useI18n } from "../i18n/I18nContext";
import { Loading } from "../components/Loading";

const POLL_MS = 30000;
const TALLY: NodeStatus[] = ["down", "critical", "warning", "ok", "paused"];

function Section({ title, hint, children }: { title: string; hint: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-border bg-surface">
      <header className="border-b border-border px-4 py-3">
        <h2 className="text-sm font-semibold text-text">{title}</h2>
        <p className="text-[12px] text-muted">{hint}</p>
      </header>
      <div className="p-3">{children}</div>
    </section>
  );
}

// The whole estate on one page: one verdict, the health of every database type (each lane holds
// any number of instances), and the most important open issues wherever they are.
export function Estate() {
  const { t, lang } = useI18n();
  const [fleet, setFleet] = useState<FleetResponse | null>(null);
  const [kinds, setKinds] = useState<KindsResponse | null>(null);
  const [issues, setIssues] = useState<Finding[]>([]);
  const [failed, setFailed] = useState(false);
  const [estate, setEstate] = useState<EstateResponse | null>(null);

  function load() {
    api.getFleet().then((f) => (setFleet(f), setFailed(false)), () => setFailed(true));
    api.getFindings({ scope: "all", status: "open" }).then(setIssues, () => {});
    api.getEstate(24).then(setEstate, () => {});
  }

  useEffect(() => {
    api.getKinds().then(setKinds, () => {});
    load();
    const id = window.setInterval(load, POLL_MS);
    return () => window.clearInterval(id);
  }, []);

  const specs = useMemo(() => Object.fromEntries((kinds?.kinds ?? []).map((k) => [k.kind, k])) as Record<string, KindSpec>, [kinds]);
  const nodes = fleet?.nodes ?? [];
  const groups = useMemo(() => groupEstate(nodes, specs), [nodes, specs]);
  const counts = useMemo(() => {
    const c: Record<NodeStatus, number> = { ok: 0, warning: 0, critical: 0, down: 0, paused: 0, pending: 0 };
    nodes.forEach((n) => (c[statusOf(n)] += 1));
    return c;
  }, [nodes]);
  const attention = nodes.filter((n) => ["down", "critical", "warning"].includes(statusOf(n)));
  const nodeOf = useMemo(() => Object.fromEntries(nodes.map((n) => [n.name, n])), [nodes]);
  const top = useMemo(() => {
    const serious = issues.filter((f) => f.severity !== "info");
    const firsts = [...new Map(serious.map((f) => [f.server_name, f])).values()];
    const seen = new Set(firsts.map((f) => f.id));
    return [...firsts, ...serious.filter((f) => !seen.has(f.id))].slice(0, 8);
  }, [issues]);
  const worst: NodeStatus = counts.down ? "down" : counts.critical ? "critical" : counts.warning ? "warning" : "ok";

  if (!fleet) {
    return (failed ? <p className="text-muted">{t("estate.unavailable")}</p> : <Loading />);
  }

  if (!nodes.length) {
    return (
      <div className="mx-auto max-w-lg rounded-xl border border-border bg-surface p-8 text-center">
        <h1 className="text-lg font-semibold text-text">{t("estate.emptyTitle")}</h1>
        <p className="mt-2 text-sm text-muted">{t("estate.emptyBody")}</p>
        <Link to="/databases?add=1" className="mt-5 inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-onAccent">
          <Plus size={16} /> {t("fleet.add")}
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-text">{t("estate.title")}</h1>
          <p className="mt-0.5 text-sm text-muted">
            {t("estate.subtitle").replace("{n}", String(nodes.length)).replace("{k}", String(groups.length))}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={load}
            aria-label={t("common.refresh")}
            className="flex h-10 w-10 items-center justify-center rounded-lg border border-border bg-surface text-muted hover:border-accent hover:text-accent"
          >
            <RefreshCw size={16} />
          </button>
          <Link to="/databases?add=1" className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 text-sm font-semibold text-onAccent hover:brightness-110">
            <Plus size={16} /> {t("fleet.add")}
          </Link>
        </div>
      </div>

      <section
        aria-label={t("estate.verdict")}
        className="rounded-xl border border-border bg-surface p-5"
        style={{ borderInlineStart: `4px solid ${STATUS_TOKEN[worst]}` }}
      >
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0">
            <p className="text-lg font-semibold text-text">
              {attention.length === 0
                ? t("estate.allHealthy").replace("{n}", String(nodes.length))
                : t("estate.needAttention").replace("{n}", String(attention.length)).replace("{total}", String(nodes.length))}
            </p>
            {attention.length > 0 && (
              <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-sm text-muted">
                {attention.slice(0, 6).map((n) => (
                  <span key={n.name} className="inline-flex items-center gap-1.5">
                    <StatusDot status={statusOf(n)} size={12} />
                    <span dir="auto" className="text-text">{n.name}</span>
                    <span className="text-xs">({n.kind_label})</span>
                  </span>
                ))}
              </p>
            )}
          </div>
          <dl className="flex flex-wrap gap-2">
            {TALLY.filter((s) => counts[s] || s === "ok").map((s) => (
              <div key={s} className="flex items-center gap-2 rounded-lg bg-surface2 px-3 py-1.5">
                <dt className="sr-only">{t(`fleet.status.${s}`)}</dt>
                <StatusPill status={s} label={t(`fleet.status.${s}`)} size="sm" />
                <dd className="font-data text-base tabular-nums text-text">{counts[s]}</dd>
              </div>
            ))}
          </dl>
        </div>
        <div className="mt-4">
          <HealthBar counts={counts} total={nodes.length} />
        </div>
      </section>

      {estate && (
        <>
          <Section title={t("estate.heatmapTitle")} hint={t("estate.heatmapHint")}>
            <Heatmap data={estate} nodes={nodes} />
          </Section>
          <div className="grid gap-5 xl:grid-cols-2">
            <Section title={t("estate.eventsTitle")} hint={t("estate.eventsHint")}>
              <EventFeed events={estate.events} />
            </Section>
            <Section title={t("estate.outlookTitle")} hint={t("estate.outlookHint")}>
              <Outlook items={estate.outlook} />
            </Section>
          </div>
        </>
      )}

      <div>
        <div className="mb-3 flex items-baseline justify-between gap-3">
          <h2 className="text-sm font-semibold text-text">{t("estate.byType")}</h2>
          <p className="text-xs text-muted">{t("estate.byTypeHint")}</p>
        </div>
        <div className="grid items-start gap-4 lg:grid-cols-2 2xl:grid-cols-3">
          {groups.map((g) => (
            <TypeLane key={g.family} group={g} info={kinds?.families[g.family]} />
          ))}
        </div>
      </div>

      <section aria-labelledby="top-issues" className="rounded-xl border border-border bg-surface">
        <header className="flex items-baseline justify-between gap-3 border-b border-border px-4 py-3">
          <h2 id="top-issues" className="text-sm font-semibold text-text">{t("estate.topIssues")}</h2>
          <Link to="/findings" className="text-xs font-medium text-accent hover:underline">
            {t("estate.allFindings").replace("{n}", String(issues.length))}
          </Link>
        </header>
        {top.length === 0 ? (
          <p className="px-4 py-6 text-sm text-muted">{t("estate.noIssues")}</p>
        ) : (
          <ul className="divide-y divide-border">
            {top.map((f) => {
              const n = nodeOf[f.server_name];
              return (
                <li key={f.id}>
                  <Link
                    to={`/findings?db=${encodeURIComponent(f.server_name)}`}
                    className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3 px-4 py-3 hover:bg-surface2"
                  >
                    <span
                      className="rounded px-1.5 py-0.5 text-[11px] font-semibold"
                      style={{ color: STATUS_TOKEN[f.severity === "critical" ? "critical" : "warning"], background: `color-mix(in srgb, ${STATUS_TOKEN[f.severity === "critical" ? "critical" : "warning"]} 14%, transparent)` }}
                    >
                      {t(`severity.${f.severity}`)}
                    </span>
                    <span dir="auto" className="truncate text-sm text-text">{lang === "ar" ? f.title_ar : f.title_en}</span>
                    <span className="flex items-center gap-1.5 text-xs text-muted">
                      {n && <StatusDot status={statusOf(n)} size={11} />}
                      <span dir="auto">{f.server_name}</span>
                      {n && <span className="hidden md:inline">· {n.kind_label}</span>}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
