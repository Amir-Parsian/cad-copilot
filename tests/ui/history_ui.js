// Drives the version history and conversations in a real browser (run by tests/test_history_ui.py).
// Usage: node history_ui.js <base url> <project id> <screenshot folder>
// Prints one JSON line with what it saw; exits non-zero on a failed check.
"use strict";

const { chromium } = require("playwright");

const [base, pid, shots] = process.argv.slice(2);

function check(cond, what) {
  if (!cond) throw new Error(`check failed: ${what}`);
}

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1360, height: 860 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("dialog", (d) => d.accept());
  const seen = {};
  const notices = () => page.$$eval(".notice", (n) => n.map((x) => x.textContent));
  /** Run ``action`` and return the notice it adds to the chat. */
  const noticeAfter = async (action) => {
    const count = (await notices()).length;
    await action();
    await page.waitForFunction((n) => document.querySelectorAll(".notice").length > n, count);
    return (await notices()).pop();
  };
  const items = () => page.$$eval("#history-dialog .hist-item", (n) => n.map((x) => ({
    id: Number(x.dataset.id), title: x.querySelector(".hist-title").textContent,
    current: x.classList.contains("current"), badges: x.querySelector(".hist-badges").textContent })));
  const userRows = () => page.$$eval("#transcript .msg.user, #transcript .msg-user", (n) => n.length);

  try {
    await page.goto(`${base}/#/p/${pid}`);
    await page.waitForSelector("#redo");
    await page.waitForFunction(() => !document.querySelector("#undo").disabled);
    check(await page.isDisabled("#redo"), "Redo starts disabled");
    seen.undoTitle = await page.getAttribute("#undo", "title");

    // Ctrl+Z with the focus outside text fields: one version back
    await page.click("#viewer-pane .viewer-hint");
    seen.afterUndo = await noticeAfter(() => page.keyboard.press("Control+z"));
    await page.waitForFunction(() => !document.querySelector("#redo").disabled);
    // Ctrl+Y (or Ctrl+Shift+Z): forward again
    seen.afterRedo = await noticeAfter(() => page.keyboard.press("Control+y"));
    await page.waitForFunction(() => document.querySelector("#redo").disabled && !document.querySelector("#undo").disabled);
    // in the message box, Ctrl+Z is the text's own undo
    const before = (await notices()).length;
    await page.fill("#input", "draft");
    await page.focus("#input");
    await page.keyboard.press("Control+z");
    await page.waitForTimeout(400);
    check((await notices()).length === before, "Ctrl+Z in the message box leaves the model alone");
    await page.fill("#input", "");
    await page.screenshot({ path: `${shots}/composer.png` });

    // the history panel: undo from there, then restore the first version
    await page.click("#history-open");
    await page.waitForSelector("#history-dialog .hist-item");
    seen.versions = await items();
    await page.screenshot({ path: `${shots}/history.png` });
    await page.click("#history-dialog .hist-head button:has-text('Undo')");
    await page.waitForFunction(() => document.querySelectorAll("#history-dialog .hist-badge.undone").length === 1);
    seen.afterPanelUndo = await items();
    await page.screenshot({ path: `${shots}/history-undone.png` });
    const last = page.locator("#history-dialog .hist-item").last();
    seen.restoreNotice = await noticeAfter(() => last.locator("button:has-text('Restore')").click());
    await page.waitForFunction((n) => document.querySelectorAll("#history-dialog .hist-item").length === n + 1,
      seen.versions.length);
    seen.afterRestore = await items();
    const href = await page.getAttribute("#history-dialog .hist-item:last-child a", "href");
    const download = await page.evaluate(async (u) => (await fetch(u)).status, href);
    check(download === 200, "a version downloads");
    await page.screenshot({ path: `${shots}/history-restored.png` });
    await page.click("#history-dialog .hist-head button:has-text('Close')");

    // conversations: new one (the old is archived), reopen the old one, rename it
    seen.rowsBefore = await userRows();
    await page.click("#project-more");
    await page.click("#project-menu [data-action=conversations]");
    await page.waitForSelector("#conversations-dialog .conv-item");
    await page.click("#conversations-dialog button:has-text('New conversation')");
    await page.waitForFunction(() => !document.querySelector("#transcript .msg-user"));
    await page.click("#project-more");
    await page.click("#project-menu [data-action=conversations]");
    await page.waitForFunction(() => document.querySelectorAll("#conversations-dialog .conv-item").length === 2);
    seen.conversations = await page.$$eval("#conversations-dialog .conv-item", (n) => n.map((x) => x.textContent));
    await page.screenshot({ path: `${shots}/conversations.png` });
    seen.reopenNotice = await noticeAfter(
      () => page.click("#conversations-dialog .conv-item:not(.current) button:has-text('Open')"));
    seen.rowsAfter = await userRows();
    await page.screenshot({ path: `${shots}/reopened.png` });
    await page.click("#project-more");
    await page.click("#project-menu [data-action=conversations]");
    await page.waitForSelector("#conversations-dialog .conv-item.current");
    await page.click("#conversations-dialog .conv-item.current button:has-text('Rename')");
    await page.fill("#conversations-dialog .conv-rename", "Bracket ribs");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => [...document.querySelectorAll("#conversations-dialog .conv-title")]
      .some((t) => t.textContent === "Bracket ribs"));
    await page.screenshot({ path: `${shots}/renamed.png` });
    seen.errors = errors;
    console.log(JSON.stringify(seen));
  } catch (err) {
    await page.screenshot({ path: `${shots}/failure.png` }).catch(() => {});
    console.log(JSON.stringify(Object.assign(seen, { failure: String(err), errors })));
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
