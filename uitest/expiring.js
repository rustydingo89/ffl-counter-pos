// Screenshot of the Held tab with an "Auth expiring" list (db seeded by tools/seed_expiring_demo.py)
const puppeteer = require("puppeteer-core");
const fs = require("fs");
const BASE = process.argv[2], PIN = fs.readFileSync(process.env.POS_PIN_FILE, "utf8").trim();
const SHOTS = process.env.SHOTS || __dirname + "/../docs/screenshots/";
const wait = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  const b = await puppeteer.launch({executablePath: process.env.CHROME_PATH || "/usr/bin/google-chrome", headless: true, args: ["--no-sandbox"]});
  const p = await b.newPage(); await p.setViewport({width: 1180, height: 820});
  p.on("dialog", d => d.accept()); await p.goto(BASE, {waitUntil: "networkidle0"});
  for (const d of PIN) await p.click(`#pinPad [data-k="${d}"]`);
  await p.click("#pinGo"); await wait(900);
  await p.click('[data-view="held"]'); await wait(700);
  const txt = await p.$eval("#authPanel", e => e.textContent);
  if (!/Auth expiring \(2\)/.test(txt) || !/critical/.test(txt) || !/expiring/.test(txt)) throw new Error("panel wrong: " + txt);
  await p.screenshot({path: SHOTS + "held-auth-expiring.png"});
  // void the critical one through the UI
  await p.click("[data-voidauth]"); await wait(700);
  const txt2 = await p.$eval("#authPanel", e => e.textContent);
  if (!/Auth expiring \(1\)/.test(txt2)) throw new Error("void did not remove it: " + txt2);
  console.log("Expiring-list UI OK");
  await b.close();
})().catch(e => { console.error("FAILED:", e.message); process.exit(1); });
