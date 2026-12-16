// Record the second half of the narrated tour: drive the real OpenFillet app in Chromium the way a person
// would and keep what the window shows. The first half is the showcase (record.js).
//
// Started by make_tour.py, which starts the scripted model (tour_model.py) and the app's engine first.
// Usage: node tour.js URL OUT_DIR SCRIPT.json
//
// The chapters: a hand sketch attached to a message becomes a bracket; the bracket's upright is made taller
// from the Properties panel; a STEP file is uploaded, a feature is found with search (Ctrl+K), the top face is
// picked in the 3D view and countersunk holes are added; Undo, Redo and the version history; the model
// providers in Settings.
//
// Writes OUT_DIR/frames/*.jpg and OUT_DIR/timeline.json in record.js's format. Its "beats" mark where a
// narration line starts; make_tour.py times the film to the voice from them.

"use strict";

const fs = require("fs");
const path = require("path");

function loadPlaywright() {
  const tries = ["playwright", "/opt/node-tools/node_modules/playwright"];
  if (process.env.PLAYWRIGHT_MODULE) tries.unshift(process.env.PLAYWRIGHT_MODULE);
  for (const t of tries) {
    try { return require(t); } catch (_) { /* next */ }
  }
  throw new Error("Playwright for Node is needed: npm install playwright && npx playwright install chromium");
}

const [base, out, scriptFile] = process.argv.slice(2);
const script = JSON.parse(fs.readFileSync(scriptFile, "utf-8"));
const { width: W, height: H, scale: SCALE } = script.window;
const QUICK = Boolean(script.quick);

const timeline = { window: script.window, frames: [], mouse: [], clicks: [], beats: [], speeds: [], scenes: [], seen: {} };
const now = () => Date.now() / 1000;
const sleep = (ms) => new Promise((r) => setTimeout(r, QUICK ? Math.min(ms, 60) : ms));

function hookViewer() {
  let V;
  Object.defineProperty(window, "CopilotViewer", {
    configurable: true,
    get() { return V; },
    set(Base) {
      V = class extends Base {
        constructor(...args) { super(...args); window.__viewer = this; }
      };
    },
  });
}

let failPage = null;

