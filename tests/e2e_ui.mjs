// Browser end-to-end test of the console against a RUNNING install with real databases.
// Data-agnostic: everything it expects is read from /api first, so it works on any estate.
// It changes nothing permanently: one temporary database ("ui-e2e-*", a copy of an existing
// Qdrant/any node's address) is added, edited, paused and deleted again.
//   npm i --no-save playwright@1.56.1 && npx playwright install chromium   (once)
//   node tests/e2e_ui.mjs [http://localhost:5173] [screenshot-dir]
// Exit code 0 = all passed. Screenshots of every state go to the screenshot dir for review.
import { mkdirSync } from "node:fs";
import { chromium } from "playwright";

const BASE = process.argv[2] ?? "http://localhost:5173";
const OUT = process.argv[3] ?? "e2e-ui-shots";
const TEMP = `ui-e2e-${Date.now().toString(36)}`;
mkdirSync(OUT, { recursive: true });

const results = [];
// Waits for the element instead of sampling once: right after a navigation the sidebar and lists render a moment later.
const visible = (locator, timeout = 8000) => locator.first().waitFor({ state: "visible", timeout }).then(() => true, () => false);
const check = (name, ok, detail = "") => {
  results.push({ name, ok: Boolean(ok), detail });
  console.log(`  ${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  - " + detail : ""}`);
};
const step = async (name, fn) => {
  try {
    await fn();
  } catch (e) {
    check(`${name} (crashed)`, false, String(e).split("\n")[0]);
  }
};
const api = async (path, init) => (await fetch(`${BASE}/api${path}`, init)).json();

const browser = await chromium.launch();
const errors = [];
async function newPage({ theme = "dark", lang = "en", width = 1440, height = 900, rail = false } = {}) {
  const ctx = await browser.newContext({ viewport: { width, height } });
  await ctx.addInitScript(([t, l, r]) => {
    localStorage.setItem("polyvigil-theme", t);
    localStorage.setItem("polyvigil-lang", l);
    localStorage.setItem("polyvigil-ai-panel-open", "0");
    localStorage.setItem("polyvigil-sidebar-collapsed", String(r));
  }, [theme, lang, rail]);
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errors.push(m.text()));
  return page;
}
const shot = (page, name, fullPage = false) => page.screenshot({ path: `${OUT}/${name}.png`, fullPage });

const fleet = await api("/fleet");
const kinds = await api("/nodes/kinds");
const status = await api("/auth/status");
const families = [...new Set(fleet.nodes.map((n) => n.family))];
console.log(`Estate: ${fleet.nodes.length} databases, ${families.length} types (${families.join(", ")}); role ${status.role ?? "?"}`);
const page = await newPage();
const nav = page.getByRole("navigation", { name: "Main navigation" });

await step("sidebar", async () => {
  await page.goto(`${BASE}/`);
  await nav.waitFor();
  // The database list and the System group arrive with the first fleet poll.
  await nav.getByRole("link", { name: new RegExp(`^${kinds.families?.[families[0]]?.en ?? families[0]}`) }).first().waitFor();
  if (status.role === "admin") await nav.getByRole("link", { name: "System health" }).waitFor();
  for (const label of ["Overview", "Findings", "Query analysis", "All databases"]) {
    check(`sidebar: '${label}' link`, await visible(nav.getByRole("link", { name: label })));
  }
  for (const f of families) {
    const label = kinds.families?.[f]?.en ?? f;
    check(`sidebar: database type '${label}' listed`, await visible(nav.getByRole("link", { name: new RegExp(`^${label}`) })));
  }
  if (status.role === "admin") {
    for (const label of ["System health", "Data flow", "AI & models", "Users & roles", "Settings"]) {
      check(`sidebar: system link '${label}'`, await visible(nav.getByRole("link", { name: label })));
    }
  }
  // Opening a type with several engines lists those engines underneath it, and nothing deeper.
  const multi = families.find((f) => new Set(fleet.nodes.filter((n) => n.family === f).map((n) => n.kind)).size > 1);
  if (multi) {
    const label = kinds.families?.[multi]?.en ?? multi;
    await nav.getByRole("link", { name: new RegExp(`^${label}`) }).first().click();
    await page.waitForURL(`${BASE}/types/${multi}`);
    const engines = [...new Set(fleet.nodes.filter((n) => n.family === multi).map((n) => n.kind_label))];
    for (const e of engines) check(`sidebar: open type shows engine '${e}'`, await visible(nav.getByRole("link", { name: new RegExp(`^${e}`) })));
    await shot(page, "01-type-open");
  }
});

