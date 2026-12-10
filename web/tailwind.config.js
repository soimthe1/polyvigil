/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "var(--bg)",
        surface: "var(--surface)",
        surface2: "var(--surface-2)",
        border: "var(--border)",
        text: "var(--text)",
        muted: "var(--text-muted)",
        accent: "var(--accent)",
        onAccent: "var(--on-accent)",
        accentDim: "var(--accent-dim)",
        critical: "var(--critical)",
        warning: "var(--warning)",
        ok: "var(--ok)",
        ai: "var(--ai)",
      },
      fontFamily: {
        sans: ["var(--font-sans)"],
        mono: ["IBM Plex Mono", "monospace"],
      },
      boxShadow: {
        // One shared elevation used for cards/panels/dropdowns that should
        // lift off the page - subtle in dark mode, a visible soft shadow in
        // light mode (see --shadow in index.css for the per-theme values).
        elevated: "var(--shadow)",
      },
    },
  },
  plugins: [],
};