async function main() {
  const { chromium } = loadPlaywright();
  fs.mkdirSync(path.join(out, "frames"), { recursive: true });
  const browser = await chromium.launch({
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--font-render-hinting=none",
      `--force-device-scale-factor=${SCALE}`, `--window-size=${W},${H}`, "--hide-scrollbars"],
  });
  const context = await browser.newContext({ viewport: null, colorScheme: "light", acceptDownloads: true });
  await context.addInitScript(hookViewer);
  const page = await context.newPage();
  failPage = page;
  page.on("pageerror", (e) => console.error("page error:", e.message));

  const cdp = await context.newCDPSession(page);
  let frameNo = 0;
  const writes = [];
  cdp.on("Page.screencastFrame", (f) => {
    const file = String(frameNo++).padStart(6, "0") + ".jpg";
    timeline.frames.push({ t: f.metadata.timestamp, file });
    writes.push(fs.promises.writeFile(path.join(out, "frames", file), Buffer.from(f.data, "base64")));
    cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }).catch(() => {});
  });

  // ------------------------------------------------------------------ a person's hands (as in record.js)
  const mouse = { x: W * 0.55, y: H * 0.6 };
  const track = () => timeline.mouse.push({ t: now(), x: mouse.x, y: mouse.y });
  const ease = (u) => (u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2);
  const tick = () => new Promise((r) => setTimeout(r, 8));
  const over = async (ms, fn) => {
    if (QUICK || ms <= 0) { await fn(1); return; }
    const t0 = Date.now();
    for (;;) {
      const u = Math.min(1, (Date.now() - t0) / ms);
      await fn(u);
      if (u >= 1) break;
      await tick();
    }
  };
  const moveTo = async (x, y, ms) => {
    const from = { x: mouse.x, y: mouse.y };
    const dist = Math.hypot(x - from.x, y - from.y);
    const bend = Math.min(36, dist * 0.07);
    const nx = dist ? -(y - from.y) / dist : 0;
    const ny = dist ? (x - from.x) / dist : 0;
    await over(ms == null ? Math.min(720, 200 + dist * 0.75) : ms, async (raw) => {
      const u = ease(raw);
      const arc = Math.sin(Math.PI * u) * bend;
      mouse.x = from.x + (x - from.x) * u + nx * arc;
      mouse.y = from.y + (y - from.y) * u + ny * arc;
      await page.mouse.move(mouse.x, mouse.y);
      track();
    });
  };
  const clickAt = async (x, y, opts = {}) => {
    await moveTo(x, y, opts.ms);
    await sleep(110);
    timeline.clicks.push({ t: now(), x, y });
    await page.mouse.down();
    await sleep(70);
    await page.mouse.up();
    track();
    await sleep(opts.after == null ? 300 : opts.after);
  };
  const centre = async (target) => {
    const loc = typeof target === "string" ? page.locator(target).first() : target;
    await loc.waitFor({ state: "visible", timeout: 30000 });
    const b = await loc.boundingBox();
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  };
  const click = async (target, opts) => {
    const c = await centre(target);
    await clickAt(c.x, c.y, opts);
  };
  const type = async (text, perChar) => {
    for (const ch of text) {
      await page.keyboard.type(ch);
      if (!QUICK) await new Promise((r) => setTimeout(r, perChar == null ? 22 : perChar));
    }
  };
  const drag = async (from, by, ms) => {
    await moveTo(from.x, from.y);
    await sleep(120);
    await page.mouse.down();
    await over(ms, async (raw) => {
      const u = ease(raw);
      mouse.x = from.x + by.x * u;
      mouse.y = from.y + by.y * u;
      await page.mouse.move(mouse.x, mouse.y);
      track();
    });
    await page.mouse.up();
    await sleep(250);
  };
  const viewerBox = () => page.locator("#viewer canvas").boundingBox();
  const rest = async () => {
    const b = await viewerBox();
    await moveTo(b.x + b.width * 0.16, b.y + b.height * 0.86);
  };

  // ------------------------------------------------------------------ the film's notes
  const beat = (name) => { timeline.beats.push({ t: now(), name }); console.log("beat", name); };
  const scene = (name) => { timeline.scenes.push({ t: now(), name }); };
  const faster = async (factor, fn) => {
    const t0 = now();
    const result = await fn();
    timeline.speeds.push({ t0, t1: now(), factor });
    return result;
  };
  const busy = () => page.evaluate(() => document.querySelector("#send").disabled);
  const waitTurn = async () => {
    await page.waitForFunction(() => document.querySelector("#send").disabled, null, { timeout: 15000 }).catch(() => {});
    const until = Date.now() + 240000;
    while (await busy()) {
      if (Date.now() > until) throw new Error("the turn did not finish");
      await new Promise((r) => setTimeout(r, 150));
    }
    await new Promise((r) => setTimeout(r, 1200));
  };
  const toEnd = () => page.evaluate(() => { const t = document.querySelector("#transcript"); t.scrollTop = t.scrollHeight; });
  const modelVersion = () => page.evaluate(() => (window.__viewer ? window.__viewer.objects.map((o) => o.name).join(",") : ""));
  /** Wait until the 3D view shows a different model than `before` (after a command, an undo, a redo). */
  const viewChanged = async (before, ms = 60000) => {
    await page.waitForFunction((b) => window.__viewer && window.__viewer.objects.length &&
      window.__viewer.objects.map((o) => o.name).join(",") !== b, before, { timeout: ms }).catch(() => {});
    await page.waitForTimeout(QUICK ? 300 : 900);
  };
  const ribbon = (label) => page.locator("#ribbon button", { hasText: new RegExp("^\\s*" + label + "\\s*$") }).first();

  /** A point in the 3D view where a click picks a face of the model, among the given model points. */
  const findFace = (points) => page.evaluate((pts) => {
    const v = window.__viewer;
    const m = v.matrices();
    const w = v.canvas.clientWidth;
    const h = v.canvas.clientHeight;
    for (const p of pts) {
      const s = v.project(p, m);
      if (!s) continue;
      const x = Math.round(s[0]);
      const y = Math.round(s[1]);
      if (x < 30 || y < 30 || x > w - 30 || y > h - 30) continue;
      const ok = [[0, 0], [-3, 0], [3, 0], [0, -3], [0, 3]].every(([dx, dy]) => {
        const hit = v.pickTable[v.pickAt(x + dx, y + dy)];
        return hit && hit.kind === "face";
      });
      if (ok) return { x, y };
    }
    return null;
  }, points);

  async function newProject(name, description) {
    await click("#new-project");
    await faster(1.8, async () => {
      await click("#pd-name", { after: 120 });
      await type(name, 30);
      await click("#pd-desc", { after: 120 });
      await type(description, 16);
    });
    await sleep(250);
    await click("#pd-submit");
    await page.waitForFunction(() => !document.querySelector("#project").hidden);
    await sleep(600);
  }

  // ------------------------------------------------------------------ the tour
  await page.goto(base);
  await page.waitForSelector("#new-project");
  await page.evaluate(() => document.querySelector("#cost-bar").style.setProperty("display", "none", "important"));
  await page.mouse.move(mouse.x, mouse.y);
  await page.waitForTimeout(800);
  await cdp.send("Page.startScreencast", { format: "jpeg", quality: 93, everyNthFrame: 1 });
  track();

  // 7: a hand sketch becomes a bracket
  scene("sketch");
  beat("sketch");
  await sleep(600);
  await newProject(script.bracket.project, script.bracket.description);
  const chooser = page.waitForEvent("filechooser");
  await click("#attach", { after: 100 });
  await (await chooser).setFiles(script.bracket.sketch);
  await page.waitForSelector("#attach-tray:not([hidden]) li", { timeout: 20000 });
  await sleep(900);
  beat("sketch-prompt");
  await click("#input");
  await faster(2.2, () => type(script.bracket.prompt));
  await sleep(500);
  await page.keyboard.press("Enter");
  await rest();
  beat("sketch-build");
  await faster(1.6, waitTurn);
  await toEnd();
  timeline.seen.bracket = await page.locator("#transcript").innerText();
  if (!/bracket is ready/.test(timeline.seen.bracket)) throw new Error("the bracket was not built:\n" + timeline.seen.bracket.slice(-600));
  await sleep(600);
  beat("sketch-done");
  let vb = await viewerBox();
  await drag({ x: vb.x + vb.width * 0.5, y: vb.y + vb.height * 0.8 }, { x: -120, y: -10 }, 1600);
  await sleep(900);

  // 8: change it from the Properties panel
  scene("properties");
  beat("properties");
  for (let i = 0; i < 12; i++) { // open the design tree down to the upright
    const upright = page.locator("#design-tree li[role=treeitem] > .tree-row .tlabel", { hasText: /^Upright$/ });
    if (await upright.count() && await upright.first().isVisible()) break;
    const closed = page.locator("#design-tree li[aria-expanded=false] > .tree-row .twisty").first();
    if (!(await closed.count())) break;
    await click(closed, { after: 350 });
  }
  await click(page.locator("#design-tree .tlabel", { hasText: /^Upright$/ }).first(), { after: 600 });
  const height = page.locator("#props-body .pe-value[data-prop='Height']").first();
  await height.waitFor({ state: "visible", timeout: 15000 });
  timeline.seen.upright = await page.locator("#props-body").innerText();
  await sleep(700);
  beat("properties-edit");
  await click(height, { after: 250 });
  await page.locator("#props-body .pe-input").first().fill("");
  await type(String(script.bracket.new_height), 160);
  await sleep(500);
  const before = await modelVersion();
  await page.keyboard.press("Enter");
  await faster(2, () => viewChanged(before));
  await page.waitForFunction(() => !document.querySelector("#props-body .pe-edit.busy"), null, { timeout: 30000 }).catch(() => {});
  timeline.seen.taller = await page.locator("#props-body").innerText();
  await rest();
  await sleep(1800);
  await click("#selection-clear", { after: 300 }).catch(() => {});

  // 9: a STEP file, search and a picked face
  scene("step");
  beat("step");
  await newProject(script.plate.project, script.plate.description);
  if (await page.locator("#files-expand").isVisible()) await click("#files-expand", { after: 400 });
  const upload = page.waitForEvent("filechooser");
  await click("#upload-btn", { after: 100 });
  await (await upload).setFiles(script.plate.file);
  await faster(2, () => page.waitForFunction(() => window.__viewer && window.__viewer.objects.length > 0, null, { timeout: 60000 }));
  await sleep(1200);
  timeline.seen.files = await page.locator("#file-list").innerText();
  if (await page.locator("#files-collapse").isVisible()) await click("#files-collapse", { after: 400 });
  await rest();
  await sleep(600);
  beat("search");
  await page.keyboard.press(process.platform === "darwin" ? "Meta+k" : "Control+k");
  await page.waitForSelector("#search-dialog[open]");
  await sleep(400);
  await type("countersunk", 90);
  await sleep(1400);
  timeline.seen.search = await page.locator("#search-list").innerText();
  await page.keyboard.press("Enter");
  await sleep(1300);
  timeline.seen.starter = await page.locator("#input").inputValue();
  beat("pick-face");
  vb = await viewerBox();
  const top = [];
  for (const [x, y] of [[24, 0], [-24, 0], [0, 24], [0, -24], [20, 12], [-20, -12]]) top.push([x, y, script.plate.thickness]);
  const at = await findFace(top);
  if (!at) throw new Error("the plate's top face is not in view");
  await clickAt(vb.x + at.x, vb.y + at.y, { after: 500 });
  timeline.seen.picked = await page.locator("#selection-chips").innerText();
  await sleep(700);
  beat("holes-prompt");
  await click("#input", { after: 150 });
  await page.keyboard.press(process.platform === "darwin" ? "Meta+a" : "Control+a");
  await sleep(200);
  await faster(2.2, () => type(script.plate.prompt));
  await sleep(500);
  await page.keyboard.press("Enter");
  await rest();
  await faster(1.6, waitTurn);
  await toEnd();
  timeline.seen.plate = await page.locator("#transcript").innerText();
  if (!/countersunk holes/.test(timeline.seen.plate) || !/Done:/.test(timeline.seen.plate)) {
    throw new Error("the holes were not made:\n" + timeline.seen.plate.slice(-600));
  }
  beat("holes-done");
  await sleep(700);
  vb = await viewerBox();
  await drag({ x: vb.x + vb.width * 0.5, y: vb.y + vb.height * 0.82 }, { x: 0, y: -60 }, 1300);
  await sleep(1600);
  await click("#viewer-pane button[data-view='iso']", { after: 500 });

  // 10: undo, redo, history
  scene("history");
  beat("undo");
  let was = await modelVersion();
  await click("#undo", { after: 100 });
  await viewChanged(was, 20000);
  await sleep(1500);
  beat("redo");
  was = await modelVersion();
  await click("#redo", { after: 100 });
  await viewChanged(was, 20000);
  await sleep(1300);
  beat("history-list");
  await click("#history-open", { after: 300 });
  await page.waitForSelector("#history-dialog[open] .hist-item", { timeout: 20000 });
  await sleep(700);
  timeline.seen.history = await page.locator("#history-dialog").innerText();
  const items = page.locator("#history-dialog .hist-item");
  const n = await items.count();
  for (let i = 0; i < Math.min(n, 3); i++) {
    await moveTo(...Object.values(await centre(items.nth(i))).map((v, k) => v + (k ? 0 : -120)), 500);
    await sleep(700);
  }
  await sleep(1200);
  await click(page.locator("#history-dialog button", { hasText: /^Close$/ }).first(), { after: 400 });

  // 11: the model is yours to choose
  scene("models");
  beat("models");
  await click("#open-settings", { after: 400 });
  await page.waitForSelector("#settings-dialog[open]");
  await sleep(1400);
  timeline.seen.profiles = await page.locator("#st-profiles").innerText();
  beat("models-add");
  await click("#st-add", { after: 300 });
  await page.waitForSelector("#st-add-menu:not([hidden])", { timeout: 10000 }).catch(() => {});
  timeline.seen.presets = await page.locator("#st-add-menu").innerText();
  const presets = page.locator("#st-add-menu button");
  const count = await presets.count();
  for (let i = 0; i < count; i += Math.max(1, Math.floor(count / 5))) {
    await moveTo(...Object.values(await centre(presets.nth(i))), 380);
    await sleep(380);
  }
  await sleep(1600);
  await page.keyboard.press("Escape");
  await sleep(300);
  if (await page.locator("#settings-dialog[open]").count()) await click("#st-cancel", { after: 400 });
  beat("end");
  await sleep(1200);
  scene("end");
  track();
  await sleep(300);

  await cdp.send("Page.stopScreencast");
  await Promise.all(writes);
  timeline.end = now();
  fs.writeFileSync(path.join(out, "timeline.json"), JSON.stringify(timeline));
  await browser.close();
}

main().catch(async (err) => {
  console.error(err);
  fs.writeFileSync(path.join(out, "timeline.json"), JSON.stringify(timeline));
  if (failPage) await failPage.screenshot({ path: path.join(out, "failure.png") }).catch(() => {});
  process.exit(1);
});