await step("overview", async () => {
  await page.goto(`${BASE}/`);
  await page.getByRole("heading", { name: "Overview", level: 1 }).waitFor();
  await page.locator("section[aria-labelledby^='lane-']").first().waitFor();
  check("overview: one lane per database type", (await page.locator("section[aria-labelledby^='lane-']").count()) === families.length,
    `${await page.locator("section[aria-labelledby^='lane-']").count()} vs ${families.length}`);
  for (const n of fleet.nodes) check(`overview: heatmap row for ${n.name}`, await visible(page.getByText(n.name, { exact: true })));
  await shot(page, "02-overview", true);
});

await step("type and engine pages", async () => {
  for (const f of families) {
    await page.goto(`${BASE}/types/${f}`);
    await page.waitForTimeout(1200);
    const members = fleet.nodes.filter((n) => n.family === f && !n.deep);
    for (const n of members) check(`type ${f}: lists ${n.name}`, await visible(page.getByText(n.name, { exact: true })));
    await shot(page, `03-type-${f}`, true);
  }
  // An engine page shows one tab per instance and opens the requested one.
  const engine = fleet.nodes.find((n) => !n.deep);
  if (engine) {
    await page.goto(`${BASE}/types/${engine.family}/${engine.kind}?db=${encodeURIComponent(engine.name)}`);
    await page.getByRole("heading", { name: engine.name, exact: true, level: 1 }).waitFor();
    const tabs = await page.getByRole("tab").count();
    const same = fleet.nodes.filter((n) => n.kind === engine.kind).length;
    check(`engine ${engine.kind}: one tab per instance`, tabs === same, `${tabs} vs ${same}`);
  }
});

await step("every database page renders", async () => {
  for (const n of fleet.nodes.filter((x) => !x.deep)) {
    await page.goto(`${BASE}/databases/${n.id}`);
    await page.getByRole("heading", { name: n.name, exact: true, level: 1 }).waitFor();
    await page.waitForTimeout(800);
    const tiles = await page.locator("article").count();
    check(`database ${n.name} (${n.kind}): ${tiles} metric tiles`, tiles >= 3);
    await shot(page, `04-node-${n.name}`, true);
  }
  const sql = fleet.nodes.find((x) => x.deep);
  if (sql) {
    await page.goto(`${BASE}/databases/sqlserver`);
    const tabs = page.getByRole("navigation", { name: "SQL Server sections" });
    const ok = await tabs.getByRole("link", { name: "Queries", exact: true }).waitFor({ timeout: 15000 }).then(() => true, () => false);
    check("sql server: workspace tabs (Health, Findings, Queries)", ok);
  }
});

await step("findings and queries", async () => {
  await page.goto(`${BASE}/findings`);
  await page.getByRole("button", { name: /All databases/ }).waitFor();
  const items = page.locator("nav[aria-label='Filter by type and database'] li");
  await page.waitForFunction((n) => document.querySelectorAll("nav[aria-label='Filter by type and database'] li").length >= n, fleet.nodes.length, { timeout: 15000 }).catch(() => {});
  check("findings: every database in the filter",
    (await items.count()) === fleet.nodes.length, `${await items.count()} vs ${fleet.nodes.length}`);
  await shot(page, "05-findings");
  await page.goto(`${BASE}/queries`);
  const offered = await page.getByRole("tab").first().waitFor({ timeout: 15000 }).then(() => true, () => false);
  check("queries: an engine tab is offered", offered);
});

await step("fleet filters", async () => {
  await page.goto(`${BASE}/databases`);
  await page.locator("a.star").first().waitFor();
  check("fleet: one star per database", (await page.locator("a.star").count()) === fleet.nodes.length);
  const one = fleet.nodes.find((n) => !n.deep) ?? fleet.nodes[0];
  await page.getByPlaceholder("Search name, host or tag").fill(one.name);
  const cards = await page.locator("main h3.truncate").allTextContents();
  check(`search '${one.name}' finds it`, cards.some((c) => c.includes(one.name)), cards.join(","));
  await page.getByPlaceholder("Search name, host or tag").fill("");
  await page.getByRole("combobox", { name: "Filter by database type" }).selectOption(one.family);
  const typed = await page.locator("main h3.truncate").allTextContents();
  check(`type filter '${one.family}' shows only that type`, typed.length === fleet.nodes.filter((n) => n.family === one.family).length, typed.join(","));
  await page.getByRole("combobox", { name: "Filter by database type" }).selectOption("all");
});

