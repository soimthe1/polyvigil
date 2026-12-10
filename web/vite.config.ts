import fs from "node:fs";
import path from "node:path";

import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

// Build step reads the brand like every other part: branding/brand.local wins over brand.example.
// Tab title is "Name - الاسم" (shared/brand.py title()); BRAND_VER changes the favicon address
// whenever brand.json changes, so browsers drop a cached icon from an earlier brand.
function readBrand(): { title: string; ver: string } {
  for (const dir of ["brand.local", "brand.example"]) {
    const file = path.resolve(__dirname, "..", "branding", dir, "brand.json");
    if (!fs.existsSync(file)) continue;
    const b = JSON.parse(fs.readFileSync(file, "utf-8"));
    const title = b.name_ar && b.name_ar !== b.name ? `${b.name} - ${b.name_ar}` : b.name;
    return { title, ver: String(Math.round(fs.statSync(file).mtimeMs)) };
  }
  return { title: "PolyVigil", ver: "0" };
}

function brandHtml(): Plugin {
  return {
    name: "brand-html",
    // "pre": the placeholders must be gone before Vite parses the HTML (a % in a URL is invalid).
    transformIndexHtml: {
      order: "pre",
      handler: (html) => {
        const b = readBrand();
        return html.replace(/%BRAND_NAME%/g, b.title).replace(/%BRAND_VER%/g, b.ver);
      },
    },
  };
}

export default defineConfig({
  plugins: [react(), brandHtml()],
  server: {
    port: 5173,
    host: true, // reachable from other machines on the network; /api is proxied, so the API stays local
    proxy: {
      "/api": "http://localhost:8000",
    },
  },
});
