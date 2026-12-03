const { spawn } = require("node:child_process");
const fs = require("node:fs/promises");
const { join } = require("node:path");
const os = require("node:os");
const assert = require("node:assert/strict");
(async () => {
  const profile = await fs.mkdtemp(join(os.tmpdir(), "whole-pobi-preview-"));
  const proc = spawn(
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    [
      "--headless",
      "--disable-gpu",
      "--disable-background-networking",
      "--disable-extensions",
      "--remote-debugging-port=0",
      "--user-data-dir=" + profile,
      "about:blank",
    ],
    { stdio: "ignore" },
  );
  const output = join(__dirname, "../2026-11-26/full-app/");
  const delay = (t) => new Promise((r) => setTimeout(r, t));
  let n = 0;
  try {
    let port;
    for (let i = 0; i < 100 && !port; i++) {
      try {
        port = (
          await fs.readFile(join(profile, "DevToolsActivePort"), "utf8")
        ).split("\n")[0];
      } catch {
        await delay(50);
      }
    }
    const target = (
      await (await fetch("http://127.0.0.1:" + port + "/json/list")).json()
    ).find((t) => t.type === "page");
    const ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((r) => ws.addEventListener("open", r, { once: true }));
    const waits = new Map(),
      errors = [];
    ws.addEventListener("message", (e) => {
      const j = JSON.parse(e.data);
      if (j.method === "Runtime.exceptionThrown")
        errors.push(j.params.exceptionDetails.text);
      if (waits.has(j.id)) {
        waits.get(j.id)(j);
        waits.delete(j.id);
      }
    });
    const requested = [];
    ws.addEventListener("message", (e) => {
      const j = JSON.parse(e.data);
      if (j.method === "Network.requestWillBeSent")
        requested.push(j.params.request.url);
    });
    const send = async (method, params = {}) => {
      const id = ++n,
        p = new Promise((r) => waits.set(id, r));
      ws.send(JSON.stringify({ id, method, params }));
      const x = await p;
      if (x.error) throw Error(x.error.message);
      return x.result;
    };
    const run = async (fn) => {
      const x = await send("Runtime.evaluate", {
        expression: fn,
        awaitPromise: true,
        returnByValue: true,
      });
      if (x.exceptionDetails)
        throw Error(
          x.exceptionDetails.exception?.description || x.exceptionDetails.text,
        );
      return x.result.value;
    };
    const sized = (width, height) =>
      send("Emulation.setDeviceMetricsOverride", {
        width,
        height,
        deviceScaleFactor: 1,
        mobile: false,
      });
    const screenshot = async (file) => {
      await fs.writeFile(
        file,
        Buffer.from(
          (
            await send("Page.captureScreenshot", {
              format: "png",
              fromSurface: true,
            })
          ).data,
          "base64",
        ),
      );
    };
    await send("Network.enable");
    await send("Runtime.enable");
    await sized(1500, 1000);
    await send("Page.navigate", { url: "file://" + output + "index.html" });
    for (
      let i = 0;
      i < 60 &&
      !(await run("document.querySelectorAll('.device h2').length===3"));
      i++
    )
      await delay(50);
    await run("document.fonts.ready.then(()=>true)");
    const context = `const root=document.querySelector('.device'),txt=()=>root.innerText,
 by=(a,v)=>root.querySelector('[data-action="'+a+'"]'+(v===undefined?'':'[data-v="'+v+'"]')),
 hit=(a,v)=>{const b=by(a,v);if(!b)throw Error('missing '+a+':'+v);b.click()},
 must=(v,msg)=>{if(!v)throw Error(msg||'expectation failed')},
 form=()=>root.querySelector('form[data-form=finance]'),
 setup=()=>hit('go','finance'),
 option=(name,on)=>{form().elements[name].checked=on},
 submit=()=>form().requestSubmit(),
 amount=value=>{let el=root.querySelector('.amount');el.value=value;el.dispatchEvent(new Event('input',{bubbles:true}))};`;
    const scenario = async (label, body) => {
      await run("(()=>{" + context + body + ";return true})()");
      console.log("PASS " + label);
    };

    await scenario(
      "Discovery from assistant; one request, confirmed provenance and pending identity",
      `
    hit('go','assist');hit('phrase','5');submit();
    must(txt().includes('카드 4장 · 보험 2건'));
    must(txt().includes('같은 항목 3개'));must(txt().includes('동일 계약인지 확인 필요 1건'));
    must(txt().includes('우리카드는 이번 달 명세가 있어'));
    must(latestFinance.routes.get('현대카드').channel==='설치 앱');
    must(latestFinance.routes.get('신한카드').channel==='공식 웹' && latestFinance.routes.size===2);
    must(state.owned.length===4);`,
    );
    await scenario(
      "Card comparison, cap and unknown eligibility; insurance evidence",
      `
    hit('go','financeCards');must(txt().includes('카페 혜택이 겹치는 카드 3장'));
    must(txt().includes('1,800원')&&txt().includes('400원')&&txt().includes('80,000원 부족'));
    hit('category','대중교통');must(txt().includes('전월 실적 미확인'));hit('category','카페');hit('back');
    hit('go','financePolicies');must(txt().includes('골절진단비')&&txt().includes('예시 B증권 3쪽'));hit('back');`,
    );
    await run(`document.querySelectorAll('.device')[1].querySelector('[data-v=finance]').click();
 document.querySelectorAll('.device')[1].querySelector('[data-v=financeResult]').click();
 document.querySelectorAll('.device')[1].querySelector('[data-v=financeCards]').click();
 document.querySelectorAll('.device')[2].querySelector('[data-v=finance]').click();
 document.querySelectorAll('.device')[2].querySelector('[data-v=financeResult]').click();
 document.querySelectorAll('.device')[2].querySelector('[data-v=financePolicies]').click();
 document.activeElement.blur()`);
    if (process.argv.includes("--screenshot"))
      await screenshot(output + "collection.png");
    await scenario(
      "Web only, no new apps, all three issuers by web; idempotent rerun",
      `
    setup();option('toss',false);option('preferWeb',true);option('wooriCurrent',false);submit();
    must(txt().includes('카드 4장 · 보험 2건')&&!txt().includes('동일 계약인지'));
    must(latestFinance.routes.size===3&&[...latestFinance.routes.values()].every(r=>r.channel==='공식 웹'&&r.ready));
    setup();submit();must(state.owned.length===4 && latestFinance.cards.length===4 && latestFinance.policies.length===2);`,
    );
    await scenario(
      "Toss only; skip unrelated issuer, card details withheld, no policy evidence",
      `
    setup();option('toss',true);option('cardsWeb',false);option('policyWeb',false);option('details',false);option('documents',false);submit();
    must(txt().includes('카드 2장 · 보험 1건')&&!latestFinance.routes.has('신한카드'));
    hit('go','financeCards');must(!txt().includes('1,800원')&&txt().includes('잔여 할인 한도 미확인'));
    hit('card','daily');must(!txt().includes('374,000원')&&!txt().includes('1,800원'));hit('back');hit('back');
    hit('go','financePolicies');must(txt().includes('보장 중복 판단 보류')&&!txt().includes('골절진단비'));hit('back');`,
    );
    await scenario(
      "Incomplete authentication, excluded groups and zero-source case",
      `
    setup();option('toss',false);option('cardsWeb',true);option('policyWeb',true);option('webAuth',false);submit();
    must(txt().includes('본인인증 보류')&&txt().includes('보유 여부는 미확인')&&!by('go','financeCards'));
    setup();option('webAuth',true);option('cardsWeb',false);submit();must(txt().includes('카드 미확인 · 보험 2건'));
    setup();option('policyWeb',false);submit();must(txt().includes('확인된 출처가 없어요')&&state.owned.length===4);`,
    );
    await scenario(
      "Proof must agree across issuer and holder role; a name alone cannot merge",
      `
    const entry=financeExamples[0];const obs=[entry,{...entry,source:'내카드한눈에'},
       {...entry,role:'가족'}, {...entry,id:'basic'}, {...entry,proof:null}];
    const res=gatherFinance({...financeOptions,toss:true,cardsWeb:true,webAuth:true},obs);
    must(res.cards.length===3 && res.uncertain.length===1 && res.cards[0].sources.size===2);`,
    );
    await scenario(
      "All three installed, no current statement, issuer selected once per bank",
      `
    setup();for(const k of Object.keys(financeOptions))option(k,true);option('preferWeb',false);option('wooriCurrent',false);submit();
    must(latestFinance.routes.size===3&&[...latestFinance.routes.values()].every(x=>x.channel==='설치 앱'));
    hit('go','financeCards');`,
    );
    await scenario(
      "Explicit missing issuer finds cards even with no aggregate source",
      `
      hit('back');setup();for(const k of Object.keys(financeOptions))option(k,false);
      option('추가신한카드',true);option('신한카드',true);submit();
      must(txt().includes('카드 2장 · 보험 미확인')&&latestFinance.routes.size===1);
      must(latestFinance.cards.every(c=>[...c.sources].join()==='신한카드' && !c.detail));
      setup();option('신한카드',false);submit();must(txt().includes('본인인증 보류')&&latestFinance.cards.length===0);
      setup();option('webAuth',true);option('cardsWeb',true);submit();
      must(latestFinance.cards.length===4 && latestFinance.cards.filter(c=>c.sources.size===2).length===2);
      hit('go','financeCards');`,
    );
    for (const w of [1500, 1024, 820, 390, 320]) {
      await sized(w, 850);
      assert.equal(
        await run(`document.documentElement.scrollWidth<=innerWidth &&
      [...document.querySelectorAll('.scroller')].filter(el=>el.clientWidth).every(el=>el.scrollWidth<=el.clientWidth+1)`),
        true,
      );
    }
    assert.deepEqual(
      requested.filter((u) => /^https?:/.test(u)),
      [],
    );
    assert.deepEqual(errors, []);
    console.log(
      "PASS five viewport widths; no external network requests or browser exceptions",
    );
    ws.close();
  } finally {
    proc.kill();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
