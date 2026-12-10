import type { ReactNode } from "react";
import { useEffect, useState } from "react";
import { Bell, Server, Sparkles } from "lucide-react";

import { api } from "../api/client";
import { AiSettingsCard } from "../components/AiSettingsCard";
import { NodeDrawer } from "../components/fleet/NodeDrawer";
import type { FleetNode, KindsResponse, Meta } from "../api/types";
import { useI18n } from "../i18n/I18nContext";
import { Loading } from "../components/Loading";

function StatusDot({ ok }: { ok: boolean }) {
  return <span className={`inline-block h-1.5 w-1.5 rounded-full ${ok ? "bg-ok" : "bg-critical"}`} />;
}

function llmStatusLabel(meta: Meta, t: (k: string) => string): string {
  if (!meta.llm_enabled) return "—";
  if (meta.llm_status === "ok" || meta.llm_status === "assumed_ok") return t("settings.reachable");
  if (meta.llm_status === "model_missing") return t("settings.modelMissing");
  return t("settings.unreachable");
}

function alertChannelsLabel(meta: Meta, t: (k: string) => string): string {
  const parts: string[] = [];
  if (meta.alerts_email_channel) parts.push(t("settings.channelEmail"));
  if (meta.alerts_in_app_channel) parts.push(t("settings.channelInApp"));
  return parts.length ? parts.join(" + ") : t("settings.channelNone");
}

function Field({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <div className="text-[12px] uppercase tracking-wider text-muted mb-1">{label}</div>
      <div className="font-data text-sm text-text">{value}</div>
    </div>
  );
}

function SettingsCard({
  icon: Icon,
  title,
  subtitle,
  children,
}: {
  icon: typeof Server;
  title: string;
  subtitle: string;
  children: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <div className="mb-4 flex items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent/10 text-accent">
            <Icon size={17} strokeWidth={2} />
          </span>
          <div>
            <h3 className="text-[15px] font-semibold text-text">{title}</h3>
            <p className="text-xs text-muted mt-0.5">{subtitle}</p>
          </div>
        </div>
        <span className="shrink-0 rounded border border-border px-2 py-0.5 text-[11px] font-medium text-muted">
          {t("settings.readOnly")}
        </span>
      </div>
      <div className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3">{children}</div>
    </div>
  );
}

export function Settings() {
  const { t } = useI18n();
  const [meta, setMeta] = useState<Meta | null>(null);
  // The SQL Server target is a node like any other: edit its connection here or on the Fleet page.
  const [sqlEdit, setSqlEdit] = useState<{ node: FleetNode; kinds: KindsResponse } | null>(null);
  async function openSqlEdit() {
    const [fleet, kinds] = await Promise.all([api.getFleet(), api.getKinds()]);
    const node = fleet.nodes.find((n) => n.deep);
    if (node) setSqlEdit({ node, kinds });
  }

  useEffect(() => {
    api.getMeta().then(setMeta).catch(() => {});
  }, []);

  if (!meta) return <Loading />;

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold text-text">{t("nav.settings")}</h1>
        <p className="mt-0.5 text-sm text-muted">{t("settings.pageSubtitle")}</p>
      </div>

      <SettingsCard icon={Server} title={t("settings.serverCardTitle")} subtitle={t("settings.serverCardSubtitle")}>
        <Field label={t("settings.serverName")} value={meta.server_name} />
        <Field label={t("settings.serverType")} value={meta.server_type} />
        <Field
          label={t("settings.qdrantReachable")}
          value={
            meta.qdrant_enabled ? (
              <span className="flex items-center gap-2">
                <StatusDot ok={meta.qdrant_reachable} />
                {meta.qdrant_reachable ? t("settings.reachable") : t("settings.unreachable")}
              </span>
            ) : (
              "—"
            )
          }
        />
        <div className="col-span-full">
          <button
            type="button"
            onClick={() => openSqlEdit().catch(() => {})}
            className="rounded-md border border-border px-3 py-1.5 text-sm text-text hover:bg-surface2"
          >
            {t("settings.editConnection")}
          </button>
        </div>
      </SettingsCard>
      {sqlEdit && (
        <NodeDrawer
          kinds={sqlEdit.kinds}
          editing={sqlEdit.node}
          onClose={() => setSqlEdit(null)}
          onSaved={() => {
            setSqlEdit(null);
            api.getMeta().then(setMeta).catch(() => {});
          }}
        />
      )}

      <AiSettingsCard onChanged={() => api.getMeta().then(setMeta).catch(() => {})} />

      <SettingsCard icon={Sparkles} title={t("settings.aiStatusTitle")} subtitle={t("settings.aiCardSubtitle")}>
        <Field label={t("settings.llmEnabled")} value={meta.llm_enabled ? t("settings.enabled") : t("settings.disabled")} />
        <Field
          label={t("settings.llmReachable")}
          value={
            meta.llm_enabled ? (
              <span className="flex items-center gap-2">
                <StatusDot ok={meta.llm_status === "ok" || meta.llm_status === "assumed_ok"} />
                {llmStatusLabel(meta, t)}
              </span>
            ) : (
              "—"
            )
          }
        />
      </SettingsCard>

      <SettingsCard icon={Bell} title={t("settings.alertsSectionTitle")} subtitle={t("settings.alertsCardSubtitle")}>
        <Field label={t("settings.emailEnabled")} value={meta.email_enabled ? t("settings.enabled") : t("settings.disabled")} />
        <Field
          label={t("settings.emailReachable")}
          value={
            meta.email_enabled ? (
              <span className="flex items-center gap-2">
                <StatusDot ok={meta.email_reachable} />
                {meta.email_reachable ? t("settings.reachable") : t("settings.unreachable")}
              </span>
            ) : (
              "—"
            )
          }
        />
        <Field label={t("settings.alertsEnabled")} value={meta.alerts_enabled ? t("settings.enabled") : t("settings.disabled")} />
        <Field label={t("settings.alertsChannels")} value={meta.alerts_enabled ? alertChannelsLabel(meta, t) : "—"} />
        <Field label={t("settings.alertsMinSeverity")} value={meta.alerts_enabled ? t(`severity.${meta.alerts_min_severity}`) : "—"} />
      </SettingsCard>

      <p className="text-xs leading-relaxed text-muted">{t("settings.configNote")}</p>
    </div>
  );
}
