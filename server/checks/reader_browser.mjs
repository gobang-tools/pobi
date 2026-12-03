// Runs against disposable services and the existing pilot. Pass an optional screenshot path.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createRequire} from "node:module";
import {createInterface} from "node:readline";
import {fileURLToPath} from "node:url";
const require = createRequire(new URL("../../finance-documents/package.json", import.meta.url));
const {chromium} = require("playwright-core");
const path = s => fileURLToPath(new URL(s, import.meta.url));
const child = spawn(path("../../.venv/bin/python"), [path("reader_fixture.py")], {stdio:["pipe","pipe","inherit"]});
const lines = createInterface({input:child.stdout});
let browser;
try {
  const first = await lines[Symbol.asyncIterator]().next();
  assert.ok(first.value, "fixture failed to start");
  const config = JSON.parse(first.value);
  async function owner(action, method="GET") {
    const res = await fetch(config.owner + "/v1/repurchase/owner/" + action, {
      method, headers:{Authorization:"Bearer "+config.token, "Content-Type":"application/json"},
      body:method === "POST" ? JSON.stringify({id:config.id}) : undefined,
    });
    assert.equal(res.status, 200);
    return res.json();
  }
  const {url, blog_url} = await owner("reader-link","POST");
  browser = await chromium.launch({headless:true, executablePath:process.env.CHROME_PATH ||
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"});
  const page = await browser.newPage({viewport:{width:412,height:915}});
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  const event = kind => page.waitForResponse(r => r.url()===url+"/events" && r.status()===204 &&
    r.request().postDataJSON().kind===kind);
  await page.goto(blog_url);
  assert.equal((await owner("drafts")).drafts[0].reader.opens, 0);
  const cta = page.getByRole("link", {name:"내 쿠폰으로 계산하기", exact:true});
  assert.equal(new URL(await cta.getAttribute("href"), blog_url).href, url);
  if (process.argv[3]) await page.screenshot({path:process.argv[3], fullPage:true});
  await Promise.all([event("open"),cta.click()]);
  await page.locator('[name="coupon"]').first().fill("1730");
  async function calculate() {
    await Promise.all([event("calculate"),page.locator("#calculator button").click()]);
  }
  await calculate();
  assert.match(await page.locator("#totals").innerText(), /26,070원/);
  assert.match(await page.locator("#winner").innerText(), /G마켓.*7,830원/);
  if (process.argv[2]) await page.screenshot({path:process.argv[2], fullPage:true});
  await page.locator('[name="coupon"]').nth(1).fill("10000");
  await calculate();
  assert.match(await page.locator("#winner").innerText(), /공식몰.*2,170원/);
  await page.locator("#product").fill("무향 식기세척기 세제");
  await Promise.all([event("request"),page.locator("#suggestion button").click()]);
  await Promise.all([event("open"),page.reload()]);
  const [{reader,reel}] = (await owner("drafts")).drafts;
  assert.deepEqual([reader.opens,reader.calculations,reader.requests],
    [2,2,[{product:"무향 식기세척기 세제",count:1}]]);
  assert.match(reel, /26,070원/);
  await owner("reader-close","POST");
  assert.equal((await page.reload()).status(),404);
  assert.equal((await page.goto(blog_url)).status(),404);
  assert.deepEqual(errors,[]);
  console.log("Chromium PASS: 26,070 vs 33,900 -> 26,070 vs 23,900; opens 2, completed 2, next product 1, revoked 404");
} finally {
  if (browser) await browser.close();
  child.stdin.end("\n");
  lines.close();
}
