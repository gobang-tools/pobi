import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
const asset = new URL(
  "../mobile/assets/finance/portfolio.html",
  import.meta.url,
);
const launch = () =>
  chromium.launch({
    executablePath:
      process.env.CHROME_PATH ||
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  });
const receiptImage = fileURLToPath(
  new URL(
    "../previews/2026-11-26/full-app/toss-portfolio.png",
    import.meta.url,
  ),
);
test("bundled portfolio screens show the source of an amount, category-specific discount, overlap and PDF fallback", async () => {
  const browser = await launch();
  try {
    const page = await browser.newPage({
        viewport: { width: 1050, height: 940 },
      }),
      requests = [],
      errors = [];
    page.on("request", (r) => {
      if (/^https?:/.test(r.url())) requests.push(r.url());
    });
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(asset.href);
    assert.equal(
      await page.getByRole("heading", { name: "토스에서 시작" }).count(),
      1,
    );
    await page.getByRole("button", { name: "예시 비교 보기" }).click();
    await page.getByText("1,800원 예상 할인").waitFor();
    const rates = page.locator(".forecast");
    assert.deepEqual(await rates.allTextContents(), [
      "1,800원 예상 할인",
      "400원 예상 할인",
    ]);
    await page.getByText("혜택 조건과 출처").first().click();
    assert.match(
      await page.locator("body").innerText(),
      /남은 카페 할인 한도 · 1,800원 · 현대카드/,
    );
    assert.match(
      await page.locator("body").innerText(),
      /골절진단비 · 2개 기록에서 발견/,
    );
    await page.getByText("혜택 조건과 출처").first().click();
    if (process.env.POBI_PORTFOLIO_CAPTURE === "1")
      await page.screenshot({ path: receiptImage, fullPage: true });
    await page.getByLabel("혜택 비교 업종").selectOption("온라인 쇼핑");
    assert.deepEqual(await rates.allTextContents(), [
      "200원 예상 할인",
      "1,000원 예상 할인",
    ]);
    await page.getByLabel("혜택 비교 업종").selectOption("대중교통");
    assert.deepEqual(await rates.allTextContents(), [
      "예상 할인 미확인",
      "예상 할인 미확인",
    ]);
    assert.equal(
      await page
        .getByRole("link", { name: "보조 자료로 PDF 대조" })
        .getAttribute("href"),
      "index.html",
    );
    await page.setViewportSize({ width: 360, height: 800 });
    assert.equal(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      true,
    );
    await page.getByRole("button", { name: "예시 닫기" }).click();
    await page.getByRole("heading", { name: "토스에서 시작" }).waitFor();
    assert.equal(await page.getByText("1,800원 예상 할인").count(), 0);
    assert.deepEqual(requests, []);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});
test("native routing contract, selected source file, restoration, partial membership and cleared private state", async () => {
  const browser = await launch();
  try {
    const page = await browser.newPage(),
      requests = [],
      errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    const url = "https://documents.pobi.invalid/";
    const body = await readFile(asset);
    await page.route("**/*", async (r) => {
      requests.push(r.request().url());
      if (r.request().url() === url)
        await r.fulfill({ contentType: "text/html", body });
      else await r.abort();
    });
    await page.goto(url);
    const launch = page.getByRole("link", { name: "토스 열고 조회 시작" });
    assert.equal(
      await launch.getAttribute("href"),
      "https://sources.pobi.invalid/toss",
    );
    await launch.evaluate((el) =>
      el.addEventListener("click", (e) => e.preventDefault(), { once: true }),
    );
    await launch.click();
    await page.evaluate(() => window.pobiSourceOpened("toss", "app"));
    await page.getByText(/설치 앱 열림 · 자료 미수신/).waitFor();
    assert.equal(await page.getByText("보유 목록 미확인").count(), 2);
    const raw =
      "카드사명\t카드명\t계좌번호\n현대카드\t합성 생활카드\t999911112222";
    const choose = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: "조회 표 파일 선택" }).click();
    await (
      await choose
    ).setFiles({
      name: "source.tsv",
      mimeType: "text/tab-separated-values",
      buffer: Buffer.from(raw),
    });
    await page.getByRole("checkbox", { name: /카드 목록 전체/ }).check();
    await page.getByRole("button", { name: "선택한 표 반영" }).click();
    await page.getByRole("heading", { name: "합성 생활카드" }).waitFor();
    let contents = await page.locator("body").innerText();
    assert(!contents.includes("내카드한눈에"));
    assert(contents.includes("내보험찾아줌"));
    assert(contents.includes("현대카드"));
    assert(!contents.includes("999911112222"));
    const policyOpen = page
      .locator(".item")
      .filter({ has: page.getByText("내보험찾아줌", { exact: true }) })
      .getByRole("link", { name: "조회 열기" });
    await policyOpen.evaluate((el) =>
      el.addEventListener("click", (e) => e.preventDefault(), { once: true }),
    );
    await policyOpen.click();
    await page.evaluate(() => window.pobiPortfolioBackground());
    assert.equal(await page.locator("#app").textContent(), "");
    await page.evaluate(async () => {
      window.pobiSourceOpened("policyWeb", "web");
      await window.pobiPortfolioForeground();
    });
    await page.getByRole("heading", { name: "합성 생활카드" }).waitFor();
    assert.match(
      await page.locator("body").innerText(),
      /공식 웹 주소 열림 · 자료 미수신/,
    );
    assert.deepEqual(
      await page.evaluate(() => [localStorage.length, sessionStorage.length]),
      [0, 0],
    );
    await page.getByRole("button", { name: "조회 끝내고 비우기" }).click();
    await page.getByRole("button", { name: "토스 없이 공식 웹으로" }).click();
    contents = await page.locator("body").innerText();
    assert(!contents.includes("합성 생활카드"));
    assert(contents.includes("내카드한눈에"));
    assert(contents.includes("내보험찾아줌"));
    const dataArea = page.getByRole("button", { name: "토스 표 가져오기" });
    await dataArea.click();
    await page.getByRole("textbox", { name: "복사한 조회 표" }).fill("secret");
    await page.getByRole("button", { name: "표 확인" }).click();
    assert.equal(
      await page.getByRole("textbox", { name: "복사한 조회 표" }).inputValue(),
      "",
    );
    assert.match(await page.getByRole("status").innerText(), /열 제목/);
    await page
      .getByRole("textbox", { name: "복사한 조회 표" })
      .fill("카드사: 현대카드\n카드명: ZERO Edition3(할인형)");
    await page.getByRole("button", { name: "표 확인" }).click();
    await page.getByRole("button", { name: "선택한 표 반영" }).click();
    await page.getByText("공식 상품 조건").waitFor();
    assert.match(await page.locator("body").innerText(), /0.8%/);
    assert.equal(
      await page
        .getByRole("link", { name: "상품설명 원문" })
        .getAttribute("href"),
      "https://sources.pobi.invalid/zero3discount",
    );
    await page.reload();
    await page.getByRole("heading", { name: "토스에서 시작" }).waitFor();
    assert.equal(requests.filter((u) => u !== url).length, 0);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});

