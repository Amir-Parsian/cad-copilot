// Renders an animated HTML card to JPEG frames, stepping its CSS animations frame by frame (so the
// result is smooth however slow the machine is).
//
//   node demo/cards.js <card.html> <out dir> <seconds> [fps]

const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const [html, outDir, seconds, fpsArg] = process.argv.slice(2);
const fps = Number(fpsArg || 30);

(async () => {
  fs.mkdirSync(outDir, { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  await page.goto("file://" + path.resolve(html));
  await page.evaluate(() => document.fonts.ready);
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.getAnimations().forEach((a) => a.pause()));
  const frames = Math.round(Number(seconds) * fps);
  for (let i = 0; i < frames; i++) {
    await page.evaluate((ms) => document.getAnimations().forEach((a) => { a.currentTime = ms; }), (i / fps) * 1000);
    await page.screenshot({ path: path.join(outDir, `${String(i).padStart(5, "0")}.jpg`), type: "jpeg", quality: 95 });
  }
  await browser.close();
  console.log(`${frames} frames of ${html}`);
})().catch((e) => { console.error(e); process.exit(1); });
