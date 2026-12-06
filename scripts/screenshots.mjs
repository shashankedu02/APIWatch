// Take screenshots of the running app (used by CI against DEMO data). Usage: node scripts/screenshots.mjs http://127.0.0.1:8000 OUTDIR
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
const [base, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const browser = await chromium.launch({ args: ["--no-sandbox"] });
try {
  const desktop = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  await desktop.goto(base, { waitUntil: "networkidle" });
  await desktop.waitForSelector("text=DEMO", { timeout: 15000 });
  await desktop.screenshot({ path: `${out}/overview.png` });
  for (const tab of ["Endpoints", "Analytics", "History", "Settings"]) {
    const button = desktop.locator("aside button", { hasText: new RegExp(tab, "i") }).first();
    if (await button.count()) {
      await button.click();
      await desktop.waitForTimeout(600);
      await desktop.screenshot({ path: `${out}/${tab.toLowerCase()}.png` });
    }
  }
  const phone = await browser.newPage({ viewport: { width: 390, height: 800 }, deviceScaleFactor: 2 });
  await phone.goto(base, { waitUntil: "networkidle" });
  await phone.waitForSelector("text=DEMO", { timeout: 15000 });
  await phone.screenshot({ path: `${out}/overview-phone.png` });
} finally {
  await browser.close();
}
