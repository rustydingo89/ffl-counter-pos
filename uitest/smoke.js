// UI smoke test in a headless iPad-size browser: PIN login, reader error -> keyed fallback, auth-only gun sale,
// held tab, checklist, release (capture), receipts, lock, dark mode, EOD.
// Usage: POS_PIN_FILE=... node smoke.js [baseUrl]
const puppeteer = require("puppeteer-core");
const fs = require("fs");
const BASE = process.argv[2] || "http://127.0.0.1:8795";
const PIN = fs.readFileSync(process.env.POS_PIN_FILE, "utf8").trim();
const SHOTS = process.env.SHOTS || __dirname + "/../docs/screenshots/";
const wait = ms => new Promise(r => setTimeout(r, ms));
const ok = (c, m) => { if (!c) throw new Error(m); };
(async () => {
  const b = await puppeteer.launch({executablePath: process.env.CHROME_PATH || "/usr/bin/google-chrome", headless: true, args: ["--no-sandbox"]});
  const p = await b.newPage();
  await p.setViewport({width: 1180, height: 820});
  const errors = [];
  p.on("pageerror", e => errors.push(e.message));
  p.on("dialog", d => d.accept());
  await p.goto(BASE, {waitUntil: "networkidle0"});
  // --- login
  ok(await p.$eval("#login", e => !e.classList.contains("hidden")), "login screen should show first");
  ok(await p.$eval("#login", e => /Not legal or compliance advice/.test(e.textContent)), "login must show the disclaimer");
  ok((await p.title()).includes("Example Firearms"), "title should use the configured shop name");
  await p.screenshot({path: SHOTS + "login.png"});
  for (const d of "000000") await p.click(`#pinPad [data-k="${d}"]`);
  await p.click("#pinGo"); await wait(500);
  ok(await p.$eval("#loginErr", e => /Wrong PIN/.test(e.textContent)), "wrong PIN should be rejected");
  for (const d of PIN) await p.click(`#pinPad [data-k="${d}"]`);
  await p.click("#pinGo"); await wait(900);
  ok(await p.$eval("#login", e => e.classList.contains("hidden")), "login should close");
  ok(await p.$eval("#testBadge", e => !e.classList.contains("hidden")), "TEST MODE badge must show");
  // --- scan + gun
  await p.type("#q", "000000200010"); await p.keyboard.press("Enter"); await wait(500);
  ok((await p.$$eval("#lines li", l => l.map(x => x.textContent).join(" "))).includes("1 × $16.99"), "UPC scan adds exactly 1");
  await p.$eval("#q", e => e.value = "Revolver"); await p.click("#searchForm button"); await wait(300);
  await p.click(".card"); await wait(500);
  // --- card: reader error -> keyed fallback; gun sale => auth only
  await p.click("#cardBtn"); await wait(200);
  ok(await p.$eval("#modalBody", e => /AUTHORIZE only/.test(e.textContent)), "modal should say AUTHORIZE only for a gun sale");
  await p.click('[data-r="reader_error"]'); await wait(400);
  ok(await p.$eval("#keyedBox", e => e.open), "keyed fallback should open after reader error");
  ok(!(await p.$eval("#modalBody", e => e.textContent)).includes("${"), "unrendered template in modal");
  await p.screenshot({path: SHOTS + "card-modal.png"});
  await p.click('[data-e="card_keyed"][data-r="approve"]'); await wait(600);
  ok(await p.$eval("#saleStatus", e => e.textContent) === "held", "sale should be held");
  ok((await p.$eval("#tenderList", e => e.textContent)).includes("AUTH only"), "tender list should show AUTH only");
  // --- held tab
  await p.click('[data-view="held"]'); await wait(500);
  ok(await p.$eval("#authPanel", e => /none/.test(e.textContent)), "fresh auth: panel says none expiring");
  await p.click('[data-view="register"]'); await wait(200);
  // --- checklist + release
  await p.click('[data-act="gate"]'); await wait(300);
  for (const k of ["form_4473_done", "id_verified", "age_ok"]) await p.click(`input[data-k="${k}"]`);
  await p.$eval('input[data-k="check_initiated_date"]', (e, v) => e.value = v, new Date().toLocaleDateString("en-CA"));
  await p.type('input[data-k="transaction_number"]', "TESTCONF1");
  await p.select('select[data-k="result"]', "proceed");
  await p.type('input[data-k="approval_number"]', "TESTAPP1");
  ok(await p.$eval("#modalBody", e => /Not legal or compliance advice/.test(e.textContent)), "checklist must show the disclaimer");
  ok(await p.$eval("#modalBody", e => /WI DOJ Handgun Hotline/.test(e.textContent)), "checklist should name the state check from config");
  await wait(3000); await p.screenshot({path: SHOTS + "gate-checklist.png"});
  await p.click("#gSave"); await wait(600);
  ok(await p.$eval("#completeBtn", e => !e.disabled && /charge card/.test(e.textContent)), "release button should say charge card, got: " + await p.$eval("#completeBtn", e => e.textContent + e.disabled + document.querySelector("#toast").textContent));
  await p.click("#completeBtn"); await wait(600);
  ok(await p.$eval("#saleStatus", e => e.textContent) === "completed", "sale should complete");
  ok((await p.$eval("#tenderList", e => e.textContent)).includes("APPROVED"), "card should be captured on release");
  await p.click('[data-ch="email"]'); await wait(300);
  await p.click("#modalClose");
  // --- lock / unlock
  await p.click("#lockBtn"); await wait(400);
  ok(await p.$eval("#login", e => !e.classList.contains("hidden")), "lock shows PIN screen");
  const r = await p.evaluate(() => fetch("/api/products", {credentials: "same-origin"}).then(x => x.status));
  ok(r === 401, "API must refuse after lock, got " + r);
  for (const d of PIN) await p.click(`#pinPad [data-k="${d}"]`);
  await p.click("#pinGo"); await wait(800);
  // --- dark + EOD
  await p.click("#darkToggle"); await wait(100);
  await p.click('[data-view="eod"]'); await wait(600);
  await wait(3300); await p.screenshot({path: SHOTS + "eod-dark.png"});
  await p.click("#darkToggle");
  ok(!errors.length, "page errors: " + errors.join("; "));
  console.log("UI smoke OK");
  await b.close();
})().catch(e => { console.error("UI smoke FAILED:", e.message); process.exit(1); });
