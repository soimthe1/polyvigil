import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Bot, Cpu, Eye, Image, RefreshCw, type LucideIcon } from "lucide-react";

import { api } from "../../api/client";
import type { AiProfileStatus } from "../../api/types";
import { GhostButton, PageHeader, Panel, SysPill, sysColor } from "../../components/system/ui";
import { useI18n } from "../../i18n/I18nContext";
import { Loading } from "../../components/Loading";

// Which AI the application talks to: every configured model profile, checked live, plus the
// local embedding model. Endpoints stay hidden until asked for.
const ICON: Record<string, LucideIcon> = { default: Bot, media: Image, embeddings: Cpu };

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-border/60 py-2 last:border-0">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="min-w-0 text-end text-[13px] text-text">{children}</dd>
    </div>
  );
}

function ProfileCard({ p, onTest, testing }: { p: AiProfileStatus; onTest: () => void; testing: boolean }) {
  const { t } = useI18n();
  const [show, setShow] = useState(false);
  const Icon = ICON[p.name] ?? Bot;
  return (
    <article className="flex flex-col rounded-xl border border-border bg-surface" style={{ borderTop: `3px solid ${sysColor(p.state)}` }}>
      <header className="flex items-start gap-3 p-4 pb-2">
        <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-surface2 text-accent"><Icon size={20} aria-hidden="true" /></span>
        <div className="min-w-0 flex-1">
          <h2 className="text-[15px] font-semibold text-text">{t(`sys.ai.profile.${p.name}`)}</h2>
          <p className="text-xs text-muted">{t(`sys.ai.purpose.${p.name}`)}</p>
        </div>
        <SysPill state={p.state} size="sm" />
      </header>
      <dl className="flex-1 px-4">
        <Row label={t("sys.ai.provider")}>{p.provider}</Row>
        <Row label={t("sys.ai.model")}><span dir="ltr" className="font-data">{p.model ?? "—"}</span></Row>
        {p.model_available !== null && p.provider !== "local" && (
          <Row label={t("sys.ai.loaded")}>{p.model_available ? t("sys.ai.yes") : <span className="text-warning">{t("sys.ai.notLoaded")}</span>}</Row>
        )}
        {p.base_url && (
          <Row label={t("sys.ai.endpoint")}>
            {show ? <span dir="ltr" className="break-all font-data text-xs">{p.base_url}</span> : (
              <button type="button" onClick={() => setShow(true)} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
                <Eye size={12} /> {t("sys.ai.showEndpoint")}
              </button>
            )}
          </Row>
        )}
        {p.ms !== null && p.enabled && <Row label={t("sys.ai.response")}><span dir="ltr" className="font-data">{p.ms} ms</span></Row>}
        {p.timeout_s !== null && <Row label={t("sys.ai.timeout")}><span dir="ltr" className="font-data">{p.timeout_s} s</span></Row>}
        {p.provider !== "local" && p.provider !== "comfyui" && <Row label={t("sys.ai.key")}>{p.key_set ? t("sys.ai.keySet") : t("sys.ai.noKey")}</Row>}
      </dl>
      {p.error && <p className="mx-4 mt-2 rounded-lg px-3 py-2 text-xs text-critical" style={{ background: "color-mix(in srgb, var(--critical) 10%, transparent)" }} dir="auto">{p.error}</p>}
      <footer className="flex items-center justify-between gap-2 p-4 pt-3">
        <span className="text-[12px] text-muted">{p.enabled ? "" : t("sys.ai.offHint")}</span>
        {p.provider !== "local" && (
          <GhostButton onClick={onTest} busy={testing}>
            <RefreshCw size={14} className={testing ? "animate-spin" : ""} /> {t("sys.ai.test")}
          </GhostButton>
        )}
      </footer>
    </article>
  );
}

export function SystemAi() {
  const { t } = useI18n();
  const [data, setData] = useState<{ profiles: AiProfileStatus[]; fallback_to_template: boolean } | null>(null);
  const [testing, setTesting] = useState(false);
  const load = useCallback(() => {
    setTesting(true);
    api.getSystemAi().then(setData, () => {}).finally(() => setTesting(false));
  }, []);
  useEffect(load, [load]);

  if (!data) return <Loading />;
  return (
    <div className="space-y-5">
      <PageHeader title={t("sys.ai.title")} subtitle={t("sys.ai.subtitle")}>
        <Link to="/settings" className="text-sm font-medium text-accent hover:underline">{t("sys.ai.change")}</Link>
      </PageHeader>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {data.profiles.map((p) => <ProfileCard key={p.name} p={p} onTest={load} testing={testing} />)}
      </div>
      <Panel title={t("sys.ai.safetyTitle")}>
        <ul className="space-y-2 text-sm text-muted">
          <li>{data.fallback_to_template ? t("sys.ai.fallbackOn") : t("sys.ai.fallbackOff")}</li>
          <li>{t("sys.ai.offline")}</li>
          <li>{t("sys.ai.counts")}</li>
        </ul>
      </Panel>
    </div>
  );
}
