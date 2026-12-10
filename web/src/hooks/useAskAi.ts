import { useRef, useState } from "react";

import { api } from "../api/client";
import { useI18n } from "../i18n/I18nContext";

export interface QaEntry {
  id: number;
  question: string;
  answer: string;
  source: "llm" | "unavailable";
  loading: boolean;
}

// Shared Ask-AI logic - extracted so the full /ask page and the floating
// chat widget both hit the exact same backend contract (api.ask, same
// grounded-in-live-data answer, same "unavailable" honesty when the LLM is
// unreachable) without maintaining two copies of the submit/entries
// bookkeeping. Each caller gets its OWN independent conversation history -
// deliberately not shared/synced between the widget and the full page,
// since "maximize" is just a navigation to /ask, not a state hand-off
// (matches how the feature was asked for: same functionality, not a
// synced session).
export function useAskAi() {
  const { t, lang } = useI18n();
  const [input, setInput] = useState("");
  const [entries, setEntries] = useState<QaEntry[]>([]);
  const nextId = useRef(0);

  async function submit(question: string) {
    const trimmed = question.trim();
    if (!trimmed) return;
    setInput("");

    const id = nextId.current++;
    setEntries((prev) => [{ id, question: trimmed, answer: "", source: "llm", loading: true }, ...prev]);

    try {
      const result = await api.ask(trimmed, lang);
      setEntries((prev) =>
        prev.map((e) => (e.id === id ? { ...e, answer: result.answer, source: result.source, loading: false } : e))
      );
    } catch {
      setEntries((prev) =>
        prev.map((e) => (e.id === id ? { ...e, answer: t("ask.error"), source: "unavailable", loading: false } : e))
      );
    }
  }

  return { input, setInput, entries, submit };
}
