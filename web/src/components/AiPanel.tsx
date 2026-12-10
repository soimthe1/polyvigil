import { useEffect, useRef, useState } from "react";
import { PanelRightOpen, Send, Sparkles, X } from "lucide-react";

import { useAskAi } from "../hooks/useAskAi";
import { useI18n } from "../i18n/I18nContext";

const EXAMPLE_KEYS = ["ask.example1", "ask.example2", "ask.example3", "ask.example4"];
const OPEN_KEY = "polyvigil-ai-panel-open";

// Persistent right-side AI Assistant panel - mounted once in App.tsx
// alongside every page (replaces the old floating chat bubble + separate
// /ask page). Matches the wireframe package's explicit direction: "Keep AI
// Assistant as a consistent right-side panel across pages." Same backend
// contract as before (useAskAi -> POST /api/ask, same grounded-in-live-data
// answers, same honest "unavailable" message if the LLM is unreachable) -
// this is a relocation of the UI, not a change to what it does.
export function AiPanel() {
  const { t } = useI18n();
  const { input, setInput, entries, submit } = useAskAi();
  const [open, setOpen] = useState(() => {
    try {
      return localStorage.getItem(OPEN_KEY) !== "0";
    } catch {
      return true;
    }
  });
  const bodyRef = useRef<HTMLDivElement>(null);

  const chronological = [...entries].reverse();

  useEffect(() => {
    const el = bodyRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [chronological.length, chronological[chronological.length - 1]?.loading]);

  function setOpenPersisted(next: boolean) {
    setOpen(next);
    try {
      localStorage.setItem(OPEN_KEY, next ? "1" : "0");
    } catch {
      // best-effort persistence only
    }
  }

  if (!open) {
    return (
      <div className="flex w-12 shrink-0 flex-col items-center border-s border-border bg-surface py-4">
        <button
          onClick={() => setOpenPersisted(true)}
          aria-label={t("chat.openAria")}
          title={t("chat.openAria")}
          className="flex h-9 w-9 items-center justify-center rounded-lg text-accent transition-colors hover:bg-accent/10"
        >
          <PanelRightOpen size={18} strokeWidth={2} />
        </button>
      </div>
    );
  }

  return (
    <aside className="ai-surface flex w-[360px] shrink-0 flex-col border-s border-border bg-surface xl:w-[400px] max-md:fixed max-md:inset-0 max-md:z-40 max-md:w-full max-md:border-s-0">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3.5">
        <div className="flex items-center gap-2">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-accent/12 text-accent">
            <Sparkles size={15} strokeWidth={2.25} />
          </span>
          <h2 className="text-sm font-semibold text-text">{t("ask.title")}</h2>
          <span className="rounded border border-border px-1.5 py-0.5 text-[11px] font-medium tracking-wide text-muted">
            {t("ask.beta")}
          </span>
        </div>
        <button
          onClick={() => setOpenPersisted(false)}
          aria-label={t("chat.closeAria")}
          title={t("chat.closeAria")}
          className="flex h-7 w-7 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface2 hover:text-text"
        >
          <X size={16} strokeWidth={2} />
        </button>
      </div>

      <div ref={bodyRef} className="scroll-thin flex-1 overflow-y-auto px-4 py-4">
        {chronological.length === 0 ? (
          <div className="flex flex-col items-center pt-4 text-center">
            <span className="mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-accent/10 text-accent">
              <Sparkles size={22} strokeWidth={2} />
            </span>
            <h3 className="text-[15px] font-semibold text-text">{t("ask.welcomeTitle")}</h3>
            <p className="mt-1 text-xs leading-relaxed text-muted">{t("ask.subtitle")}</p>

            <div className="mt-5 w-full space-y-1.5 text-start">
              <p className="mb-1.5 text-[12px] font-medium uppercase tracking-wider text-muted">{t("ask.tryAsking")}</p>
              {EXAMPLE_KEYS.map((key) => (
                <button
                  key={key}
                  onClick={() => submit(t(key))}
                  className="flex w-full items-center gap-2 rounded-lg border border-border bg-bg/40 px-3 py-2.5 text-start text-xs text-text/90 transition-colors hover:border-accent/50 hover:bg-accent/5"
                >
                  <Sparkles size={12} strokeWidth={2} className="shrink-0 text-accent" />
                  <span className="min-w-0 truncate">{t(key)}</span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            {chronological.map((entry) => (
              <div key={entry.id} className="space-y-1.5">
                <div className="flex justify-end">
                  <p className="max-w-[88%] rounded-xl rounded-ee-sm bg-accent/12 px-3 py-2 text-xs leading-relaxed text-text">
                    {entry.question}
                  </p>
                </div>
                <div className="flex justify-start">
                  {entry.loading ? (
                    <p className="flex items-center gap-1.5 rounded-xl rounded-ss-sm bg-surface2 px-3 py-2 text-xs italic text-muted">
                      <span className="flex gap-0.5">
                        <span className="h-1 w-1 animate-bounce rounded-full bg-muted [animation-delay:-0.2s]" />
                        <span className="h-1 w-1 animate-bounce rounded-full bg-muted [animation-delay:-0.1s]" />
                        <span className="h-1 w-1 animate-bounce rounded-full bg-muted" />
                      </span>
                      {t("ask.thinking")}
                    </p>
                  ) : (
                    <div className="max-w-[88%] space-y-1.5 rounded-xl rounded-ss-sm bg-surface2 px-3 py-2.5">
                      <span
                        className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] font-medium ${
                          entry.source === "llm"
                            ? "border-accent/40 bg-accent/10 text-accent"
                            : "border-border bg-bg text-muted"
                        }`}
                      >
                        {entry.source === "llm" ? t("findings.narrativeLlm") : t("ask.unavailableTag")}
                      </span>
                      <p className="text-xs leading-relaxed text-text/90">{entry.answer}</p>
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="border-t border-border p-3">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit(input);
          }}
          className="flex gap-1.5"
        >
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={t("ask.placeholder")}
            className="flex-1 rounded-lg border border-border bg-bg px-3 py-2.5 text-xs text-text placeholder:text-muted outline-none focus:border-accent"
          />
          <button
            type="submit"
            disabled={!input.trim()}
            aria-label={t("ask.submit")}
            className="flex shrink-0 items-center justify-center rounded-lg bg-accent px-3 py-2.5 text-bg transition-colors hover:bg-accent/90 disabled:opacity-40"
          >
            <Send size={14} strokeWidth={2.25} />
          </button>
        </form>
        <p className="mt-2 text-center text-[11px] leading-snug text-muted">{t("ask.disclaimer")}</p>
      </div>
    </aside>
  );
}
