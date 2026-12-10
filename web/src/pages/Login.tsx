import { useState } from "react";
import { AlertCircle, Moon, Sun } from "lucide-react";

import { api } from "../api/client";
import { LOGO_URL, brand, lockupUrl, logoUrl } from "../brand";
import { useI18n } from "../i18n/I18nContext";
import { useTheme } from "../theme/ThemeContext";

// Same proportions as the other in-house consoles: the brand board takes the room, the sign-in
// column keeps a reading width (380-500 px). The grid mirrors in Arabic; under 900 px only the form shows.
export function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const { t, lang, setLang } = useI18n();
  const { theme, setTheme } = useTheme();
  const b = brand();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [reveal, setReveal] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.login(username, password);
      onSignedIn();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "";
      setError(/sign-in failed|401/i.test(msg) ? t("login.failed") : t("login.unreachable"));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  const pill = "inline-flex rounded-full border border-border bg-surface p-[3px]";
  const pillBtn = (on: boolean) =>
    `inline-flex min-h-[32px] items-center gap-1.5 rounded-full px-3 text-[13px] font-semibold transition-colors ${
      on ? "bg-accent text-onAccent" : "text-muted hover:text-text"
    }`;
  const field =
    "h-[46px] w-full rounded-[10px] border border-border bg-bg px-3.5 text-text transition-colors hover:border-accent focus-visible:border-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent";

  return (
    <div className="grid min-h-dvh bg-bg text-text min-[900px]:grid-cols-[minmax(0,1fr)_minmax(380px,500px)]">
      <section
        aria-label={b.name}
        className="relative hidden flex-col items-center justify-center overflow-hidden p-12 text-center text-white min-[900px]:flex"
        style={{
          background:
            "radial-gradient(640px 420px at 50% 28%, color-mix(in srgb, var(--accent) 28%, transparent), transparent 70%)," +
            "radial-gradient(620px 380px at 50% 112%, color-mix(in srgb, var(--accent) 18%, transparent), transparent 70%)," +
            "linear-gradient(180deg, var(--board-from) 0%, var(--board-to) 100%)",
        }}
      >
        {/* The board is a night field in both themes, so it always uses the dark lockup. */}
        {lockupUrl("dark") ? (
          <img
            src={lockupUrl("dark")!}
            alt={`${b.name} ${b.name_ar}`}
            className="w-full max-w-[440px] object-contain"
            style={{ filter: "drop-shadow(0 12px 36px color-mix(in srgb, var(--board-accent) 25%, transparent))" }}
          />
        ) : (
          <>
            <img src={LOGO_URL} alt="" width={132} height={132} className="h-[132px] w-[132px] object-contain"
              style={{ filter: "drop-shadow(0 10px 32px color-mix(in srgb, var(--accent) 45%, transparent))" }} />
            {b.name_ar && b.name_ar !== b.name && (
              <p lang="ar" dir="rtl" className="mt-6 max-w-[16ch] text-balance text-[clamp(36px,4.2vw,64px)] font-bold leading-[1.2]" style={{ color: "var(--board-accent)" }}>
                {b.name_ar}
              </p>
            )}
            <p className="mt-1 text-[clamp(24px,2.4vw,34px)] font-extrabold tracking-[0.06em]">{b.name}</p>
          </>
        )}
        {/* Both taglines, like the sister products: English, then its own Arabic line. */}
        {b.tagline && (
          <p className="mt-6 max-w-[40ch] text-[17px] font-medium tracking-wide" style={{ color: "var(--board-accent)" }}>{b.tagline}</p>
        )}
        {b.tagline_ar && (
          <p lang="ar" dir="rtl" className="mt-1.5 max-w-[40ch] text-[16px]" style={{ color: "var(--board-muted)" }}>{b.tagline_ar}</p>
        )}
      </section>

      <main className="relative grid place-items-center px-4 pb-10 pt-[76px] sm:px-7">
        <div className="absolute inset-x-4 top-[18px] flex items-center justify-between gap-3 sm:inset-x-5">
          <div role="group" aria-label={t("theme.label")} className={pill}>
            <button type="button" aria-pressed={theme === "light"} onClick={() => setTheme("light")} className={pillBtn(theme === "light")}>
              <Sun size={15} aria-hidden="true" />
              {t("theme.light")}
            </button>
            <button type="button" aria-pressed={theme === "dark"} onClick={() => setTheme("dark")} className={pillBtn(theme === "dark")}>
              <Moon size={15} aria-hidden="true" />
              {t("theme.dark")}
            </button>
          </div>
          <div role="group" aria-label={t("lang.label")} className={pill}>
            <button type="button" lang="en" aria-pressed={lang === "en"} onClick={() => setLang("en")} className={pillBtn(lang === "en")}>
              English
            </button>
            <button type="button" lang="ar" aria-pressed={lang === "ar"} onClick={() => setLang("ar")} className={pillBtn(lang === "ar")}>
              العربية
            </button>
          </div>
        </div>

        <form
          onSubmit={submit}
          className="w-full max-w-[400px] rounded-[18px] border border-border bg-surface px-7 pb-6 pt-[30px]"
          style={{ boxShadow: "var(--shadow)" }}
        >
          <div className="mb-[22px] flex flex-col items-center text-center">
            <img src={logoUrl(theme)} alt="" width={64} height={64} className="mb-2.5 h-16 w-16 object-contain" />
            <h1 className="text-2xl font-bold leading-tight">{t("login.title")}</h1>
            <p className="mt-1.5 text-[15px] text-muted">{t("login.subtitle")}</p>
          </div>

          {error && (
            <p
              role="alert"
              className="mb-[18px] flex items-start gap-2.5 rounded-[10px] border px-3.5 py-3 text-sm text-critical"
              style={{ borderColor: "color-mix(in srgb, var(--critical) 45%, transparent)", background: "color-mix(in srgb, var(--critical) 9%, transparent)" }}
            >
              <AlertCircle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
              {error}
            </p>
          )}

          <label className="mb-[18px] block">
            <span className="mb-[7px] block text-sm font-semibold">{t("login.username")}</span>
            <input
              dir="ltr"
              className={`${field} ${lang === "ar" ? "text-right" : ""}`}
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              aria-invalid={!!error}
              required
              autoFocus
            />
          </label>
          <label className="mb-[18px] block">
            <span className="mb-[7px] block text-sm font-semibold">{t("login.password")}</span>
            <span className="relative block">
              <input
                dir="ltr"
                type={reveal ? "text" : "password"}
                className={`${field} pe-[76px] ${lang === "ar" ? "text-right" : ""}`}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-invalid={!!error}
                required
              />
              <button
                type="button"
                onClick={() => setReveal((r) => !r)}
                aria-pressed={reveal}
                className="absolute end-1.5 top-[5px] h-9 min-w-16 rounded-lg px-2.5 text-sm font-semibold text-accent hover:bg-accentDim"
              >
                {reveal ? t("login.hide") : t("login.show")}
              </button>
            </span>
          </label>

          <button
            type="submit"
            disabled={busy}
            className="h-12 w-full rounded-[10px] bg-accent font-bold text-onAccent transition-[filter] hover:brightness-95 disabled:cursor-progress disabled:opacity-55"
          >
            {busy ? t("login.signingIn") : t("login.submit")}
          </button>
          <p className="mt-5 text-center text-sm text-muted">{t("login.foot")}</p>
        </form>
      </main>
    </div>
  );
}
