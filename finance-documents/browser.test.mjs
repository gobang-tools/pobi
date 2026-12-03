import { chromium } from "playwright-core";
import { test } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
const url = new URL("../mobile/assets/finance/index.html", import.meta.url)
  .href;
const pathOf = (name) => fileURLToPath(new URL(name, import.meta.url));
test("import, compare, original page, pause/resume, empty, wrong PDF, re-select after reload, cancellation, offline", async () => {
  const browser = await chromium.launch({
    executablePath:
      process.env.CHROME_PATH ||
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    headless: true,
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1050, height: 1030 },
    });
    const errors = [],
      network = [];
    page.on("pageerror", (e) => {
      errors.push(e.message);
      console.error(e.message);
    });
    page.on("request", (r) => {
      if (/^https?:/.test(r.url())) network.push(r.url());
    });
    await page.goto(url);
    await page.locator("[data-kind=card]").waitFor();
    const card = page.locator("[data-kind=card]"),
      policy = page.locator("[data-kind=policy]");
    const file = (p, kind) =>
      p
        .locator("input[type=file]")
        .setInputFiles(pathOf("samples/" + kind + ".pdf"));
    async function ready(scope) {
      await scope
        .locator(".state")
        .filter({ hasText: /대조 대기|대조 완료/ })
        .waitFor({ timeout: 6000 })
        .catch(async (e) => {
          throw Error((await scope.innerText()) + " " + e.message);
        });
    }
    const identity = (await page.locator("#progress").innerText()).split(
      " · ",
    )[0];
    await policy.getByText("발급처 인증 후 이어가기").click();
    assert.match(await policy.innerText(), /인증·발급 대기/);
    await file(card, "card");
    await ready(card);
    assert.match(await card.innerText(), /374,000원/);
    await card.getByRole("button", { name: "확인한 항목 반영" }).click();
    assert.equal(await page.locator("#discount").innerText(), "1,800원");
    await page.locator("#purchase").fill("15000");
    assert.equal(await page.locator("#discount").innerText(), "1,500원");
    await page.locator("#purchase").fill("20000");
    await page.locator("#pause").click();
    assert.equal(await policy.getByText("예시 PDF 읽기").isDisabled(), true);
    await page.locator("#pause").click();
    assert.equal(await page.locator("#discount").innerText(), "1,800원");
    await file(policy, "card");
    await policy.locator(".error").waitFor();
    assert.match(await policy.innerText(), /자료의 종류/);
    await policy.getByText("예시 PDF 읽기").click();
    await ready(policy);
    assert.match(await policy.innerText(), /치아 파절 제외/);
    assert.match(await policy.innerText(), /갱신일\s*미확인/);
    await policy.getByText("확인한 항목 반영").click();
    await card.getByLabel("남은 카페 할인 한도 원문 2쪽").click();
    await page
      .getByText("선택한 PDF의 원문", { exact: true })
      .waitFor({ timeout: 6000 });
    assert.match(await page.locator("#evidenceTitle").innerText(), /2쪽/);
    assert.equal(
      await page.locator("canvas").evaluate((c) => {
        const a = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
        let ink = 0;
        for (let i = 0; i < a.length; i += 4) {
          if (a[i + 3] > 0 && a[i] < 120) ink++;
        }
        return ink > 80;
      }),
      true,
    );
    await page.getByRole("button", { name: "닫기", exact: true }).click();
    if (process.env.POBI_DOCUMENT_SCREENSHOT)
      await page.screenshot({
        path: process.env.POBI_DOCUMENT_SCREENSHOT,
        fullPage: true,
      });
    await page.setViewportSize({ width: 360, height: 800 });
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    assert.match(await page.locator("#progress").innerText(), /대조 완료/);
    const stored = await page.evaluate(() => JSON.stringify(sessionStorage));
    for (const term of [
      "374000",
      "374,000",
      "골절",
      "policy.pdf",
      "카페",
      "치아",
    ])
      assert.ok(!stored.includes(term));
    await page.reload();
    await card.waitFor();
    assert.ok((await page.locator("#progress").innerText()).includes(identity));
    assert.match(await card.innerText(), /다시 선택/);
    assert.equal(await page.locator("#estimate").isVisible(), false);
    await file(card, "policy");
    await card.locator(".error").waitFor();
    assert.match(await card.innerText(), /앞서 확인한 문서/);
    await file(card, "card");
    await ready(card);
    assert.equal(await page.locator("#discount").innerText(), "1,800원");
    await page.locator("#clear").click();
    assert.equal(await page.locator("#estimate").isVisible(), false);
    assert.ok(
      !(await page.locator("#progress").innerText()).includes(identity),
    );
    await card.locator("input").setInputFiles({
      name: "empty.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.alloc(0),
    });
    await card.locator(".error").waitFor();
    await card.locator("input").setInputFiles({
      name: "broken.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.7\ninvalid"),
    });
    await page.getByText(/손상 여부/).waitFor();
    const alternate = await browser.newPage();
    await alternate.setContent(`<meta charset="UTF-8"><style>body{font-family:"Apple SD Gothic Neo",sans-serif}article{break-before:page}</style>
      <h1>현대카드 이용대금명세서</h1><p>혜택 기준월: 2027-01</p><p>확인된 전월 실적: 555,000원</p><p>필요 전월 실적: 100,000원</p><p>카페 할인율: 3%</p><p>건당 최소 결제금액: 200원</p><p>남은 카페 할인 한도: 9,000원</p><p>개인식별표시: 비공개예시</p>`);
    const changed = await alternate.pdf();
    await card.locator("input").setInputFiles({
      name: "different.pdf",
      mimeType: "application/pdf",
      buffer: changed,
    });
    await ready(card);
    await card.getByText("확인한 항목 반영").click();
    assert.equal(await page.locator("#discount").innerText(), "600원");
    assert.ok(!(await page.locator("main").innerText()).includes("비공개예시"));
    await page.locator("#clear").click();
    await alternate
      .locator("body")
      .evaluate((b) =>
        b.insertAdjacentHTML(
          "beforeend",
          "<article>남은 카페 할인 한도: 700원</article>",
        ),
      );
    await card.locator("input").setInputFiles({
      name: "conflict.pdf",
      mimeType: "application/pdf",
      buffer: await alternate.pdf(),
    });
    await ready(card);
    const conflicting = card
      .locator(".field")
      .filter({ hasText: "남은 카페 할인 한도" });
    assert.match(await conflicting.innerText(), /확인 필요/);
    assert.equal(await conflicting.getByRole("button").count(), 2);
    await card.getByText("확인한 항목 반영").click();
    assert.equal(await page.locator("#discount").innerText(), "계산 보류");
    await alternate.close();
    await page.locator("#clear").click();
    await page.evaluate(() => {
      document.querySelector("[data-kind=card] .samples").click();
      document.querySelector("#clear").click();
    });
    await page.waitForTimeout(150);
    assert.equal(await card.locator(".field").count(), 0);
    assert.deepEqual(errors, []);
    assert.deepEqual(network, []);
  } finally {
    await browser.close();
  }
});
