// The product's name and look come from ONE brand.json (branding/brand.local, else branding/brand.example),
// served by the API - never from code.
import { api } from "./api/client";
import type { Brand } from "./api/types";
import { setBrandNames } from "./i18n/I18nContext";

let current: Brand = {
  name: "PolyVigil", name_ar: "", short_name: "PolyVigil", tagline: "", tagline_ar: "",
  theme_color: "#0a0f1c", title: "PolyVigil", custom_logo: false, theme: false,
};

export const brand = () => current;
export const LOGO_URL = "/api/brand/logo";

/** The logo for the current theme (the API falls back to the dark one when there is no light one). */
export const logoUrl = (theme: string) => (theme === "light" ? "/api/brand/logo_light" : LOGO_URL);

/** The full bilingual lockup, or null when the brand has none (names are then drawn as text). */
export const lockupUrl = (theme: string) =>
  current.lockup ? (theme === "light" ? "/api/brand/lockup_light" : "/api/brand/lockup") : null;

/** The compact horizontal lockup for the sidebar, or null (symbol + names drawn as text). */
export const wordmarkUrl = (theme: string) =>
  current.wordmark ? (theme === "light" ? "/api/brand/wordmark_light" : "/api/brand/wordmark") : null;

/** The brand's animated loader, or null (plain "Loading..." text). */
export const loaderUrl = (theme: string) =>
  current.loader ? (theme === "light" ? "/api/brand/loader_light" : "/api/brand/loader") : null;

/** Load once before the first screen: names, tab title, favicon and the optional theme CSS. */
export async function loadBrand(): Promise<void> {
  try {
    current = await api.getBrand();
  } catch {
    /* built-in name is used */
  }
  setBrandNames(current.name, current.name_ar);
  document.title = current.title;
  const icon =
    document.querySelector<HTMLLinkElement>("link[rel~='icon']") ??
    document.head.appendChild(Object.assign(document.createElement("link"), { rel: "icon" }));
  // Keep the versioned address index.html was built with (it defeats browsers' favicon cache).
  if (!icon.href.includes("/api/brand/favicon")) icon.href = "/api/brand/favicon";
  // Appended after the built-in stylesheet, so its colour variables win.
  if (current.theme) document.head.appendChild(Object.assign(document.createElement("link"), { rel: "stylesheet", href: "/api/brand/theme" }));
}