// Full add -> test -> save -> edit -> pause -> delete cycle with a temporary copy of a real address.
const donor = fleet.nodes.find((n) => !n.deep && !n.has_password && n.status !== "down");
await step("add, edit, pause, delete", async () => {
  if (!donor) return check("add cycle: skipped, no password-free database to copy", true);
  await page.goto(`${BASE}/databases`);
  await page.getByRole("button", { name: "Add database" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.waitFor();
  check("drawer: modal dialog", (await dialog.getAttribute("aria-modal")) === "true");
  await page.keyboard.press("Escape");
  check("drawer: Escape closes it", (await page.getByRole("dialog").count()) === 0);

  await page.getByRole("button", { name: "Add database" }).first().click();
  await page.getByRole("button", { name: new RegExp(`^${donor.kind_label}`) }).click();
  await page.getByRole("button", { name: "Save and start monitoring" }).click();
  check("drawer: empty form explains what is missing", await page.getByText("Enter a name and a host.").isVisible());
  await page.locator("#nd-name").fill(TEMP);
  await page.locator("#nd-host").fill(donor.host);
  if (donor.port) await page.locator("#nd-port").fill(String(donor.port));
  await page.locator("#nd-tags").fill("e2e");
  await page.getByRole("button", { name: "Test connection" }).click();
  await page.getByRole("status").getByText(/Connection works/).waitFor({ timeout: 30000 });
  check(`drawer: test connection to ${donor.kind} works`, true);
  await page.getByRole("button", { name: "Save and start monitoring" }).click();
  await page.getByRole("dialog").waitFor({ state: "detached" });

  const created = (await api("/fleet")).nodes.find((n) => n.name === TEMP);
  check("saved database exists", !!created);
  await page.goto(`${BASE}/databases/${created.id}`);
  await page.getByRole("heading", { name: TEMP, level: 1 }).waitFor();
  check("sidebar picks the new database up", (await api("/fleet")).nodes.length === fleet.nodes.length + 1);

  await page.getByRole("button", { name: "Edit" }).click();
  check("edit: drawer prefilled", (await page.locator("#nd-name").inputValue()) === TEMP);
  await page.locator("#nd-name").fill(`${TEMP}-2`);
  await page.getByRole("button", { name: "Save changes" }).click();
  await page.getByRole("dialog").waitFor({ state: "detached" });
  await page.getByRole("heading", { name: `${TEMP}-2`, level: 1 }).waitFor();
  check("edit: rename saved", true);

  await page.getByRole("button", { name: "Pause" }).click();
  await page.getByRole("button", { name: "Resume" }).waitFor({ timeout: 10000 });
  check("pause: becomes Paused", true);
  await page.getByRole("button", { name: "Resume" }).click();
  await page.getByRole("button", { name: "Pause" }).waitFor({ timeout: 10000 });

  await page.getByRole("button", { name: "Delete" }).click();
  await page.getByText("Delete this database and its history?").locator("..").getByRole("button", { name: "Delete" }).click();
  await page.waitForURL(`${BASE}/databases`);
  await page.waitForTimeout(800);
  check("delete: temporary database gone", !(await api("/fleet")).nodes.some((n) => n.name.startsWith(TEMP)));
});

await step("system pages", async () => {
  if (status.role !== "admin") return check("system pages: skipped (not admin)", true);
  for (const [path, title] of [["/system/health", "System health"], ["/system/flow", "Data flow"], ["/system/ai", "AI & models"], ["/system/users", "Users & roles"], ["/system/audit", "Audit log"]]) {
    await page.goto(`${BASE}${path}`);
    await page.getByRole("heading", { name: title, level: 1 }).waitFor({ timeout: 30000 });
    check(`${title}: page renders`, true);
    await page.waitForTimeout(1500);
    await shot(page, `06-${path.split("/").pop()}`, true);
  }
});

await step("estate report", async () => {
  await page.goto(`${BASE}/report`);
  await page.getByRole("heading", { name: "Estate report", level: 1 }).waitFor({ timeout: 30000 });
  check("report: one row per database", await visible(page.getByText(fleet.nodes[0].name, { exact: true })));
  check("report: print / save as PDF offered", await visible(page.getByRole("button", { name: /save as PDF/ })));
  await shot(page, "07-report", true);
});

await step("top bar switches", async () => {
  await page.goto(`${BASE}/`);
  const theme = page.getByRole("group", { name: "Theme" });
  await theme.getByRole("button", { name: /Light/ }).click();
  check("theme: Light applies", (await page.evaluate(() => document.documentElement.dataset.theme)) === "light");
  check("theme: chosen half is marked", (await theme.getByRole("button", { name: /Light/ }).getAttribute("aria-pressed")) === "true");
  await theme.getByRole("button", { name: /Dark/ }).click();
  await page.getByRole("button", { name: "Language" }).click();
  await page.waitForFunction(() => document.documentElement.dir === "rtl");
  check("language: switches to Arabic, right-to-left", true);
  await page.getByRole("button", { name: "اللغة" }).click();
  await page.waitForFunction(() => document.documentElement.dir === "ltr");
});

await step("collapsed rail", async () => {
  const r = await newPage({ rail: true, theme: "light" });
  await r.goto(`${BASE}/`);
  const railNav = r.getByRole("navigation", { name: "Main navigation" });
  await railNav.waitFor();
  const w = await r.evaluate(() => document.querySelector("aside").getBoundingClientRect().width);
  check("rail: sidebar collapses to icons", w <= 90, `${w}px`);
  check("rail: links keep their names for screen readers", await railNav.getByRole("link", { name: "Findings" }).isVisible());
  await r.screenshot({ path: `${OUT}/07-rail-light.png` });
});

await step("arabic light", async () => {
  const a = await newPage({ theme: "light", lang: "ar" });
  await a.goto(`${BASE}/`);
  await a.getByRole("heading", { name: "نظرة عامة", level: 1 }).waitFor();
  check("arabic: document is right-to-left", (await a.evaluate(() => document.documentElement.dir)) === "rtl");
  check("arabic: light theme applied", (await a.evaluate(() => document.documentElement.dataset.theme)) === "light");
  const box = await a.evaluate(() => document.querySelector("aside").getBoundingClientRect().left);
  check("arabic: sidebar sits on the right", box > 700, `left ${box}px`);
  await a.screenshot({ path: `${OUT}/08-overview-ar-light.png`, fullPage: true });
  if (status.role === "admin") {
    await a.goto(`${BASE}/system/flow`);
    await a.getByRole("heading", { name: "تدفق البيانات", level: 1 }).waitFor();
    await a.waitForTimeout(1500);
    await a.screenshot({ path: `${OUT}/09-flow-ar.png`, fullPage: true });
  }
});

await step("mobile", async () => {
  const m = await newPage({ width: 390, height: 844 });
  await m.goto(`${BASE}/`);
  await m.getByRole("heading", { name: "Overview", level: 1 }).waitFor();
  await m.waitForTimeout(1500);
  const overflow = await m.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  check("mobile 390px: no horizontal page scroll", overflow <= 1, `overflow ${overflow}px`);
  const mainWidth = await m.evaluate(() => document.querySelector("main").getBoundingClientRect().width);
  check("mobile 390px: content keeps a usable width", mainWidth >= 250, `main ${mainWidth}px`);
  await m.screenshot({ path: `${OUT}/10-mobile.png`, fullPage: true });
});

// Safety net: never leave the temporary database behind, even after a failure above.
for (const n of (await api("/fleet")).nodes.filter((x) => x.name.startsWith("ui-e2e-"))) {
  await fetch(`${BASE}/api/nodes/${n.id}`, { method: "DELETE" });
  console.log(`  cleaned up ${n.name}`);
}

check("no JavaScript errors in the browser", errors.length === 0, errors.slice(0, 3).join(" | "));
await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} UI checks passed`);
failed.forEach((f) => console.log(`FAILED: ${f.name} ${f.detail}`));
process.exit(failed.length ? 1 : 0);
