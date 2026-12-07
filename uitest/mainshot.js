const puppeteer = require("puppeteer-core"); const fs = require("fs");
const BASE = process.argv[2], PIN = fs.readFileSync(process.env.POS_PIN_FILE, "utf8").trim();
const wait = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  const b = await puppeteer.launch({executablePath: process.env.CHROME_PATH || "/usr/bin/google-chrome", headless: true, args: ["--no-sandbox"]});
  const p = await b.newPage(); await p.setViewport({width: 1180, height: 820});
  await p.goto(BASE, {waitUntil: "networkidle0"});
  for (const d of PIN) await p.click(`#pinPad [data-k="${d}"]`);
  await p.click("#pinGo"); await wait(800);
  await p.goto(BASE + "/?demo=1", {waitUntil: "networkidle0"}); await wait(1200);
  await p.screenshot({path: (process.env.SHOTS || __dirname + "/../docs/screenshots/") + "main-ipad-light.png"});
  await b.close();
})();
