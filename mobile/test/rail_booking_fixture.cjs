// Test-only booking surface. No request leaves the browser and no browser profile is reused.
const assert = require('node:assert/strict');
let chromium;
for (const mod of [
  process.env.PLAYWRIGHT_CORE_PATH,
  'playwright-core',
  'playwright',
  '../../finance-documents/node_modules/playwright-core',
].filter(Boolean)) {
  try {
    ({ chromium } = require(mod));
    if (chromium) break;
  } catch {}
}
if (!chromium) {
  console.log('SKIP:playwright-core');
  process.exit(0);
}

async function main() {
  const selection = JSON.parse(process.argv[2]);
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless: true,
  });
  try {
    const page = await browser.newPage({ offline: true });
    const expectedDay = process.argv[3];
    assert.match(expectedDay, /^\d{4}-\d{2}-\d{2}$/);
    await page.setContent(`
      <main><h1>고립된 기차표 버튼 테스트</h1>
      <p id="journey">${expectedDay} / 서울 → 부산 / 성인 1명</p>
      <table><thead><tr><th>열차</th><th>출발</th><th>도착</th><th>일반실</th><th>특실</th></tr></thead>
      <tbody>
        <tr><td>KTX 001</td><td>08:15</td><td>10:55</td><td><button id="otherTrain">예약</button></td><td></td></tr>
        <tr><td>KTX 003</td><td>08:15</td><td>10:55</td><td><button id="selected">예약</button></td><td><button id="firstClass">예약</button></td></tr>
      </tbody></table><button id="payment">결제</button></main>
    `);
    await page.evaluate(() => {
      window.presses = { selected: 0, otherTrain: 0, firstClass: 0, payment: 0 };
      document.querySelectorAll('button').forEach(button => button.addEventListener('click', () => {
        window.presses[button.id]++;
      }));
    });
    // The fixture adapter reads this fixture's public visible fields only.
    // Its table shape is never used as a selector on a real operator site.
    let consumed = false;
    async function dispatch(s) {
      if (consumed || page.url() !== 'about:blank' || s.seat !== '일반실' || s.adults !== 1 ||
          s.day !== s.arrival_day || s.origin !== '서울' || s.destination !== '부산') return false;
      const [h,m] = s.departure.split(':').map(Number);
      if (!(s.start <= h*60+m && h*60+m <= s.end)) return false;
      if ((await page.locator('#journey').innerText()) !== `${s.day} / ${s.origin} → ${s.destination} / 성인 1명`) return false;
      const rows = page.locator('table tbody tr')
        .filter({ has: page.getByRole('cell', { name: `${s.grade} ${s.number}`, exact: true }) });
      if (await rows.count() !== 1) return false;
      const fields = rows.locator('td');
      const headers = await page.getByRole('columnheader').allInnerTexts();
      if (headers.join('/') !== '열차/출발/도착/일반실/특실' || await fields.count() !== headers.length ||
          await fields.nth(1).innerText() !== s.departure || await fields.nth(2).innerText() !== s.arrival) return false;
      const button = fields.nth(headers.indexOf(s.seat)).getByRole('button', {name:'예약', exact:true});
      if (await button.count() !== 1 || !await button.isEnabled() || !await button.isVisible()) return false;
      consumed = true;
      await button.click({timeout:1000});
      return true;
    }
    for (const changes of [{ origin:'대전' }, { day:'2000-01-01' }, { number:'099' }, { departure:'08:16' },
      { arrival:'10:56' }, { seat:'특실' }, { adults:2 }, { start:600 }]) {
      assert.equal(await dispatch({...selection,...changes}), false);
    }
    await page.locator('tbody tr').last().evaluate(row => row.after(row.cloneNode(true)));
    assert.equal(await dispatch(selection), false);
    await page.locator('tbody tr').last().evaluate(row => row.remove());
    await page.locator('#selected').evaluate(button => button.disabled = true);
    assert.equal(await dispatch(selection), false);
    await page.locator('#selected').evaluate(button => button.disabled = false);
    assert.equal(await dispatch(selection), true);
    const secondDispatch = await dispatch(selection);
    console.log(JSON.stringify({...await page.evaluate(() => window.presses), secondDispatch}));
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error.message); process.exitCode = 1; });
