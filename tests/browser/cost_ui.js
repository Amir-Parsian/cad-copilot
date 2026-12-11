// Drives the web app's cost display in Chromium (Playwright); run by tests/test_web_cost_ui.py.
// Usage: node cost_ui.js <base url> <project id> <screenshot folder>
// Prints one JSON object with what the page showed.
const { chromium } = require("playwright");
const path = require("path");

(async () => {
  const [base, pid, shots] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 860 } });
  const out = { errors: [] };
  page.on("pageerror", (e) => out.errors.push(String(e)));
  try {
    await page.goto(`${base}/#/p/${pid}`);
    const input = page.locator("#input");
    await input.waitFor();

    // a turn: the footer shows what the request cost
    await input.fill("add a");
    await input.press("Enter");
    await page.locator("#cost-bar .cost-turn").waitFor();
    await page.waitForFunction(() => !document.querySelector("#send").disabled
      && document.querySelector("#transcript").textContent.includes("Done."));
    out.bar = await page.locator("#cost-bar").innerText();
    out.notices = await page.locator("#transcript").innerText();
    await page.screenshot({ path: path.join(shots, "cost-1-footer.png") });

    // the next turn passes the daily budget: paused, with "Continue anyway"
    await input.fill("add b");
    await input.press("Enter");
    const cont = page.locator("#budget-continue");
    await cont.waitFor();
    out.paused = await page.locator(".budget-paused").innerText();
    out.continueLabel = await cont.innerText();
    await page.screenshot({ path: path.join(shots, "cost-2-paused.png") });
    await cont.click();
    await page.waitForFunction(() => document.querySelector("#transcript").textContent.includes("Went on."));
    out.pausedAfter = await page.locator(".budget-paused").count();
    out.barAfter = await page.locator("#cost-bar").innerText();

    // project menu -> Usage and cost
    await page.locator("#project-more").click();
    await page.locator('#project-menu [data-action="usage"]').click();
    const dialog = page.locator("#cost-dialog");
    await dialog.waitFor({ state: "visible" });
    await page.locator("#cost-body table").waitFor();
    out.dialog = await page.locator("#cost-body").innerText();
    await page.screenshot({ path: path.join(shots, "cost-3-details.png") });
    await page.locator("#cost-close").click();
    out.dialogOpenAfterClose = await dialog.evaluate((d) => d.open);

    // Settings -> Behaviour -> Cost and limits shows the configured budgets (not saved here)
    await page.locator("#open-settings").click();
    await page.locator("#st-tab-behaviour").click();
    const day = page.locator("#st-budget-day-tokens");
    await day.waitFor({ state: "visible" });
    await day.scrollIntoViewIfNeeded();
    out.settings = {
      dayTokens: await day.inputValue(),
      turnUsd: await page.locator("#st-budget-turn-usd").inputValue(),
      loopGuard: await page.locator("#st-loop-guard").isChecked(),
      lean: await page.locator("#st-lean").isChecked(),
    };
    await page.screenshot({ path: path.join(shots, "cost-4-settings.png") });
  } catch (e) {
    out.errors.push(String(e && e.stack || e));
    try { await page.screenshot({ path: path.join(shots, "cost-error.png") }); } catch (_) { /* ignore */ }
  }
  await browser.close();
  console.log(JSON.stringify(out));
})();
