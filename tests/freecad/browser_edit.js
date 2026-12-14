// Drives the web app in Chromium (Playwright): edit a property in the Properties panel, see a refused
// value, rename the object, and suppress and move features from the design tree.
// Run by test_web_edit_browser.py with URL, LOGIN (the sign-in address `serve` prints), PID and OUT (a folder
// for screenshots) in the environment.
"use strict";
const { chromium } = require("playwright");

const { URL: BASE, LOGIN, PID, OUT } = process.env;
const log = (...a) => console.log(...a);
let page = null;

async function main() {
  const browser = await chromium.launch();
  page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  // (the refused value below is a 422 answer, which the console reports as a failed resource)
  page.on("console", (m) => { if (m.type() === "error" && !/status of 422/.test(m.text())) errors.push(m.text()); });
  if (LOGIN) await page.goto(LOGIN);  // sets the session cookie, then shows the app
  await page.goto(`${BASE}#/p/${PID}`);
  const item = (name) => page.locator(`[role=treeitem][data-name="${name}"] > .tree-row`);
  await item("Body").waitFor();
  // open the Body and pick the Pad
  if (!(await item("Pad").count())) await item("Body").locator(".twisty").click();
  await item("Pad").click();
  const row = (label) => page.locator(".props-rows dt", { hasText: new RegExp(`^${label}$`) }).locator("xpath=following-sibling::dd[1]");
  await row("Length").locator(".pe-value").waitFor();
  log("length before:", await row("Length").innerText());

  // a length in inches
  await row("Length").locator(".pe-value").click();
  const input = row("Length").locator("input.pe-input");
  await input.fill("0.5 in");
  await page.screenshot({ path: `${OUT}/1-editing.png` });
  await input.press("Enter");
  await page.waitForFunction(() => [...document.querySelectorAll(".props-rows dd")].some((d) => d.textContent.trim() === "12.7 mm"));
  log("length after:", await row("Length").innerText());
  await page.screenshot({ path: `${OUT}/2-applied.png` });

  // an angle is not a length: the server refuses it and the editor stays open with the reason
  await row("Length").locator(".pe-value").click();
  await row("Length").locator("input.pe-input").fill("30 deg");
  await row("Length").locator("input.pe-input").press("Enter");
  const err = row("Length").locator(".pe-error");
  await err.waitFor();
  log("refused:", await err.innerText());
  await page.screenshot({ path: `${OUT}/3-refused.png` });
  await row("Length").locator("input.pe-input").press("Escape");
  await row("Length").locator(".pe-value").waitFor();

  // a choice and a yes/no property
  await row("Reversed").locator("input[type=checkbox]").check();
  await row("Reversed").locator(".pe-checkline span", { hasText: "Yes" }).waitFor();
  await row("Reversed").locator("input[type=checkbox]").uncheck();
  await row("Reversed").locator(".pe-checkline span", { hasText: "No" }).waitFor();
  // FreeCAD 26 has the Side Type choice; FreeCAD 1.0 has none, so its Type choice is used there
  const sideType = (await page.locator(".props-rows dt", { hasText: /^Side Type$/ }).count()) > 0;
  const [choice, other, back] = sideType ? ["Side Type", "Symmetric", "One side"] : ["Type", "TwoLengths", "Length"];
  await row(choice).locator("select").selectOption(other);
  await page.locator(".props-rows dt", { hasText: /^Length2$/ }).waitFor({ state: "attached" });
  await page.waitForFunction(([name, value]) => {
    const dt = [...document.querySelectorAll(".props-rows dt")].find((d) => d.textContent === name);
    return dt && dt.nextElementSibling.querySelector("select").value === value;
  }, [choice, other]);
  await page.screenshot({ path: `${OUT}/2b-choices.png` });
  await row(choice).locator("select").selectOption(back);
  log("reversed and side type changed");

  // rename
  await page.locator(".props-name").click();
  await page.locator(".props-titles input.pe-input").fill("Base plate");
  await page.locator(".props-titles input.pe-input").press("Enter");
  await page.locator('[role=treeitem][data-name="Pad"] .tlabel', { hasText: "Base plate" }).waitFor();
  log("renamed in tree");

  // suppress the pocket from the design tree, then move it after the fillet
  await item("Pocket").click();
  await item("Pocket").locator('.pe-tbtn[aria-pressed]').click();
  await page.locator('[role=treeitem][data-name="Pocket"] > .tree-row.suppressed').waitFor();
  log("pocket suppressed");
  await page.screenshot({ path: `${OUT}/4-suppressed.png` });
  await item("Pocket").locator('.pe-tbtn[aria-pressed]').click();
  await page.locator('[role=treeitem][data-name="Pocket"] > .tree-row:not(.suppressed)').waitFor();
  await item("Pocket").locator(".pe-tbtn").nth(1).click();  // move down: after the other pocket
  await page.waitForFunction(() => {
    const names = [...document.querySelectorAll('[role=treeitem][data-name="Body"] > ul > [role=treeitem]')].map((x) => x.dataset.name);
    return names.indexOf("Pocket") > names.indexOf("Pocket001");
  });
  log("pocket moved after Pocket001");
  // the ribbon offers the same feature commands
  const ribbon = await page.locator('.rgroup[aria-label="Feature"] .rlabel').allInnerTexts();
  log("ribbon:", ribbon.join(", "));
  await page.screenshot({ path: `${OUT}/5-moved.png` });

  // re-attach a sketch from the ribbon: 3 mm above the XY plane
  await item("Pocket001").locator(".twisty").click();
  await item("Sketch002").click();
  await page.locator('.rbtn[data-command="reattach"]').click();
  const form = page.locator(".ribbon-pop.pop-form");
  await form.waitFor();
  await form.locator('[data-field="offset"] input').nth(2).fill("3");
  await page.screenshot({ path: `${OUT}/6-reattach-form.png` });
  await form.locator("button[type=submit]").click();
  await page.locator(".toast", { hasText: "is attached to" }).waitFor();
  log("reattached:", await page.locator(".toast", { hasText: "is attached to" }).first().innerText());
  await row("Attachment Offset").locator(".pe-value", { hasText: "(0, 0, 3) mm" }).waitFor();
  log("offset:", await row("Attachment Offset").innerText());
  await page.screenshot({ path: `${OUT}/7-reattached.png` });
  if (errors.length) log("page errors:", errors.join(" | "));
  await browser.close();
  page = null;
  if (errors.length) process.exit(3);
}

main().catch(async (e) => {
  console.error(e);
  if (page) {
    try {
      await page.screenshot({ path: `${OUT}/failed.png` });
      console.error("panel:", await page.locator("#props-body").innerText());
    } catch (_) { /* the page is gone */ }
  }
  process.exit(1);
});
