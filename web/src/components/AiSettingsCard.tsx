import { useEffect, useState } from "react";
import { Sparkles } from "lucide-react";

import { api } from "../api/client";
import type { AiSettings, AiSettingsInput, AiTestResult } from "../api/types";
import { useI18n } from "../i18n/I18nContext";

const inputCls = "w-full rounded-md border border-border bg-bg px-3 py-1.5 text-sm text-text font-data";
const labelCls = "mb-1 block text-[12px] uppercase tracking-wider text-muted";

// Editable AI profile. Saved values live in the database (app_settings), apply to the API and
// the engine within ~10 seconds without a restart, and survive restarts. "Use config file"
// deletes them so config.yaml's ai.default applies again.
export function AiSettingsCard({ onChanged }: { onChanged?: () => void }) {
  const { t } = useI18n();
  const [saved, setSaved] = useState<AiSettings | null>(null);
  const [form, setForm] = useState<AiSettingsInput | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [test, setTest] = useState<AiTestResult | null>(null);
  const [busy, setBusy] = useState<"" | "test" | "save" | "reset">("");
  const [error, setError] = useState<string | null>(null);

  function load(s: AiSettings) {
    setSaved(s);
    setForm({
      enabled: s.enabled,
      provider: s.provider,
      base_url: s.base_url,
      model: s.model,
      suppress_thinking: s.suppress_thinking,
      timeout_seconds: s.timeout_seconds,
    });
    setApiKey("");
  }

  useEffect(() => {
    api
      .getAiSettings()
      .then(load)
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  if (!form || !saved) return error ? <p className="text-sm text-critical">{error}</p> : null;

  const body = (): AiSettingsInput => ({ ...form, api_key: apiKey ? apiKey : null });
  const set = <K extends keyof AiSettingsInput>(k: K, v: AiSettingsInput[K]) => {
    setForm({ ...form, [k]: v });
    setTest(null);
  };

  async function run(kind: "test" | "save" | "reset") {
    setBusy(kind);
    setError(null);
    try {
      if (kind === "test") setTest(await api.testAiSettings(body()));
      if (kind === "save") load(await api.saveAiSettings(body()));
      if (kind === "reset") load(await api.resetAiSettings());
      if (kind !== "test") onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <div className="mb-4 flex items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent/10 text-accent">
            <Sparkles size={17} strokeWidth={2} />
          </span>
          <div>
            <h3 className="text-[15px] font-semibold text-text">{t("settings.aiCardTitle")}</h3>
            <p className="mt-0.5 text-xs text-muted">{t("settings.aiEditableSubtitle")}</p>
          </div>
        </div>
        <span className="shrink-0 rounded border border-border px-2 py-0.5 text-[11px] font-medium text-muted">
          {saved.source === "console" ? t("settings.sourceConsole") : t("settings.readOnly")}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2">
        <label className="flex items-center gap-2 text-sm text-text sm:col-span-2">
          <input type="checkbox" checked={form.enabled} onChange={(e) => set("enabled", e.target.checked)} />
          {t("settings.llmEnabled")}
        </label>
        <label className="block">
          <span className={labelCls}>{t("settings.llmProvider")}</span>
          <select
            className={inputCls}
            value={form.provider}
            onChange={(e) => set("provider", e.target.value as "ollama" | "openai")}
          >
            <option value="ollama">Ollama</option>
            <option value="openai">{t("settings.providerOpenai")}</option>
          </select>
        </label>
        <label className="block">
          <span className={labelCls}>{t("settings.llmModel")}</span>
          <input className={inputCls} value={form.model} onChange={(e) => set("model", e.target.value)} placeholder="qwen3:8b" />
        </label>
        <label className="block sm:col-span-2">
          <span className={labelCls}>{t("settings.llmEndpoint")}</span>
          <input
            className={inputCls}
            value={form.base_url}
            onChange={(e) => set("base_url", e.target.value)}
            placeholder={form.provider === "ollama" ? "http://localhost:11434" : "https://api.example.com/v1"}
          />
        </label>
        {form.provider === "openai" && (
          <label className="block sm:col-span-2">
            <span className={labelCls}>{t("settings.apiKey")}</span>
            <input
              type="password"
              className={inputCls}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={saved.api_key_set ? t("settings.apiKeyKept") : ""}
              autoComplete="off"
            />
          </label>
        )}
        <label className="block">
          <span className={labelCls}>{t("settings.timeout")}</span>
          <input
            type="number"
            min={5}
            className={inputCls}
            value={form.timeout_seconds}
            onChange={(e) => set("timeout_seconds", Number(e.target.value))}
          />
        </label>
        <label className="flex items-center gap-2 self-end text-sm text-text">
          <input
            type="checkbox"
            checked={form.suppress_thinking}
            onChange={(e) => set("suppress_thinking", e.target.checked)}
          />
          {t("settings.suppressThinking")}
        </label>
      </div>

      {test && (
        <p role="status" className={`mt-4 text-sm ${test.ok ? "text-ok" : "text-critical"}`}>
          {test.ok ? t("settings.testOk") : test.error}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-4 text-sm text-critical">
          {error}
        </p>
      )}

      <div className="mt-5 flex flex-wrap gap-2">
        <button
          type="button"
          disabled={!!busy}
          onClick={() => run("test")}
          className="rounded-md border border-border px-3 py-1.5 text-sm text-text hover:bg-surface2 disabled:opacity-60"
        >
          {busy === "test" ? t("common.loading") : t("settings.test")}
        </button>
        <button
          type="button"
          disabled={!!busy}
          onClick={() => run("save")}
          className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-bg disabled:opacity-60"
        >
          {busy === "save" ? t("common.loading") : t("settings.save")}
        </button>
        {saved.source === "console" && (
          <button
            type="button"
            disabled={!!busy}
            onClick={() => run("reset")}
            className="rounded-md px-3 py-1.5 text-sm text-muted hover:text-text disabled:opacity-60"
          >
            {t("settings.useConfigFile")}
          </button>
        )}
      </div>
    </div>
  );
}