test("selected iPhone screen requires explicit choices and ignores late or cancelled reads", async () => {
  const browser = await launch();
  try {
    const page = await browser.newPage();
    const url = "https://documents.pobi.invalid/";
    const body = await readFile(asset);
    const outside = [];
    await page.route("**/*", route => {
      if (route.request().url() === url) return route.fulfill({contentType:"text/html",body});
      outside.push(route.request().url());
      return route.abort();
    });
    await page.addInitScript(() => { window.pobiCanPickScreen = true; });
    await page.goto(url);
    const primary = page.getByRole("link", {name: "토스 열고 조회 시작"});
    assert.equal(await primary.evaluate(button => getComputedStyle(button).backgroundColor), "rgb(53, 68, 155)");
    async function choose() {
      const link = page.getByRole("link", {name:"목록 화면 선택"});
      await link.evaluate(el => el.addEventListener("click", e => e.preventDefault(), {once:true}));
      await link.click();
      return new URL(await link.getAttribute("href")).pathname.split("/").pop();
    }
    function deliver(id, status, rows) {
      return page.evaluate(([t,s,r]) => window.pobiScreenRead(t,s,r), [id,status,rows]);
    }
    const rows = [
      {kind:"card",issuer:"현대카드",name:"ZERO Edition3(할인형)",values:{}},
      {kind:"policy",issuer:"삼성생명",name:"합성 건강보험",values:{"보장 항목":"암진단비","월 보험료":"12,000원"}},
      {kind:"card",issuer:"우리카드",name:"합성 체크카드",values:{}}
    ];
    for (const latestFirst of [false, true]) {
      const first = await choose(), latest = await choose();
      assert.notEqual(first, latest);
      const sendFirst = () => deliver(first, "read", rows.slice(0, 1));
      const sendLatest = () => deliver(latest, "read", rows.slice(2));
      if (latestFirst) { await sendLatest(); await sendFirst(); }
      else { await sendFirst(); await sendLatest(); }
      const labels = await page.locator(".screen-candidates label").allTextContents();
      assert.equal(labels.length, 1);
      assert.match(labels[0], /우리카드/);
    }
    const replacement = await choose();
    assert.equal(await page.locator(".screen-candidates").count(), 0);
    await deliver(replacement, "cancelled", []);
    assert.match(await page.getByRole("status").innerText(), /취소/);
    await deliver(await choose(), "read", []);
    assert.match(await page.getByRole("status").innerText(), /확인 필요/);
    await deliver(await choose(), "read", rows);
    const review = page.locator(".screen-candidates");
    const apply = review.getByRole("button", {name:"선택한 항목 반영"});
    await page.setViewportSize({ width: 390, height: 844 });
    const boxes = await review.locator("label").evaluateAll(labels =>
      labels.map(label => {
        const { top, bottom, height } = label.getBoundingClientRect();
        return { top, bottom, height };
      })
    );
    assert(boxes.every((box, i) => box.height >= 44 && (!i || box.top >= boxes[i - 1].bottom)));
    assert.match(await review.innerText(), /12,000원/);
    assert(await apply.isDisabled());
    await review.getByRole("checkbox", {name:/현대카드/}).check();
    await review.getByRole("checkbox", {name:/삼성생명/}).check();
    await apply.click();
    await page.getByRole("heading", {name:"합성 건강보험"}).waitFor();
    await page.getByRole("heading", {name:"ZERO Edition3(할인형)"}).waitFor();
    await page.getByText("보장 조건과 출처", {exact:true}).click();
    const text = await page.locator("body").innerText();
    assert.match(text, /내가 선택한 화면/);
    assert.match(text, /12,000/);
    assert(!text.includes("합성 체크카드"));
    const stale = await choose();
    await page.getByRole("button", {name:"조회 끝내고 비우기"}).click();
    await deliver(stale,"read",rows);
    assert(!(await page.locator("body").innerText()).includes("합성 건강보험"));
    assert.deepEqual(await page.evaluate(() => [localStorage.length, sessionStorage.length]),[0,0]);
    assert.deepEqual(outside,[]);
  } finally { await browser.close(); }
});
