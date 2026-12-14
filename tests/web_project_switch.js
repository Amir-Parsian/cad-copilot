// Switching projects while the copilot works, in the real page (headless Chromium, Playwright).
// Run by tests/test_web_project_switch.py:  node web_project_switch.js <base url> <project A> <project B>
// The model's reply to "say <word>" streams "[<word> part 1]", then waits until this script prints
// "release <word>", then streams "[<word> part 2, the end]".
const { chromium } = require("playwright");

const [base, A, B] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;

function check(ok, what) {
  console.log(`${ok ? "ok  " : "FAIL"} ${what}`);
  if (!ok) failures++;
}

(async () => {
  let browser;
  try {
    browser = await chromium.launch();
  } catch (err) {
    console.log(`Chromium cannot start here: ${String(err.message).split("\n")[0]}`);
    process.exit(77);
  }
  const page = await browser.newPage();
  page.on("pageerror", (e) => { console.log(`page error: ${e.message}`); failures++; });

  const transcript = () => page.$eval("#transcript", (t) => t.textContent);
  const shown = () => page.$eval("#p-name", (e) => e.textContent);
  const waitText = (text) => page.waitForFunction((t) => document.querySelector("#transcript").textContent.includes(t),
    text, { timeout: 10000 });
  const open = async (pid, name) => {
    await page.click(`#project-list a[href="#/p/${pid}"]`);
    if (name) await page.waitForFunction((n) => document.querySelector("#p-name").textContent === n, name);
  };
  const say = async (word) => {
    await page.fill("#input", `say ${word}`);
    await page.click("#send");
  };
  const release = (word) => console.log(`release ${word}`);
  // the server is done with project ``pid``'s turn, and the page had the time to show what it would
  const settled = async (pid) => {
    for (let i = 0; i < 200; i++) {
      const p = await page.evaluate(async (url) => (await fetch(url)).json(), `${base}/api/projects/${pid}`);
      if (!p.turn) break;
      await sleep(50);
    }
    await sleep(500);
  };

  await page.goto(`${base}/#/p/${A}`);
  await page.waitForFunction(() => document.querySelector("#p-name").textContent === "Alpha");

  // 1. switch to B while A's reply streams; A finishes while B is shown
  await say("one");
  await waitText("[one part 1]");
  await open(B, "Beta");
  release("one");
  await settled(A);
  check(!(await transcript()).includes("one part"), "1: B does not show A's reply");
  check(await page.$eval("#send", (b) => !b.disabled), "1: B's Send button works");
  await open(A, "Alpha");
  await waitText("[one part 2, the end]");
  check(true, "1: back in A, its whole reply is there");

  // 2. switch to B while the request that starts A's turn is still on its way
  await page.route("**/chat", async (route) => { await sleep(700); await route.continue(); });
  await say("two");
  await open(B, "Beta");
  await sleep(1200);  // the request has been answered, and the reply has begun
  release("two");
  await settled(A);
  await page.unroute("**/chat");
  check(!(await transcript()).includes("two part"), "2: B does not show A's reply");
  check(await page.$eval("#send", (b) => !b.disabled), "2: B's Send button works");
  check((await page.$eval("#input", (i) => i.value)) === "", "2: the message sent in A is not left in B's box");
  await open(A, "Alpha");
  await waitText("[two part 2, the end]");
  check(true, "2: back in A, its whole reply is there");

  // 3. back to A while it still works: the reply goes on streaming there, and B stays clean
  await say("three");
  await waitText("[three part 1]");
  await open(B, "Beta");
  await sleep(300);
  await open(A, "Alpha");
  await waitText("[three part 1]");
  release("three");
  await waitText("[three part 2, the end]");
  check(true, "3: back in A while it works, its reply streams on");
  await settled(A);
  await open(B, "Beta");
  await sleep(300);
  check(!(await transcript()).includes("three part"), "3: B does not show A's reply");

  // 4. A -> B -> A quickly while A works, with B slower to load than A: A stays shown, alone
  await open(A, "Alpha");
  await say("four");
  await waitText("[four part 1]");
  await page.route(`**/api/projects/${B}`, async (route) => { await sleep(1000); await route.continue(); });
  await open(B);
  await sleep(100);
  await open(A);
  await sleep(1500);  // B's late answer has come
  release("four");
  await waitText("[four part 2, the end]");
  await settled(A);
  check((await shown()) === "Alpha", "4: the project clicked last (A) is shown");
  check((await page.evaluate(() => location.hash)) === `#/p/${A}`, "4: the address names A");
  await page.unroute(`**/api/projects/${B}`);
  await open(B, "Beta");
  await sleep(300);
  check(!(await transcript()).includes("four part"), "4: B does not show A's reply");

  // 5. B's conversation is B's: a reply in B, then A, then B again
  await say("five");
  await waitText("[five part 1]");
  release("five");
  await waitText("[five part 2, the end]");
  await settled(B);
  await open(A, "Alpha");
  const inA = await transcript();
  check(!inA.includes("five part") && inA.includes("[four part 2, the end]"), "5: A shows its own replies only");
  await open(B, "Beta");
  const inB = await transcript();
  check(inB.includes("[five part 2, the end]") && !/(one|two|three|four) part/.test(inB), "5: B shows its own reply only");

  await browser.close();
  console.log(failures ? `${failures} FAILED` : "ALL PASSED");
  process.exit(failures ? 1 : 0);
})().catch((err) => {
  console.log(`error: ${err.stack || err}`);
  process.exit(1);
});
