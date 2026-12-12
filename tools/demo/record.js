// Record the showcase demo: drive the real CAD Copilot app in Chromium the way a person would and keep
// what the window shows.
//
// Started by make_demo.py, which starts the scripted demo model and the app's engine (FreeCAD running
// `cad-copilot serve`, as the desktop app does) first. Usage: node record.js URL OUT_DIR SCRIPT.json
//
// Writes OUT_DIR/frames/*.jpg (the browser's own screencast: a frame whenever the window changes) and
// OUT_DIR/timeline.json: when each frame was shown, where the mouse was, the clicks, the captions, the
// stretches to play faster, and what the page said along the way (make_demo.py checks those).
// The mouse pointer is not in the frames (a headless browser draws none); make_demo.py draws it from the
// recorded positions. Every click and key press here is a real one on the page.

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
const QUICK = Boolean(script.quick); // a rehearsal: no pauses, to check that every step still works

const timeline = { window: script.window, frames: [], mouse: [], clicks: [], captions: [], speeds: [], scenes: [], seen: {} };
const now = () => Date.now() / 1000;
const sleep = (ms) => new Promise((r) => setTimeout(r, QUICK ? Math.min(ms, 60) : ms));

// Keep the 3D view's instance reachable (app.js keeps it in a closure) to find where an edge is on
// screen. The clicks themselves are real mouse clicks.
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
  // the window's own scale factor (not an emulated one): the screencast then has the window's real pixels
  const browser = await chromium.launch({
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--font-render-hinting=none",
      `--force-device-scale-factor=${SCALE}`, `--window-size=${W},${H}`, "--hide-scrollbars"],
  });
  const context = await browser.newContext({ viewport: null, colorScheme: "light", acceptDownloads: true });
  await context.addInitScript(hookViewer);
  const page = await context.newPage();
  failPage = page;
  page.on("pageerror", (e) => console.error("page error:", e.message));

  // ------------------------------------------------------------------ the recording
  const cdp = await context.newCDPSession(page);
  let frameNo = 0;
  const writes = [];
  cdp.on("Page.screencastFrame", (f) => {
    const file = String(frameNo++).padStart(6, "0") + ".jpg";
    timeline.frames.push({ t: f.metadata.timestamp, file });
    writes.push(fs.promises.writeFile(path.join(out, "frames", file), Buffer.from(f.data, "base64")));
    cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }).catch(() => {});
  });

  // ------------------------------------------------------------------ a person's hands
  const mouse = { x: W * 0.55, y: H * 0.6 };
  const track = () => timeline.mouse.push({ t: now(), x: mouse.x, y: mouse.y });
  const ease = (u) => (u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2);
  const tick = () => new Promise((r) => setTimeout(r, 8));
  /** Run fn(u) with u going from 0 to 1 over ms of real time (however long each step takes). */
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
  /** Move the pointer there along a slightly curved path, as a hand does. */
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
    if (opts.shift) await page.keyboard.down("Shift");
    timeline.clicks.push({ t: now(), x, y });
    await page.mouse.down();
    await sleep(70);
    await page.mouse.up();
    if (opts.shift) await page.keyboard.up("Shift");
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
  /** Drag (orbit the 3D view, move a slider) slowly enough to watch; the button stays down if hold is set. */
  const drag = async (from, by, ms, hold) => {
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
    if (hold) return;
    await page.mouse.up();
    await sleep(250);
  };
  /** Rest the pointer on an empty corner of the 3D view, so nothing is highlighted under it. */
  const rest = async () => {
    const b = await page.locator("#viewer canvas").boundingBox();
    await moveTo(b.x + b.width * 0.16, b.y + b.height * 0.86);
  };

  // ------------------------------------------------------------------ the film's notes
  const caption = (step, text) => timeline.captions.push({ t: now(), step, text });
  const scene = (name) => { timeline.scenes.push({ t: now(), name }); console.log("scene", name); };
  /** What happens in fn plays `factor` times faster in the film (waiting for FreeCAD, long typing). */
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
    await new Promise((r) => setTimeout(r, 1200)); // the 3D view reloads the changed model
  };
  const viewerBox = () => page.locator("#viewer canvas").boundingBox();
  const settle = async () => { await page.waitForTimeout(QUICK ? 250 : 450); };

  /** Where one of the model's edges can be clicked now: a point of it on screen whose surroundings pick that
   * edge too, so a click a pixel off still does. null when the edge is hidden from here. */
  const findEdge = (object, edge) => page.evaluate(([name, element]) => {
    const v = window.__viewer;
    const o = v.objects.find((x) => x.name === name);
    if (!o) return null;
    const index = Number(element.replace("Edge", "")) - 1;
    const pts = v.edgePoints(o, index);
    const m = v.matrices();
    const w = v.canvas.clientWidth;
    const h = v.canvas.clientHeight;
    const is = (x, y) => {
      const hit = v.pickTable[v.pickAt(x, y)];
      return Boolean(hit && hit.kind === "edge" && hit.obj.name === name && hit.index === index);
    };
    const good = [];
    for (let i = 0; i + 1 < pts.length; i++) {
      for (let k = 1; k < 8; k++) { // along the segment
        const p = [0, 1, 2].map((a) => pts[i][a] + (pts[i + 1][a] - pts[i][a]) * k / 8);
        const s = v.project(p, m);
        if (!s) continue;
        const x = Math.round(s[0]);
        const y = Math.round(s[1]);
        if (x < 30 || y < 30 || x > w - 30 || y > h - 30) continue;
        if (is(x, y) && is(x - 2, y) && is(x + 2, y) && is(x, y - 2) && is(x, y + 2)) good.push({ x, y });
      }
    }
    return good.length ? good[Math.floor(good.length / 2)] : null;
  }, [object, edge]);
  const pickEdge = async (object, edge, shift) => {
    await settle();
    const at = await findEdge(object, edge);
    if (!at) return false;
    const vb = await viewerBox();
    await clickAt(vb.x + at.x, vb.y + at.y, { shift });
    return true;
  };
  const ribbon = (label) => page.locator("#ribbon button", { hasText: new RegExp("^\\s*" + label + "\\s*$") }).first();

  // ------------------------------------------------------------------ the demo
  await page.goto(base); // the desktop app's login link: it sets the session cookie and opens the app
  await page.waitForSelector("#new-project");
  // no cost bar in the film: the scripted model has no price, so it would read $0
  // (through the style API: the app's Content Security Policy refuses inline style sheets)
  await page.evaluate(() => document.querySelector("#cost-bar").style.setProperty("display", "none", "important"));
  await page.mouse.move(mouse.x, mouse.y);
  await page.waitForTimeout(800);
  await cdp.send("Page.startScreencast", { format: "jpeg", quality: 93, everyNthFrame: 1 });
  track();

  // a new project
  scene("project");
  caption(0, "Open the app and start a project. FreeCAD runs unseen in the background.");
  await sleep(1100);
  await click("#new-project");
  await faster(1.6, async () => {
    await click("#pd-name", { after: 120 });
    await type(script.project, 30);
    await click("#pd-desc", { after: 120 });
    await type(script.description, 16);
  });
  await sleep(250);
  await click("#pd-submit");
  await page.waitForFunction(() => !document.querySelector("#project").hidden);
  await sleep(600);

  // 1: describe the part
  scene("build");
  caption(1, "Describe the part in plain words.");
  const [build, resize, drawing] = script.prompts;
  const toEnd = () => page.evaluate(() => { const t = document.querySelector("#transcript"); t.scrollTop = t.scrollHeight; });
  await click("#input");
  await faster(3, () => type(build));
  await sleep(450);
  caption(1, "The copilot builds it with FreeCAD tools. Every step is real geometry and one undo step.");
  await page.keyboard.press("Enter");
  await rest();
  await faster(1.5, waitTurn);
  await toEnd();
  timeline.seen.built = await page.locator("#transcript").innerText();
  await sleep(1300);
  let vb = await viewerBox();
  await drag({ x: vb.x + vb.width * 0.5, y: vb.y + vb.height * 0.78 }, { x: -70, y: -14 }, 1300);
  await sleep(500);
  await click("#viewer-pane button[data-view='iso']", { after: 500 });

  // 2: change it
  scene("resize");
  caption(2, "Change your mind. The model is parametric, so it is changed in place.");
  await click("#input");
  await faster(2.5, () => type(resize));
  await sleep(400);
  await page.keyboard.press("Enter");
  await rest();
  await faster(1.3, waitTurn);
  await toEnd();
  timeline.seen.resized = await page.locator("#transcript").innerText();
  if (!/still valid/.test(timeline.seen.resized)) throw new Error("the scripted model lost its place:\n" + timeline.seen.resized.slice(-500));
  await sleep(1300);

  // 3: check it for milling, without the copilot
  scene("check");
  caption(3, "Check it for CNC milling from the ribbon. No model call, no tokens.");
  await click("#design-tree .tlabel");
  await sleep(350);
  await click(ribbon("Machinability"));
  await page.waitForSelector(".ribbon-pop button[type=submit]");
  await sleep(600);
  await click(".ribbon-pop button[type=submit]", { after: 100 });
  await faster(3, () => page.waitForSelector(".dfm-panel .dfm-issue", { timeout: 120000 }));
  await sleep(400);
  await click(".dfm-panel .dfm-issue");
  timeline.seen.check = await page.locator(".dfm-panel").innerText();
  const shown = (/Shown in orange: ([^\n]+)/.exec(timeline.seen.check) || [])[1] || "";
  const edges = shown.split(/,\s*/).filter((e) => /^Edge\d+$/.test(e));
  if (edges.length !== 2) throw new Error("expected the check to show two sharp corner edges, got: " + shown);
  const object = await page.evaluate(() => window.__viewer.objects[0].name);
  await click("#selection-clear", { after: 200 });
  caption(3, "It finds two sharp inside corners an end mill cannot cut, and shows them on the part.");
  await rest();
  await sleep(2600);

  // 4: fix it by hand: pick the two edges, fillet them (with the results put away, the 3D view is large again)
  scene("fix");
  caption(4, "Fix it yourself: pick the two edges in the 3D view and fillet them.");
  await click(".dfm-panel .dfm-head .icon-btn", { after: 500 });
  const first = (await findEdge(object, edges[0])) ? 0 : 1;
  if (!(await pickEdge(object, edges[first], false))) throw new Error("neither corner edge can be seen from here");
  // the other corner is behind the housing: orbit until it shows
  let found = false;
  for (let turn = 0; turn < 6 && !found; turn++) {
    vb = await viewerBox();
    await drag({ x: vb.x + vb.width * 0.5, y: vb.y + vb.height * 0.86 }, { x: (first === 0 ? 1 : -1) * (turn ? 40 : 135), y: 0 }, turn ? 400 : 1100);
    await settle();
    found = Boolean(await findEdge(object, edges[1 - first]));
  }
  if (!found || !(await pickEdge(object, edges[1 - first], true))) throw new Error("the second corner edge did not come into view");
  timeline.seen.picked = await page.locator("#selection-chips").innerText();
  await sleep(350);
  await click(ribbon("Fillet"));
  await page.waitForSelector(".ribbon-pop input");
  await sleep(250);
  await page.locator(".ribbon-pop input").first().fill("");
  await type(String(script.corner_radius), 120);
  await sleep(450);
  await click(".ribbon-pop button[type=submit]", { after: 100 });
  await faster(2.5, async () => {
    await page.waitForFunction((n) => window.__viewer.objects.some((o) => o.name !== n), object, { timeout: 60000 });
    await page.waitForTimeout(700);
  });
  await rest();
  await sleep(900);
  caption(4, "Run the check again: ready to mill.");
  await click("#design-tree .tlabel");
  await sleep(250);
  await click(ribbon("Machinability"));
  await page.waitForSelector(".ribbon-pop button[type=submit]");
  await sleep(250);
  await click(".ribbon-pop button[type=submit]", { after: 100 });
  await faster(3, async () => {
    await page.waitForFunction(() => {
      const p = document.querySelector(".dfm-panel");
      return p && !p.querySelector(".dfm-stale") && p.querySelector(".dfm-verdict") && !document.querySelector(".ribbon-pop");
    }, null, { timeout: 120000 });
    await page.waitForTimeout(300);
  });
  timeline.seen.recheck = await page.locator(".dfm-panel").innerText();
  await moveTo(...Object.values(await centre(".dfm-panel .dfm-verdict")).map((v, i) => v + (i ? 26 : -40)));
  await sleep(2000);
  await click(".dfm-panel .dfm-head .icon-btn", { after: 250 });
  await click("#selection-clear", { after: 250 });
  await click("#viewer-pane button[data-view='iso']", { after: 500 });

  // 5: the drawing
  scene("drawing");
  caption(5, "Ask for the drawing.");
  await click("#input");
  await faster(2.5, () => type(drawing));
  await sleep(400);
  await page.keyboard.press("Enter");
  await faster(1.5, waitTurn);
  await toEnd();
  timeline.seen.drawing = await page.locator("#transcript").innerText();
  await sleep(700);
  caption(5, "An A3 sheet with views, a section through the bore, dimensions and hole callouts, as PDF and SVG.");
  if (await page.locator("#files-expand").isVisible()) await click("#files-expand", { after: 450 });
  timeline.seen.files = await page.locator("#file-list").innerText();
  await click(page.locator("#file-list button[title='Preview']").first(), { after: 200 });
  await page.waitForFunction(() => { const i = document.querySelector("#preview-img"); return i.complete && i.naturalWidth > 0; });
  const sheet = await page.locator(".preview-body").boundingBox();
  await moveTo(sheet.x + sheet.width * 0.62, sheet.y + sheet.height * 0.55);
  await sleep(1900);
  const more = await page.evaluate(() => { const b = document.querySelector(".preview-body"); return b.scrollHeight - b.clientHeight; });
  await over(1100, async (u) => { // down to the notes and the title block
    await page.evaluate((y) => { document.querySelector(".preview-body").scrollTop = y; }, more * ease(u));
  });
  await sleep(1900);
  await click("#preview-close", { after: 350 });
  if (await page.locator("#files-collapse").isVisible()) await click("#files-collapse", { after: 450 });

  // 6: it is real CAD: cut it open, turn it, take the STEP file
  scene("section");
  caption(6, "It is real CAD: cut it open with a section plane, turn it around...");
  await click("#section-btn", { after: 600 });
  const slider = await page.locator(".section-panel .vp-range").boundingBox();
  const sy = slider.y + slider.height / 2;
  await drag({ x: slider.x + slider.width * 0.5, y: sy }, { x: -slider.width * 0.2, y: 0 }, 750, true);
  for (const u of [0.63, 0.5]) { // the plane sweeps through the housing and back to the middle of the bore
    await moveTo(slider.x + slider.width * u, sy, 750);
  }
  await page.mouse.up();
  await sleep(350);
  vb = await viewerBox();
  await drag({ x: vb.x + vb.width * 0.5, y: vb.y + vb.height * 0.84 }, { x: 95, y: -22 }, 2200);
  await rest();
  await sleep(900);
  timeline.seen.section = await page.evaluate(() => window.__viewer.tools().section);
  caption(6, "...and download it as STEP for any other CAD program.");
  const download = page.waitForEvent("download", { timeout: 60000 });
  await click("#download-btn", { after: 200 });
  const file = await download;
  timeline.seen.download = file.suggestedFilename();
  await file.saveAs(path.join(out, file.suggestedFilename()));
  await sleep(1500);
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
