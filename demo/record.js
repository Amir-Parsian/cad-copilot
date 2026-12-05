// Records the demo: drives the CAD Copilot app in Chromium and captures the page as JPEG frames
// (Chrome DevTools screencast), with a visible cursor and chapter labels drawn into the page.
//
//   node demo/record.js <app login url> <out dir> <narration durations.json>
//
// Writes <out dir>/frames/*.jpg, frames.json ([{file, t}]) and marks.json ([{scene, t}]); times are
// seconds since the epoch. Each scene lasts at least as long as its narration (plus a little air).

const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const [url, outDir, durationsFile] = process.argv.slice(2);
const durations = durationsFile ? JSON.parse(fs.readFileSync(durationsFile, "utf8")) : {};
const AIR = 0.8; // seconds after the narration before the next scene starts
// The page is laid out at 1600 x 900 and drawn 1.2 times larger: 1920 x 1080 frames. Emulating the
// scale alone gives screencast frames at layout size; the browser flag makes them full size.
const W = 1600, H = 900, SCALE = 1.2;

const PROMPTS = {
  build: "Make an enclosure 90 × 60 × 35 mm with 2.5 mm walls, open at the top, with 5 mm fillets on the vertical corners.",
  standoffs: "Add four PCB standoffs, Ø7 mm and 8 mm tall, 12 mm in from each corner, each with an M2.5 tapped hole 6 mm deep.",
  selection: "Add a 12 mm hole in the middle of this face for a cable gland.",
  mass: "Make it in ABS. How much does it weigh, and where is the centre of mass?",
  drawing: "Make an A3 drawing with front, top, right and iso views, with dimensions and hole callouts. Export it as PDF and SVG.",
  export: "Export a STEP for the machine shop, an STL for 3D printing, and a DXF of the top rim for a laser-cut gasket.",
};

const CHAPTERS = {
  tour: "Your projects, the chat and a live 3D view",
  build: "1 · Build a part from a sentence",
  standoffs: "2 · Standard holes from ISO tables",
  selection: "3 · Point at faces in the 3D view",
  mass: "4 · Materials, mass and inertia",
  drawing: "5 · Dimensioned engineering drawings",
  export: "6 · Export for manufacturing",
  models: "7 · Your choice of model, cloud or local",
};

// Overlay drawn into the page: a cursor that glides to where the next click happens, and a chapter pill.
const OVERLAY = `
(() => {
  if (window.__demo) return;
  const css = document.createElement("style");
  css.textContent = \`
    /* popovers live in the top layer, so they stay above modal dialogs */
    .demo-layer[popover] { inset: auto; margin: 0; border: 0; padding: 0; background: transparent; overflow: visible; }
    #demo-cursor { position: fixed; left: 0; top: 0; width: 26px; height: 26px;
      pointer-events: none; transition: transform 0.6s cubic-bezier(.4,.1,.2,1); transform: translate(800px, 520px); }
    #demo-cursor svg { filter: drop-shadow(0 2px 3px rgba(0,0,0,.35)); }
    #demo-ring { position: fixed; left: 0; top: 0; pointer-events: none; width: 34px; height: 34px;
      margin: -17px 0 0 -17px !important; border-radius: 50%; border: 3px solid rgba(37,99,235,.85) !important;
      opacity: 0; transform: scale(.4); }
    #demo-ring.go { animation: demo-ring .5s ease-out; }
    @keyframes demo-ring { 0% { opacity: .9; transform: scale(.4); } 100% { opacity: 0; transform: scale(1.6); } }
    #demo-chapter { position: fixed; left: 50%; top: 16px; transform: translate(-50%, -8px);
      pointer-events: none; padding: 9px 20px !important; border-radius: 999px; background: rgba(17,24,39,.9) !important;
      color: #fff; font: 600 17px/1.2 Inter, system-ui, sans-serif; letter-spacing: .01em; white-space: nowrap;
      box-shadow: 0 6px 24px rgba(0,0,0,.25); opacity: 0; transition: opacity .45s, transform .45s; }
    #demo-chapter.on { opacity: 1; transform: translate(-50%, 0); }
  \`;
  document.head.append(css);
  const cursor = document.createElement("div");
  cursor.id = "demo-cursor";
  cursor.innerHTML = '<svg width="26" height="26" viewBox="0 0 26 26"><path d="M3 2 L3 21 L8 16.5 L11.5 24 L14.5 22.6 L11 15.3 L18 15.3 Z" fill="#fff" stroke="#111" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  const ring = document.createElement("div");
  ring.id = "demo-ring";
  const chapter = document.createElement("div");
  chapter.id = "demo-chapter";
  const layers = [chapter, ring, cursor];
  for (const el of layers) { el.className = "demo-layer"; el.popover = "manual"; }
  document.body.append(...layers);
  // the latest top-layer element is drawn on top: show the overlay again whenever a dialog opens
  const raise = () => layers.forEach((el) => { if (el.matches(":popover-open")) el.hidePopover(); el.showPopover(); });
  raise();
  new MutationObserver(() => raise()).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["open"] });
  window.__demo = {
    move(x, y, ms) {
      cursor.style.transitionDuration = ms + "ms";
      cursor.style.transform = "translate(" + (x - 3) + "px," + (y - 2) + "px)";
    },
    press(x, y) {
      ring.style.left = x + "px"; ring.style.top = y + "px";
      ring.classList.remove("go"); void ring.offsetWidth; ring.classList.add("go");
    },
    chapter(text) {
      if (!text) { chapter.classList.remove("on"); return; }
      chapter.classList.remove("on");
      setTimeout(() => { chapter.textContent = text; chapter.classList.add("on"); }, text && chapter.textContent ? 350 : 0);
    },
  };
})();
`;

