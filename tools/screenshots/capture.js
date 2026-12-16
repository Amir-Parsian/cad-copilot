// Drive the real OpenFillet app in Chromium and take the README screenshots.
//
// Started by make_screenshots.py, which starts the app's engine (FreeCAD running `openfillet serve`, as the
// desktop app does) and the scripted demo model first. Usage: node capture.js URL OUT_DIR PROMPT1 PROMPT2
//
// Writes full-resolution PNGs (deviceScaleFactor 2) and the animation's frames (1x) to OUT_DIR,
// plus capture.json with what it saw (the selection, the properties shown, the files the copilot made).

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

const [base, out, prompt1, prompt2] = process.argv.slice(2);
const VIEWPORT = { width: 1440, height: 900 };
const report = { viewport: VIEWPORT, shots: [], frames: [], boxes: {} };

// Keep the 3D view's instance reachable (app.js keeps it in a closure) to find where edges and faces are
// on screen. The clicks themselves are real mouse clicks.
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

async function main() {
  const { chromium } = loadPlaywright();
  const browser = await chromium.launch({
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--font-render-hinting=none"],
  });
  const context = await browser.newContext({ viewport: VIEWPORT, deviceScaleFactor: 2, colorScheme: "light" });
  await context.addInitScript(hookViewer);
  const page = await context.newPage();
  failPage = page;
  page.on("pageerror", (e) => console.error("page error:", e.message));

  const shot = async (name, opts = {}) => {
    await page.waitForTimeout(opts.settle == null ? 600 : opts.settle);
    const file = path.join(out, name + ".png");
    await page.screenshot(Object.assign({ path: file }, opts.clip ? { clip: opts.clip } : {}));
    report.shots.push(name);
    console.log("shot", name);
  };
  const box = (sel) => page.locator(sel).first().boundingBox();
  let frameNo = 0;
  const frame = async (hold) => {
    const file = path.join(out, "frames", String(frameNo++).padStart(4, "0") + ".png");
    await page.screenshot({ path: file, scale: "css" });
    report.frames.push({ file: path.basename(file), hold: hold || 0 });
  };
  const busy = () => page.evaluate(() => document.querySelector("#send").disabled);
  const waitIdle = async (record) => {
    await page.waitForFunction(() => document.querySelector("#send").disabled, null, { timeout: 15000 }).catch(() => {});
    const until = Date.now() + 240000;
    while (await busy()) {
      if (Date.now() > until) throw new Error("the turn did not finish");
      if (record) await frame(); else await page.waitForTimeout(250);
    }
    await page.waitForTimeout(1500); // the 3D view reloads the changed model
  };
  // the files panel: hidden at first in windows narrower than 1800 px, shown again with its own button
  const setFiles = async (open) => {
    const button = open ? "#files-expand" : "#files-collapse";
    if (await page.locator(button).isVisible()) await page.click(button);
    await page.waitForTimeout(400);
  };
  const typeInto = async (text, record) => {
    await page.click("#input");
    const step = record ? 18 : text.length;
    for (let i = 0; i < text.length; i += step) {
      await page.keyboard.type(text.slice(i, i + step));
      if (record) await frame();
    }
  };

  fs.mkdirSync(path.join(out, "frames"), { recursive: true });
  await page.goto(base); // the desktop app's login link: it sets the session cookie and opens the app
  await page.waitForSelector("#new-project");
  // no cost bar in the pictures: the scripted model has no price, so it would read $0
  // (through the style API: the app's Content Security Policy refuses inline style sheets)
  await page.evaluate(() => document.querySelector("#cost-bar").style.setProperty("display", "none", "important"));
  await page.waitForTimeout(800);

  // a project, then the first request, recorded for the animation (with the files pane folded away)
  await page.click("#new-project");
  await page.fill("#pd-name", "Mounting plate");
  await page.fill("#pd-desc", "Aluminium plate for a 40 mm bearing housing");
  await page.click("#pd-submit");
  await page.waitForFunction(() => !document.querySelector("#project").hidden);
  await setFiles(false);
  await page.waitForTimeout(400);
  await frame(900);
  await typeInto(prompt1, true);
  await frame(700);
  await page.keyboard.press("Enter");
  await waitIdle(true);
  await frame(3500);
  report.boxes.animation = await box("#project");
  await shot("app-model");
  await setFiles(true);
  await page.click("#viewer-pane button[data-view='fit']"); // the 3D view is narrower now

  // the drawing
  await typeInto(prompt2, false);
  await page.keyboard.press("Enter");
  await waitIdle(false);
  report.files = await page.locator("#file-list").innerText();
  await shot("app-drawing");

  // pick two edges in the 3D view: the boss's top edge and the bore's
  const viewerBox = await page.locator("#viewer canvas").boundingBox();
  const findPick = (points, kind) => page.evaluate(([pts, want]) => {
    const v = window.__viewer;
    const m = v.matrices().mvp;
    const w = v.canvas.clientWidth;
    const h = v.canvas.clientHeight;
    for (const p of pts) {
      const x = m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12];
      const y = m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13];
      const ww = m[3] * p[0] + m[7] * p[1] + m[11] * p[2] + m[15];
      const sx = (x / ww + 1) / 2 * w;
      const sy = (1 - y / ww) / 2 * h;
      const hit = v.pickTable[v.pickAt(sx, sy)];
      if (!hit || hit.kind !== want.kind) continue;
      if (want.kind === "face" && v.faceInfo(hit.obj.name, `Face${hit.index + 1}`).planar !== want.planar) continue;
      return { x: sx, y: sy, element: `${want.kind === "edge" ? "Edge" : "Face"}${hit.index + 1}` };
    }
    return null;
  }, [points, kind]);
  const circle = (r, z) => {
    const pts = [];
    for (let a = 270; a < 630; a += 10) { // from the front (-y) round
      const t = (a * Math.PI) / 180;
      pts.push([60 + r * Math.cos(t), 40 + r * Math.sin(t), z]);
    }
    return pts;
  };
  const clickAt = async (p, shift) => {
    if (shift) await page.keyboard.down("Shift");
    await page.mouse.click(viewerBox.x + p.x, viewerBox.y + p.y);
    if (shift) await page.keyboard.up("Shift");
    await page.waitForTimeout(400);
  };
  const away = () => page.mouse.move(viewerBox.x + viewerBox.width - 30, viewerBox.y + viewerBox.height - 30);
  const boss = await findPick(circle(20, 25), { kind: "edge" });
  const bore = await findPick(circle(10, 25), { kind: "edge" });
  if (!boss || !bore) throw new Error("could not find the boss's edges on screen");
  await clickAt(boss, false);
  await clickAt(bore, true);
  await away();
  report.edges = [boss.element, bore.element];
  report.selection = await page.locator("#selection-chips").innerText();
  report.edge_properties = await page.locator("#props-body").innerText();
  await page.evaluate(() => { const t = document.querySelector("#transcript"); t.scrollTop = t.scrollHeight; });
  await shot("hero");

  const fillet = page.locator("#ribbon button", { hasText: /^\s*Fillet\s*$/ }).first();
  await fillet.click();
  await page.waitForSelector(".ribbon-pop input");
  await page.fill(".ribbon-pop input", "2");
  await page.mouse.move(viewerBox.x + 10, viewerBox.y + viewerBox.height - 10);
  report.boxes.ribbon = await box("#ribbon");
  report.boxes.popover = await box(".ribbon-pop");
  report.boxes.viewer = await box("#viewer-pane");
  report.boxes.chat = await box("#transcript");
  await shot("ribbon-fillet");
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await page.waitForTimeout(300);

  // the properties of a face: the boss's cylinder
  const face = await findPick(circle(20, 18), { kind: "face", planar: false });
  if (!face) throw new Error("could not find the boss's face on screen");
  await clickAt(face, false);
  await away();
  report.face = face.element;
  report.properties = await page.locator("#props-body").innerText();
  report.boxes.sidebar = await box("aside.sidebar");
  await shot("properties");
  await page.keyboard.press("Escape");

  // search (Ctrl+K, Cmd+K on a Mac)
  await page.keyboard.press(process.platform === "darwin" ? "Meta+k" : "Control+k");
  await page.keyboard.type("countersunk");
  await page.waitForTimeout(400);
  report.boxes.search = await box("#search-dialog");
  await shot("search");
  await page.keyboard.press("Escape");

  fs.writeFileSync(path.join(out, "capture.json"), JSON.stringify(report, null, 2));
  await browser.close();
}

let failPage = null;
main().catch(async (err) => {
  console.error(err);
  if (failPage) await failPage.screenshot({ path: path.join(out, "failure.png") }).catch(() => {});
  process.exit(1);
});
