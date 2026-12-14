/* Drives the welcome screen in Chromium with Playwright and prints what it saw as JSON.
 * Used by tests/test_welcome_browser.py:  node welcome_check.js <base url> <screenshot folder> */
"use strict";

const { chromium } = require("playwright");

(async () => {
  const [base, shots] = process.argv.slice(2);
  const out = { errors: [] };
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
  page.on("pageerror", (e) => out.errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") out.errors.push(m.text()); });
  const text = (sel) => page.$eval(sel, (n) => n.textContent.replace(/\s+/g, " ").trim());

  // first run: no projects, no model
  await page.goto(base);
  await page.waitForSelector(".welcome .tcard");
  out.welcome = {
    cards: await page.$$eval(".tcard-title", (ns) => ns.map((n) => n.textContent)),
    demo: await text(".w-demo"),
    setupBanner: await page.$eval("#setup-banner", (n) => !n.hidden),
    projectHidden: await page.$eval("#project", (n) => n.hidden),
  };
  await page.screenshot({ path: `${shots}/welcome.png` });

  // a template card: a project with the request in the message box, nothing sent
  await page.click('.tcard:has-text("Flange with bolt circle") .tcard-main');
  await page.waitForFunction(() => document.querySelector("#input").value.length > 0);
  await page.waitForSelector(".starters .starter");
  out.template = {
    name: await text("#p-name"),
    input: await page.inputValue("#input"),
    starters: await page.$$eval(".starters .starter", (ns) => ns.length),
  };
  await page.screenshot({ path: `${shots}/template.png` });

  // sending without a model: the "connect a model" step, the message stays
  await page.click("#send");
  await page.waitForSelector(".connect-card");
  out.connect = {
    card: await text(".connect-card"),
    buttons: await page.$$eval(".connect-card button", (ns) => ns.map((n) => n.textContent)),
    input: await page.inputValue("#input"),
    errors: await page.$$eval(".notice.error", (ns) => ns.length),
  };
  await page.screenshot({ path: `${shots}/connect.png` });

  // the free local option: this project uses the Ollama profile from now on
  await page.click('.connect-card button:has-text("Use Ollama for this project")');
  await page.waitForFunction(() => document.querySelector("#setup-banner").hidden);
  out.ollama = {
    model: await page.$eval("#profile", (n) => n.options[n.selectedIndex].textContent),
    input: await page.inputValue("#input"),
    card: await page.$$eval(".connect-card", (ns) => ns.length),
  };

  // back to the welcome screen, and the sample project
  await page.click("#welcome-open");
  await page.waitForSelector("#w-sample");
  await page.click("#w-sample");
  await page.waitForSelector(".demo-banner");
  await page.waitForFunction(() => document.querySelector("#stop").disabled && document.querySelectorAll(".msg-assistant").length > 0);
  out.demo = {
    name: await text("#p-name"),
    banner: await text(".demo-banner"),
    users: await page.$$eval(".msg-user", (ns) => ns.map((n) => {
      const c = n.cloneNode(true);  // without its Copy/Edit buttons
      c.querySelectorAll(".msg-actions").forEach((a) => a.remove());
      return c.textContent;
    })),
    replies: await page.$$eval(".msg-assistant", (ns) => ns.map((n) => {
      const c = n.cloneNode(true);  // without its Copy/Retry buttons
      c.querySelectorAll(".msg-actions").forEach((a) => a.remove());
      return c.textContent.trim();
    })),
    tools: await page.$$eval("details.tool .name", (ns) => ns.map((n) => n.textContent)),
    status: await text("#status"),
    sidebar: await page.$$eval("#project-list > li > a", (ns) => ns.map((n) => n.textContent.trim())),
  };
  await page.screenshot({ path: `${shots}/demo.png` });

  // the welcome screen now reopens the sample instead of playing it again
  await page.click("#welcome-open");
  await page.waitForSelector("#w-sample");
  out.reopen = await text("#w-sample");
  await page.click("#w-sample");
  await page.waitForSelector(".demo-banner");
  out.projectsAfter = await page.$$eval("#project-list > li", (ns) => ns.length);

  // a narrow 3D view has a shorter toolbar: viewer.js sets a class (no container queries, for Safari 14)
  const pane = () => page.$eval("#viewer-pane", (n) => ({ width: n.clientWidth, narrow: n.classList.contains("narrow") }));
  const views = () => page.$$eval(".view-buttons [data-view]",
    (ns) => ns.filter((n) => getComputedStyle(n).display !== "none").map((n) => n.dataset.view));
  await page.setViewportSize({ width: 2400, height: 900 });
  await page.waitForFunction(() => !document.querySelector("#viewer-pane").classList.contains("narrow"));
  out.wide = { pane: await pane(), views: await views() };
  await page.setViewportSize({ width: 1100, height: 900 });
  await page.waitForFunction(() => document.querySelector("#viewer-pane").classList.contains("narrow"));
  out.narrow = { pane: await pane(), views: await views() };
  await page.screenshot({ path: `${shots}/narrow.png` });

  await browser.close();
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