(async () => {
  fs.mkdirSync(path.join(outDir, "frames"), { recursive: true });
  const browser = await chromium.launch({
    args: ["--ignore-gpu-blocklist", "--enable-unsafe-swiftshader", `--force-device-scale-factor=${SCALE}`],
  });
  // bypassCSP: the app's Content Security Policy would block the overlay's inline styles
  const context = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: SCALE, bypassCSP: true });
  const page = await context.newPage();
  page.on("pageerror", (e) => console.error("page error:", e.message));
  page.on("console", (m) => { if (m.type() === "error") console.error("console:", m.text()); });

  await page.goto(url);
  await page.waitForSelector("#new-project", { state: "visible" });
  await page.evaluate(OVERLAY);
  await page.waitForTimeout(800);

  // ------------------------------------------------------------------ capture
  const frames = [];
  const marks = [];
  const cdp = await context.newCDPSession(page);
  let n = 0;
  cdp.on("Page.screencastFrame", async (f) => {
    const file = `frames/${String(n++).padStart(6, "0")}.jpg`;
    fs.writeFileSync(path.join(outDir, file), Buffer.from(f.data, "base64"));
    frames.push({ file, t: f.metadata.timestamp });
    try { await cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }); } catch (_) { /* closing */ }
  });
  await cdp.send("Page.startScreencast", { format: "jpeg", quality: 92, maxWidth: W * SCALE, maxHeight: H * SCALE });

  // ------------------------------------------------------------------ helpers
  const now = () => Date.now() / 1000;
  const wait = (s) => page.waitForTimeout(Math.max(0, s * 1000));
  let sceneStart = 0;
  let sceneName = "";
  let cursorAt = [800, 520];

  async function scene(name) {
    if (sceneName) await holdScene();
    sceneName = name;
    sceneStart = now();
    marks.push({ scene: name, t: sceneStart });
    console.log(`[${new Date().toISOString().slice(11, 19)}] scene ${name} (narration ${(durations[name] || 0).toFixed(1)} s)`);
    await page.evaluate((t) => window.__demo.chapter(t), CHAPTERS[name] || "");
  }
  async function holdScene() {
    const end = sceneStart + (durations[sceneName] || 0) + AIR;
    await wait(end - now());
  }
  async function moveTo(x, y) {
    const dist = Math.hypot(x - cursorAt[0], y - cursorAt[1]);
    const ms = Math.round(Math.min(900, Math.max(350, dist * 0.9)));
    await page.evaluate(([x, y, ms]) => window.__demo.move(x, y, ms), [x, y, ms]);
    cursorAt = [x, y];
    await page.waitForTimeout(ms + 80);
  }
  async function clickAt(x, y) {
    await moveTo(x, y);
    await page.evaluate(([x, y]) => window.__demo.press(x, y), [x, y]);
    await page.mouse.click(x, y);
    await page.waitForTimeout(250);
  }
  async function click(locator) {
    const box = await locator.boundingBox();
    if (!box) throw new Error("not visible: " + locator);
    await clickAt(box.x + box.width / 2, box.y + box.height / 2);
  }
  async function type(locator, text, delay = 32) {
    await click(locator);
    await page.keyboard.type(text, { delay });
  }
  async function ask(key) {
    await type(page.locator("#input"), PROMPTS[key]);
    await wait(0.4);
    await click(page.locator("#send"));
    await page.waitForFunction(() => document.querySelector("#send").disabled, null, { timeout: 15000 });
    await page.waitForFunction(() => !document.querySelector("#send").disabled, null, { timeout: 600000 });
    await wait(1.2); // the 3D view reloads after the turn
  }
  async function viewButton(name) {
    await click(page.locator(`.vbtn[data-view="${name}"]`));
  }

  // ------------------------------------------------------------------ the demo
  await scene("tour");
  await wait(1.0);
  await click(page.locator("#empty-new:visible, #new-project").first());
  await page.waitForSelector("#project-dialog[open]");
  await type(page.locator("#pd-name"), "Sensor enclosure", 45);
  await type(page.locator("#pd-desc"), "Housing for a small sensor board", 30);
  await wait(0.3);
  await click(page.locator("#pd-submit"));
  await page.waitForSelector("#project:not([hidden])");
  await moveTo(1000, 640);

  await scene("build");
  await ask("build");

  await scene("standoffs");
  await ask("standoffs");
  await viewButton("top");
  await wait(2.2);
  await viewButton("iso");

  await scene("selection");
  await viewButton("front");
  await wait(1.0);
  const vb = await page.locator("#viewer").boundingBox();
  await clickAt(vb.x + vb.width / 2, vb.y + vb.height / 2);
  await page.waitForSelector("#selection:not([hidden])", { timeout: 5000 });
  await wait(0.8);
  await ask("selection");

  await scene("mass");
  await ask("mass");

  await scene("drawing");
  await ask("drawing");
  const svgRow = page.locator("#file-list li.file", { hasText: "enclosure.svg" });
  await click(svgRow.locator('button[title="Preview"]'));
  await page.waitForSelector("#preview-dialog[open]");
  await wait(3.5);
  await moveTo(900, 640);
  await page.evaluate(() => {
    const body = document.querySelector("#preview-dialog .preview-body");
    body.scrollTo({ top: body.scrollHeight, behavior: "smooth" });
  });
  await wait(4.0);
  await click(page.locator("#preview-close"));

  await scene("export");
  await ask("export");
  await click(page.locator("#download-more"));
  await wait(2.5);
  await page.keyboard.press("Escape");
  await moveTo(1000, 600);

  await scene("models");
  await click(page.locator("#open-settings"));
  await page.waitForSelector("#settings-dialog[open]");
  await wait(1.2);
  const anthropic = page.locator("#st-profiles li", { hasText: "Anthropic" }).first();
  if (await anthropic.count()) await click(anthropic);
  await wait(1.8);
  await click(page.locator("#st-add"));
  await wait(3.0);
  await page.keyboard.press("Escape");
  await wait(0.3);
  if (await page.locator("#settings-dialog[open]").count()) await click(page.locator("#st-cancel"));
  await page.evaluate(() => window.__demo.chapter(""));

  await scene("end");
  await wait(1.0);
  marks.push({ scene: "stop", t: now() });

  await cdp.send("Page.stopScreencast");
  await page.waitForTimeout(300);
  fs.writeFileSync(path.join(outDir, "frames.json"), JSON.stringify(frames));
  fs.writeFileSync(path.join(outDir, "marks.json"), JSON.stringify(marks, null, 1));
  await browser.close();
  console.log(`${frames.length} frames`);
})().catch((e) => { console.error(e); process.exit(1); });
