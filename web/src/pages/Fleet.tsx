import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ChevronRight, Plus, RefreshCw, Search } from "lucide-react";

import { api } from "../api/client";
import type { Family, FleetNode, FleetResponse, KindsResponse, NodeStatus } from "../api/types";
import { Constellation, nodeHref } from "../components/fleet/Constellation";
import { NodeCard } from "../components/fleet/NodeCard";
import { NodeDrawer } from "../components/fleet/NodeDrawer";
import { EngineIcon, FAMILY_ORDER, FamilyGlyph, STATUS_RANK, STATUS_TOKEN, StarShape, StatusPill } from "../components/fleet/visuals";
import { useI18n } from "../i18n/I18nContext";
import { useFleet } from "../components/estate/FleetContext";

const POLL_MS = 15000;
type Filter = "all" | NodeStatus;

export function Fleet() {
  const { t, lang } = useI18n();
  const isAdmin = useFleet().role === "admin";  // only admins add, change or remove databases
  const [fleet, setFleet] = useState<FleetResponse | null>(null);
  const [kinds, setKinds] = useState<KindsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();
  // ?add=1 opens the add drawer and ?family= preselects a type (links from Overview).
  const [drawer, setDrawer] = useState<{ kind?: string } | null>(() => {
    const add = params.get("add"); // ?add=1, or ?add=<kind> to open the form on that engine
    return add ? (add === "1" ? {} : { kind: add }) : null;
  });
  const [statusFilter, setStatusFilter] = useState<Filter>("all");
  const [family, setFamilyState] = useState<Family | "all">(() => (params.get("family") as Family) || "all");
  function setFamily(f: Family | "all") {
    setFamilyState(f);
    setParams(f === "all" ? {} : { family: f });
  }
  const [query, setQuery] = useState("");

  const load = useCallback(() => {
    api
      .getFleet()
      .then((f) => {
        setFleet(f);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  useEffect(() => {
    load();
    api.getKinds().then(setKinds).catch(() => {});
    const id = setInterval(load, POLL_MS);
    return () => clearInterval(id);
  }, [load]);

  const specByKind = useMemo(() => Object.fromEntries((kinds?.kinds ?? []).map((k) => [k.kind, k])), [kinds]);
  const nodes = fleet?.nodes ?? [];
  const attention = useMemo(
    () =>
      nodes
        .filter((n) => n.status && !["ok", "paused"].includes(n.status))
        .sort((a, b) => STATUS_RANK[a.status ?? "pending"] - STATUS_RANK[b.status ?? "pending"]),
    [nodes],
  );
  const visible = nodes.filter(
    (n) =>
      (statusFilter === "all" || (n.status ?? "pending") === statusFilter) &&
      (family === "all" || n.family === family) &&
      (!query || `${n.name} ${n.kind_label} ${n.host} ${n.tags.join(" ")}`.toLowerCase().includes(query.toLowerCase())),
  );
  const families = FAMILY_ORDER.filter((f) => nodes.some((n) => n.family === f));
  const sqlNodeExists = nodes.some((n) => n.deep && n.source === "console");
  const onlySql = nodes.length > 0 && nodes.every((n) => n.deep);

  if (!fleet) {
    return error ? (
      <p role="alert" className="text-critical">
        {error}
      </p>
    ) : (
      <div className="space-y-4" aria-busy="true">
        <div className="h-8 w-56 animate-pulse rounded bg-surface2" />
        <div className="h-[360px] animate-pulse rounded-2xl bg-surface" />
      </div>
    );
  }

  const counts = fleet.summary;
  const statusTabs: { key: Filter; n: number }[] = [
    { key: "all", n: nodes.length },
    ...(["down", "critical", "warning", "ok", "paused"] as NodeStatus[])
      .map((s) => ({ key: s as Filter, n: counts[s] ?? 0 }))
      .filter((x) => x.n > 0 || x.key === "ok"),
  ];

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-text">{t("fleet.title")}</h1>
          <p className="mt-1 text-sm text-muted">
            {t("fleet.subtitle").replace("{n}", String(nodes.length)).replace("{k}", String(new Set(nodes.map((n) => n.family)).size))}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={load}
            aria-label={t("fleet.refresh")}
            className="flex h-10 w-10 items-center justify-center rounded-lg border border-border text-muted hover:bg-surface2 hover:text-text"
          >
            <RefreshCw size={16} />
          </button>
          {isAdmin && <button
            type="button"
            onClick={() => setDrawer({})}
            className="inline-flex h-10 items-center gap-2 rounded-lg bg-accent px-4 text-sm font-semibold text-onAccent hover:brightness-110"
          >
            <Plus size={16} strokeWidth={2.5} />
            {t("fleet.add")}
          </button>}
        </div>
      </header>

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="lg:col-span-7">
          {kinds && <Constellation nodes={nodes} families={kinds.families} />}
        </div>
        <div className="relative lg:col-span-5">{/* the list takes the map's height and scrolls inside it */}
        <aside className="flex flex-col rounded-2xl border border-border bg-surface lg:absolute lg:inset-0" aria-labelledby="attention-title">
          <div className="border-b border-border px-4 py-3">
            <h2 id="attention-title" className="text-sm font-semibold text-text">
              {t("fleet.attention")}
            </h2>
            <p className="text-xs text-muted">{t("fleet.attentionHint")}</p>
          </div>
          {attention.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
              <svg width="44" height="44" viewBox="-22 -22 44 44" aria-hidden="true">
                <circle r="20" fill="color-mix(in srgb, var(--ok) 12%, transparent)" />
                <StarShape status="ok" r={9} />
              </svg>
              <p className="text-sm font-medium text-text">
                {t("fleet.allHealthy").replace("{n}", String(nodes.length))}
              </p>
              <p className="text-xs text-muted">{t("fleet.allHealthyHint")}</p>
            </div>
          ) : (
            <ul className="scroll-thin max-h-[470px] min-h-0 flex-1 divide-y divide-border overflow-y-auto lg:max-h-none">
              {attention.map((n) => (
                <li key={n.name}>
                  <Link
                    to={nodeHref(n)}
                    className="group flex items-center gap-3 px-4 py-3 hover:bg-surface2 focus-visible:bg-surface2 focus-visible:outline-none"
                  >
                    <span aria-hidden="true" className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg"
                      style={{ /* solid status colour: a thin tint over black reads brown */
                               background: `linear-gradient(145deg, ${STATUS_TOKEN[n.status ?? "pending"]}, color-mix(in srgb, ${STATUS_TOKEN[n.status ?? "pending"]} 72%, #000))`,
                               color: "#0B0D10", boxShadow: "inset 0 1px 0 rgb(255 255 255 / 0.25)" }}>
                      <EngineIcon kind={n.kind} family={n.family} size={18} mono />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span dir="auto" className="block truncate text-sm font-semibold text-text">{n.name}</span>
                      <span className="block truncate text-xs text-muted">
                        {n.error ??
                          t("fleet.openFindings")
                            .replace("{c}", String(n.findings?.critical ?? 0))
                            .replace("{w}", String(n.findings?.warning ?? 0))}
                      </span>
                    </span>
                    <StatusPill status={n.status ?? "pending"} label={t(`fleet.status.${n.status ?? "pending"}`)} size="sm" />
                    <ChevronRight size={16} aria-hidden="true" className="shrink-0 text-muted transition-colors group-hover:text-text rtl:rotate-180" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </aside>
        </div>
      </div>

      {onlySql && kinds && (
        <section className="rounded-2xl border border-dashed border-accent/40 bg-accent/5 p-6" aria-labelledby="first-title">
          <h2 id="first-title" className="text-base font-semibold text-text">
            {t("fleet.emptyTitle")}
          </h2>
          <p className="mt-1 max-w-2xl text-sm text-muted">{t("fleet.emptyBody")}</p>
          <div className="mt-4 flex flex-wrap gap-2">
            {isAdmin && kinds.kinds
              .filter((k) => !k.deep)
              .map((k) => (
                <button
                  key={k.kind}
                  type="button"
                  onClick={() => setDrawer({ kind: k.kind })}
                  className="inline-flex items-center gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text hover:border-accent/60"
                >
                  <FamilyGlyph family={k.family} kind={k.kind} size={24} />
                  {k.label}
                </button>
              ))}
          </div>
        </section>
      )}

      <section aria-labelledby="nodes-title" className="space-y-4">
        <h2 id="nodes-title" className="sr-only">
          {t("fleet.nodes")}
        </h2>
        <div className="flex flex-wrap items-center gap-3">
          <div role="tablist" aria-label={t("fleet.filterStatus")} className="flex flex-wrap gap-1 rounded-lg border border-border bg-surface p-1">
            {statusTabs.map(({ key, n }) => (
              <button
                key={key}
                role="tab"
                type="button"
                aria-selected={statusFilter === key}
                onClick={() => setStatusFilter(key)}
                className={`inline-flex min-h-[32px] items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors ${
                  statusFilter === key ? "bg-surface2 text-text" : "text-muted hover:text-text"
                }`}
              >
                {key !== "all" && (
                  <svg width="12" height="12" viewBox="-6 -6 12 12" aria-hidden="true">
                    <StarShape status={key} r={3.5} />
                  </svg>
                )}
                {key === "all" ? t("fleet.all") : t(`fleet.status.${key}`)}
                <span className="tabular-nums text-muted">{n}</span>
              </button>
            ))}
          </div>
          <select
            aria-label={t("fleet.filterFamily")}
            value={family}
            onChange={(e) => setFamily(e.target.value as Family | "all")}
            className="min-h-[40px] rounded-lg border border-border bg-surface px-3 text-sm text-text"
          >
            <option value="all">{t("fleet.allTypes")}</option>
            {families.map((f) => (
              <option key={f} value={f}>
                {kinds?.families[f][lang] ?? f}
              </option>
            ))}
          </select>
          <label className="relative ms-auto w-full sm:w-64">
            <span className="sr-only">{t("fleet.search")}</span>
            <Search size={15} className="pointer-events-none absolute inset-y-0 start-3 my-auto text-muted" aria-hidden="true" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("fleet.search")}
              className="min-h-[40px] w-full rounded-lg border border-border bg-surface ps-9 pe-3 text-sm text-text placeholder:text-muted/70"
            />
          </label>
        </div>

        {visible.length === 0 ? (
          <p className="rounded-xl border border-border bg-surface p-6 text-center text-sm text-muted">{t("fleet.noMatch")}</p>
        ) : (
          // Type groups flow in two columns on wide screens, so a type with one database
          // does not take a whole row.
          <div className="gap-6 xl:columns-2">
          {FAMILY_ORDER.filter((f) => visible.some((n) => n.family === f)).map((f) => {
            const members: FleetNode[] = visible.filter((n) => n.family === f);
            return (
              <div key={f} className="mb-6 break-inside-avoid space-y-3">
                <h3 className="flex items-center gap-2 text-sm font-medium text-text">
                  <span className="h-2 w-2 rounded-full" style={{ background: `var(--fam-${f})` }} aria-hidden="true" />
                  {kinds?.families[f][lang] ?? f}
                  <span className="text-xs font-normal text-muted">{members.length}</span>
                </h3>
                <div className="grid gap-3">
                  {members.map((n) => (
                    <NodeCard key={n.name} node={n} spec={specByKind[n.kind]} />
                  ))}
                </div>
              </div>
            );
          })}
          </div>
        )}
      </section>

      {drawer && kinds && isAdmin && (
        <NodeDrawer
          kinds={kinds}
          initialKind={drawer.kind}
          sqlNodeExists={sqlNodeExists}
          onClose={() => setDrawer(null)}
          onSaved={() => {
            setDrawer(null);
            load();
          }}
        />
      )}
    </div>
  );
}
