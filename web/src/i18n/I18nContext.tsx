import React, { createContext, useContext, useEffect, useMemo, useState } from "react";

import ar from "./ar.json";
import en from "./en.json";

type Lang = "en" | "ar";
type Dict = Record<string, string>;

const DICTS: Record<Lang, Dict> = { en, ar };

interface I18nContextValue {
  lang: Lang;
  setLang: (l: Lang) => void;
  t: (key: string) => string;
  dir: "ltr" | "rtl";
}

// The product name comes from the brand folder (GET /api/brand), not from the dictionaries.
export function setBrandNames(en: string, ar: string) {
  DICTS.en["app.title"] = en;
  DICTS.ar["app.title"] = ar || en;
}

const I18nContext = createContext<I18nContextValue | null>(null);

const LANG_KEY = "polyvigil-lang";

function readStoredLang(): Lang | null {
  try {
    const v = localStorage.getItem(LANG_KEY);
    return v === "en" || v === "ar" ? v : null;
  } catch {
    return null;
  }
}

export function I18nProvider({ children, defaultLang = "en" as Lang }: { children: React.ReactNode; defaultLang?: Lang }) {
  // The user's own choice (remembered per browser) wins; otherwise the server default
  // (language.default in config.yaml), which arrives after /api/meta loads.
  const stored = readStoredLang();
  const [lang, setLangState] = useState<Lang>(stored ?? defaultLang);
  useEffect(() => {
    if (!readStoredLang()) setLangState(defaultLang);
  }, [defaultLang]);
  const setLang = (l: Lang) => {
    setLangState(l);
    try {
      localStorage.setItem(LANG_KEY, l);
    } catch {
      // private window: the choice lasts for this tab only
    }
  };
  const dir = lang === "ar" ? "rtl" : "ltr";

  useEffect(() => {
    document.documentElement.setAttribute("lang", lang);
    document.documentElement.setAttribute("dir", dir);
  }, [lang, dir]);

  const t = useMemo(() => {
    return (key: string) => DICTS[lang][key] ?? DICTS.en[key] ?? key;
  }, [lang]);

  return <I18nContext.Provider value={{ lang, setLang, t, dir }}>{children}</I18nContext.Provider>;
}

export function useI18n() {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error("useI18n must be used within I18nProvider");
  return ctx;
}
