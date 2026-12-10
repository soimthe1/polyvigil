import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, Eye, EyeOff, LoaderCircle, Plug, X } from "lucide-react";

import { api } from "../../api/client";
import type { Family, FleetNode, KindSpec, KindsResponse, NodeInput, NodeTestResult } from "../../api/types";
import { useI18n } from "../../i18n/I18nContext";
import { formatMetric } from "./format";
import { FAMILY_ORDER, FamilyGlyph, StatusPill } from "./visuals";

const input =
  "w-full rounded-lg border border-border bg-bg px-3 py-2 text-sm text-text placeholder:text-muted/60 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/30";
const label = "mb-1.5 block text-xs font-medium text-muted";

function defaults(spec: KindSpec, node?: FleetNode | null) {
  const options: Record<string, unknown> = {};
  for (const f of spec.fields) options[f.key] = node?.options?.[f.key] ?? f.default;
  return {
    name: node?.name ?? "",
    host: node?.host ?? "",
    port: String(node?.port ?? spec.default_port),
    username: node?.username ?? "",
    password: "",
    options,
    interval: node?.interval_seconds ?? 60,
    enabled: node?.enabled ?? true,
    tags: (node?.tags ?? []).join(", "),
  };
}

export function NodeDrawer({
  kinds,
  editing,
  initialKind,
  sqlNodeExists = false,
  onClose,
  onSaved,
}: {
  kinds: KindsResponse;
  editing?: FleetNode | null;
  initialKind?: string;
  sqlNodeExists?: boolean;
  onClose: () => void;
  onSaved: (n: FleetNode) => void;
}) {
  const { t, lang } = useI18n();
  const [kind, setKind] = useState<string | null>(editing?.kind ?? initialKind ?? null);
  const spec = useMemo(() => kinds.kinds.find((k) => k.kind === kind) ?? null, [kinds, kind]);
  const [form, setForm] = useState(() => (spec ? defaults(spec, editing) : null));
  const [showSecret, setShowSecret] = useState(false);
  const [test, setTest] = useState<NodeTestResult | null>(null);
  const [busy, setBusy] = useState<"" | "test" | "save">("");
  const [error, setError] = useState<string | null>(null);
  const firstField = useRef<HTMLInputElement>(null);
  const isEdit = Boolean(editing && (editing.id !== null || editing.deep));
  const existingId = editing?.id ?? null;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    if (spec) firstField.current?.focus();
  }, [spec]);

  function pick(k: KindSpec) {
    setKind(k.kind);
    setForm(defaults(k, null));
    setTest(null);
    setError(null);
  }

  const body = (): NodeInput | null => {
    if (!spec || !form) return null;
    return {
      name: form.name.trim(),
      kind: spec.kind,
      host: form.host.trim(),
      port: form.port ? Number(form.port) : null,
      username: form.username.trim() || null,
      // Editing: empty means "keep the saved one".
      password: form.password ? form.password : isEdit ? null : "",
      options: form.options,
      enabled: form.enabled,
      interval_seconds: Number(form.interval) || 60,
      tags: form.tags.split(",").map((s) => s.trim()).filter(Boolean),
    };
  };

  async function run(kindOfRun: "test" | "save") {
    const b = body();
    if (!b) return;
    if (!b.name || !b.host) {
      setError(t("fleet.form.required"));
      return;
    }
    setBusy(kindOfRun);
    setError(null);
    try {
      if (kindOfRun === "test") {
        setTest(await api.testNode({ ...b, node_id: existingId }));
      } else {
        const saved = existingId ? await api.updateNode(existingId, b) : await api.createNode(b);
        onSaved(saved);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }

  const grouped = FAMILY_ORDER.map((fam) => ({
    fam,
    // One SQL Server node per deployment: once it exists it is edited from its card, not added again.
    items: kinds.kinds.filter((k) => k.family === fam && (!k.deep || !sqlNodeExists)),
  })).filter((g) => g.items.length);

  const title = !spec
    ? t("fleet.form.chooseType")
    : isEdit
      ? t("fleet.form.editTitle").replace("{name}", editing?.name ?? "")
      : t("fleet.form.addTitle").replace("{type}", spec.label);

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="presentation">
      <div className="absolute inset-0 bg-black/55 backdrop-blur-[2px]" onClick={onClose} aria-hidden="true" />
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="node-drawer-title"
        className="drawer-in relative flex h-full w-full max-w-[560px] flex-col border-s border-border bg-surface shadow-elevated"
      >
        <header className="flex items-center gap-3 border-b border-border px-5 py-4">
          {spec && !isEdit && (
            <button
              type="button"
              onClick={() => {
                setKind(null);
                setForm(null);
              }}
              aria-label={t("fleet.form.back")}
              className="flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface2 hover:text-text"
            >
              <ChevronLeft size={18} className="rtl:rotate-180" />
            </button>
          )}
          {spec && <FamilyGlyph family={spec.family as Family} kind={spec.kind} size={36} />}
          <div className="min-w-0 flex-1">
            <h2 id="node-drawer-title" className="truncate text-base font-semibold text-text">
              {title}
            </h2>
            <p className="truncate text-xs text-muted">{spec ? spec.blurb[lang] : t("fleet.form.chooseTypeHint")}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={t("fleet.form.close")}
            className="flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface2 hover:text-text"
          >
            <X size={18} />
          </button>
        </header>

        <div className="scroll-thin flex-1 overflow-y-auto px-5 py-5">
          {!spec ? (
            <div className="space-y-6">
              {grouped.map(({ fam, items }) => (
                <div key={fam}>
                  <h3 className="mb-2 text-xs font-medium text-muted">{kinds.families[fam][lang]}</h3>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {items.map((k) => (
                      <button
                        key={k.kind}
                        type="button"
                        onClick={() => pick(k)}
                        className="flex items-start gap-3 rounded-xl border border-border bg-bg/40 p-3 text-start transition-colors hover:border-accent/60 hover:bg-surface2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
                      >
                        <FamilyGlyph family={k.family} kind={k.kind} size={34} />
                        <span className="min-w-0">
                          <span className="block text-sm font-semibold text-text">{k.label}</span>
                          <span className="mt-0.5 block text-xs leading-snug text-muted">{k.blurb[lang]}</span>
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          ) : form ? (
            <form
              className="space-y-5"
              onSubmit={(e) => {
                e.preventDefault();
                run("save");
              }}
            >
              <div>
                <label className={label} htmlFor="nd-name">
                  {t("fleet.form.name")} <span className="text-critical">*</span>
                </label>
                <input
                  ref={firstField}
                  id="nd-name"
                  className={input}
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder={spec.deep ? "sql-listener-01" : `${spec.kind}-prod-01`}
                  required
                />
                <p className="mt-1 text-[12px] text-muted">{t("fleet.form.nameHelp")}</p>
              </div>

              <div className="grid grid-cols-[1fr_7.5rem] gap-3">
                <div>
                  <label className={label} htmlFor="nd-host">
                    {spec.deep ? t("fleet.form.hostSql") : t("fleet.form.host")} <span className="text-critical">*</span>
                  </label>
                  <input
                    id="nd-host"
                    dir="ltr"
                    className={`${input} font-data`}
                    value={form.host}
                    onChange={(e) => setForm({ ...form, host: e.target.value })}
                    placeholder="192.0.2.10"
                    required
                  />
                </div>
                <div>
                  <label className={label} htmlFor="nd-port">
                    {t("fleet.form.port")}
                  </label>
                  <input
                    id="nd-port"
                    dir="ltr"
                    inputMode="numeric"
                    className={`${input} font-data`}
                    value={form.port}
                    onChange={(e) => setForm({ ...form, port: e.target.value.replace(/\D/g, "") })}
                  />
                </div>
              </div>

              {(spec.user_label || spec.secret_label) && (
                <fieldset className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <legend className="sr-only">{t("fleet.form.credentials")}</legend>
                  {spec.user_label && (
                    <div>
                      <label className={label} htmlFor="nd-user">
                        {spec.user_label[lang]}
                      </label>
                      <input
                        id="nd-user"
                        dir="ltr"
                        autoComplete="off"
                        className={input}
                        value={form.username}
                        onChange={(e) => setForm({ ...form, username: e.target.value })}
                      />
                    </div>
                  )}
                  {spec.secret_label && (
                    <div className={spec.user_label ? "" : "sm:col-span-2"}>
                      <label className={label} htmlFor="nd-secret">
                        {spec.secret_label[lang]}
                      </label>
                      <div className="relative">
                        <input
                          id="nd-secret"
                          dir="ltr"
                          type={showSecret ? "text" : "password"}
                          autoComplete="new-password"
                          className={`${input} pe-10`}
                          value={form.password}
                          onChange={(e) => setForm({ ...form, password: e.target.value })}
                          placeholder={
                            editing?.has_password
                              ? t("fleet.form.secretKept")
                              : spec.deep && editing?.source === "config"
                                ? t("fleet.form.secretFromEnv")
                                : ""
                          }
                        />
                        <button
                          type="button"
                          onClick={() => setShowSecret((v) => !v)}
                          aria-label={showSecret ? t("fleet.form.hideSecret") : t("fleet.form.showSecret")}
                          aria-pressed={showSecret}
                          className="absolute inset-y-0 end-0 flex w-10 items-center justify-center text-muted hover:text-text"
                        >
                          {showSecret ? <EyeOff size={16} /> : <Eye size={16} />}
                        </button>
                      </div>
                    </div>
                  )}
                  {!kinds.secrets_available && (
                    <p className="text-xs text-warning sm:col-span-2">{t("fleet.form.noSecretKey")}</p>
                  )}
                </fieldset>
              )}

              {spec.fields.length > 0 && (
                <fieldset className="space-y-3 rounded-xl border border-border p-4">
                  <legend className="px-1 text-xs font-medium text-muted">{t("fleet.form.options")}</legend>
                  {spec.fields.map((f) =>
                    f.type === "bool" ? (
                      <label key={f.key} className="flex items-start gap-2.5 text-sm text-text">
                        <input
                          type="checkbox"
                          className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
                          checked={Boolean(form.options[f.key])}
                          onChange={(e) => setForm({ ...form, options: { ...form.options, [f.key]: e.target.checked } })}
                        />
                        <span>
                          {f.label[lang]}
                          {f.help[lang] && <span className="block text-[12px] text-muted">{f.help[lang]}</span>}
                        </span>
                      </label>
                    ) : (
                      <div key={f.key}>
                        <label className={label} htmlFor={`nd-${f.key}`}>
                          {f.label[lang]}
                        </label>
                        {f.type === "select" ? (
                          <select
                            id={`nd-${f.key}`}
                            className={input}
                            value={String(form.options[f.key] ?? "")}
                            onChange={(e) => setForm({ ...form, options: { ...form.options, [f.key]: e.target.value } })}
                          >
                            {(f.choices ?? []).map((c) => (
                              <option key={c.value} value={c.value}>
                                {c[lang]}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            id={`nd-${f.key}`}
                            dir="ltr"
                            className={input}
                            inputMode={f.type === "number" ? "numeric" : undefined}
                            value={String(form.options[f.key] ?? "")}
                            onChange={(e) =>
                              setForm({
                                ...form,
                                options: { ...form.options, [f.key]: f.type === "number" ? Number(e.target.value) || 0 : e.target.value },
                              })
                            }
                          />
                        )}
                      </div>
                    ),
                  )}
                </fieldset>
              )}

              {!spec.deep && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label className={label} htmlFor="nd-interval">
                      {t("fleet.form.interval")}
                    </label>
                    <select
                      id="nd-interval"
                      className={input}
                      value={form.interval}
                      onChange={(e) => setForm({ ...form, interval: Number(e.target.value) })}
                    >
                      {[15, 30, 60, 120, 300, 600].map((s) => (
                        <option key={s} value={s}>
                          {t("fleet.form.every").replace("{n}", s < 60 ? `${s} s` : `${s / 60} min`)}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className={label} htmlFor="nd-tags">
                      {t("fleet.form.tags")}
                    </label>
                    <input
                      id="nd-tags"
                      className={input}
                      value={form.tags}
                      onChange={(e) => setForm({ ...form, tags: e.target.value })}
                      placeholder={t("fleet.form.tagsPlaceholder")}
                    />
                  </div>
                  <label className="flex items-center gap-2.5 text-sm text-text sm:col-span-2">
                    <input
                      type="checkbox"
                      className="h-4 w-4 accent-[var(--accent)]"
                      checked={form.enabled}
                      onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
                    />
                    {t("fleet.form.enabled")}
                  </label>
                </div>
              )}

              {test && <TestResult result={test} spec={spec} />}
              {error && (
                <p role="alert" className="rounded-lg bg-critical/10 px-3 py-2 text-sm text-critical">
                  {error}
                </p>
              )}
              <button type="submit" className="hidden" aria-hidden="true" tabIndex={-1} />
            </form>
          ) : null}
        </div>

        {spec && form && (
          <footer className="flex items-center justify-end gap-2 border-t border-border px-5 py-4">
            <button
              type="button"
              disabled={!!busy}
              onClick={() => run("test")}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-lg border border-border px-4 text-sm font-medium text-text hover:bg-surface2 disabled:opacity-50"
            >
              {busy === "test" ? <LoaderCircle size={16} className="animate-spin" /> : <Plug size={16} />}
              {t("fleet.form.test")}
            </button>
            <button
              type="button"
              disabled={!!busy}
              onClick={() => run("save")}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-lg bg-accent px-4 text-sm font-semibold text-onAccent hover:brightness-110 disabled:opacity-50"
            >
              {busy === "save" && <LoaderCircle size={16} className="animate-spin" />}
              {isEdit ? t("fleet.form.saveChanges") : t("fleet.form.saveStart")}
            </button>
          </footer>
        )}
      </section>
    </div>
  );
}

function TestResult({ result, spec }: { result: NodeTestResult; spec: KindSpec }) {
  const { t, lang } = useI18n();
  const primary = spec.metrics.filter((m) => m.primary || m.key === "latency_ms").slice(0, 4);
  return (
    <div role="status" className="rounded-xl border border-border bg-bg/50 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <StatusPill status={result.status} label={t(`fleet.status.${result.status}`)} />
        {result.version && (
          <span className="text-xs text-muted">
            {spec.label} {result.version}
          </span>
        )}
      </div>
      {result.error ? (
        <p className="mt-3 text-sm text-critical">{result.error}</p>
      ) : (
        <>
          <dl className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {primary.map((m) => {
              const v = formatMetric(result.metrics[m.key], m.unit, lang);
              return (
                <div key={m.key}>
                  <dt className="truncate text-[12px] text-muted">{m.label[lang]}</dt>
                  <dd className="font-data text-base tabular-nums text-text">
                    <span dir="ltr" className="inline-block">
                    {v.value}
                    <span className="ms-0.5 text-[12px] text-muted">{v.unit}</span>
                    </span>
                  </dd>
                </div>
              );
            })}
          </dl>
          {result.issues.length > 0 && (
            <ul className="mt-3 space-y-1 text-xs">
              {result.issues.map((i) => (
                <li key={i.key} className={i.severity === "critical" ? "text-critical" : "text-warning"}>
                  {lang === "ar" ? i.title_ar : i.title_en}
                </li>
              ))}
            </ul>
          )}
          <p className="mt-3 text-xs text-ok">{t("fleet.form.testOk")}</p>
        </>
      )}
    </div>
  );
}
