// Takes the README screenshots from a running quick start, in the dark theme, and masks
// anything deployment-specific (model-server address) by script, never by hand.
//
//   npm i --no-save playwright@1.56.1 && npx playwright install chromium   (once, anywhere)
//   node scripts/screenshots.mjs [http://localhost:8080] [docs/images]
import { mkdirSync } from "node:fs";
import { chromium } from "playwright";

const BASE = process.argv[2] ?? "http://localhost:8080";
const OUT = process.argv[3] ?? "docs/images";
const MASKED_ENDPOINT = "http://ollama:11434";
mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
await context.addInitScript(() => {
  localStorage.setItem("polyvigil-theme", "dark");
  if (!localStorage.getItem("polyvigil-lang")) localStorage.setItem("polyvigil-lang", "en");  // default only: the Arabic shot switches it
  localStorage.setItem("polyvigil-ai-panel-open", "0");
});

// Mask: the model-server address shown in Settings and anywhere else on the page.
async function mask(page) {
  await page.evaluate((masked) => {
    for (const input of document.querySelectorAll("input")) {
      if (/^https?:\/\//.test(input.value)) input.value = masked;
    }
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      node.nodeValue = node.nodeValue.replace(/https?:\/\/[\w.-]+:\d+(\/v1)?/g, masked);
    }
  }, MASKED_ENDPOINT);
}

async function shot(page, name) {
  await page.waitForTimeout(3000);
  await mask(page);
  await page.screenshot({ path: `${OUT}/${name}.png` });
  console.log(`${OUT}/${name}.png`);
}

const page = await context.newPage();

await page.goto(`${BASE}/databases`, { waitUntil: "load" });
await shot(page, "fleet");

// A node page: the first non-SQL card in the fleet.
await page.locator('a[href^="/databases/"]').filter({ hasText: "session-cache" }).first().click();
await shot(page, "node");

// Add-database drawer: pick Qdrant (no credentials needed in the demo) and run the connection test.
await page.goto(`${BASE}/databases`, { waitUntil: "load" });
await page.getByRole("button", { name: "Add database" }).click();
await page.getByRole("button", { name: /^Qdrant/ }).click();
await page.locator("#nd-name").fill("vectors-staging");
await page.locator("#nd-host").fill("qdrant");
await page.getByRole("button", { name: "Test connection" }).click();
await page.getByRole("status").waitFor({ timeout: 30000 });
await shot(page, "add-node");

await page.goto(`${BASE}/`, { waitUntil: "load" });
await shot(page, "overview");

await page.goto(`${BASE}/findings`, { waitUntil: "load" });
await shot(page, "findings");

const insights = page.getByText(/root cause/i).first();
if (await insights.count()) {
  await insights.scrollIntoViewIfNeeded();
  await shot(page, "correlation");
}

await page.goto(`${BASE}/queries`, { waitUntil: "load" });
// A query from the DemoShop workload (the cursor procedure), not the one-off setup script.
const preferred = page.locator("main button.border-s-4", { hasText: "Procedure the workload" });
await page.locator("main button.border-s-4").first().waitFor();
await ((await preferred.count()) ? preferred.first() : page.locator("main button.border-s-4").first()).click();
await page.getByRole("button", { name: "Execution plan", exact: true }).click();
await shot(page, "query-plan");

await page.goto(`${BASE}/settings`, { waitUntil: "load" });
await shot(page, "settings-ai");

await page.goto(`${BASE}/report`, { waitUntil: "load" });
await shot(page, "report");

await page.evaluate(() => localStorage.setItem("polyvigil-lang", "ar"));  // same as the EN / عربي switch
await page.goto(`${BASE}/`, { waitUntil: "load" });
await shot(page, "arabic");

// Sign-in page: the demo runs with auth off, so ask the page to render as if it were on.
// Fresh context: the language chosen above is remembered per browser.
const loginContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
await loginContext.addInitScript(() => localStorage.setItem("polyvigil-theme", "dark"));
const login = await loginContext.newPage();
await login.route("**/api/auth/status", (route) => route.fulfill({ json: { enabled: true, user: null } }));
await login.goto(`${BASE}/`, { waitUntil: "load" });
await shot(login, "login");

await browser.close();
