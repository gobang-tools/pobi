import assert from "node:assert/strict";
import { test } from "node:test";
import {
  acceptBatch,
  canMatch,
  columns,
  comparison,
  confirmMatch,
  holdings,
  nextSources,
  parseSelection,
  readPortfolio,
  startPortfolio,
  unsupportedGaps,
} from "./portfolio.mjs";

const month = "2026-11",
  fresh = () => startPortfolio(month);
const card = {
  kind: "card",
  issuer: "현대카드",
  name: "시험 카드",
  role: "본인",
  proof: "fixture-A",
};
const policy = {
  kind: "policy",
  issuer: "삼성생명",
  name: "시험 보험",
  role: "계약자",
  proof: "fixture-P",
};
const terms = {
  기준월: month,
  "카페 할인율": 10,
  "필요 전월 실적": 300000,
  "확인된 전월 실적": 374000,
  "건당 최소 결제금액": 1000,
  "남은 카페 할인 한도": 1800,
};
const protection = {
  "월 보험료": 20000,
  갱신일: "2027-03-31",
  "보장 항목": "입원비",
  "지급 조건": "입원",
  "보장 한도": 500000,
};
test("Toss first, then only missing inventory and issuer fields", async () => {
  const state = fresh(),
    seen = [];
  const { ["남은 카페 할인 한도"]: cap, ...partial } = terms;
  await readPortfolio(state, async (req) => {
    seen.push(req);
    switch (req.source) {
      case "toss":
        return {
          complete: ["card"],
          rows: [
            { ...card, values: partial },
            { ...card, issuer: "우리카드", values: terms },
            { ...policy, values: protection },
          ],
        };
      case "policyWeb":
        return { complete: ["policy"], rows: [policy] };
      case "hyundai":
        return {
          rows: [
            { ...card, values: { 기준월: month, "남은 카페 할인 한도": cap } },
          ],
        };
      default:
        assert.fail("unnecessary source");
    }
  });
  assert.deepEqual(
    seen.map((r) => r.source),
    ["toss", "policyWeb", "hyundai"],
  );
  assert.deepEqual(seen[2].needs, ["남은 카페 할인 한도"]);
  assert.deepEqual(nextSources(state), []);
  const result = holdings(state);
  assert.equal(result.length, 3);
  assert.equal(result[0].values["남은 카페 할인 한도"].source, "hyundai");
  assert.equal(comparison(result[0], 20000, month), 1800);
});
test("launch acknowledgement, outage, unknown, confirmed empty and scoped replacement", async () => {
  const state = fresh(),
    calls = [];
  await readPortfolio(state, async (r) => {
    calls.push(r.source);
    if (r.source === "toss") return { opened: true };
    throw Error("offline");
  });
  assert.deepEqual(calls, ["toss", "cardWeb", "policyWeb"]);
  assert.equal(state.batches.size, 0);
  assert.equal(state.attempts.get("toss"), "자료 수신 대기");
  acceptBatch(state, "toss", {
    rows: [card, policy],
    complete: ["card", "policy"],
  });
  assert.equal(acceptBatch(state, "toss", { rows: [] }), false);
  assert.equal(holdings(state).length, 2);
  acceptBatch(state, "toss", { rows: [], complete: ["card"] });
  assert.deepEqual(
    holdings(state).map((r) => r.kind),
    ["policy"],
  );
  assert.deepEqual([...state.batches.get("toss").complete], ["card", "policy"]);
});
test("equal names, family roles and distinct contracts preserve separate records on retry", () => {
  const state = fresh();
  const weak = { ...card, proof: undefined };
  acceptBatch(state, "toss", { rows: [weak, weak] });
  acceptBatch(state, "toss", { rows: [weak, weak] });
  acceptBatch(state, "hyundai", { rows: [weak] });
  assert.equal(holdings(state).length, 3);
  let [a, b, c] = holdings(state);
  assert.equal(canMatch(a, b), false);
  assert.equal(confirmMatch(state, a, c), false);
  assert.equal(holdings(state).length, 3);
  acceptBatch(state, "toss", { rows: [weak], complete: ["card"] });
  const [one, two] = holdings(state);
  assert.equal(confirmMatch(state, one, two), true);
  assert.equal(holdings(state).length, 1);
  const distinct = fresh();
  acceptBatch(distinct, "toss", { rows: [card] });
  acceptBatch(distinct, "hyundai", {
    rows: [
      { ...card, role: "가족" },
      { ...card, proof: "fixture-B" },
    ],
  });
  [a, b, c] = holdings(distinct);
  assert.equal(canMatch(a, b), false);
  assert.equal(canMatch(a, c), false);
});
test("equal authority conflicts stop calculation and a fresh month supersedes stale conflict", () => {
  const state = fresh();
  for (const remaining of [100, 200])
    acceptBatch(state, "toss", {
      rows: [
        {
          ...card,
          values: {
            ...terms,
            기준월: "2026-10",
            "남은 카페 할인 한도": remaining,
          },
        },
      ],
    });
  assert.equal(comparison(holdings(state)[0], 1000, month), null);
  acceptBatch(state, "hyundai", { rows: [{ ...card, values: terms }] });
  let item = holdings(state)[0];
  assert.equal(comparison(item, 20000, month), 1800);
  assert.equal(comparison(item, 500, month), 0);
  acceptBatch(state, "hyundai", {
    rows: [{ ...card, values: { 기준월: month, "남은 카페 할인 한도": 400 } }],
  });
  item = holdings(state)[0];
  assert(item.conflicts.has("남은 카페 할인 한도"));
  assert.equal(comparison(item, 20000, month), null);
  for (const [field, value, expected] of [
    ["확인된 전월 실적", 290000, 0],
    ["남은 카페 할인 한도", 0, 0],
    ["기준월", "2026-10", null],
  ]) {
    const st = fresh();
    acceptBatch(st, "toss", {
      rows: [{ ...card, values: { ...terms, [field]: value } }],
    });
    assert.equal(comparison(holdings(st)[0], 20000, month), expected);
  }
});
test("source tables and labelled excerpts ignore private columns and never attest identity", () => {
  const batch = parseSelection(
    "카드사명\t카드상품명\t번호\t카페 할인율\n현대카드\t시험 카드\t123456789123\t5%\n보험회사명\t보험상품명\t계약관계\t갱신일\n삼성생명\t시험 보험\t계약자\t2027-04-31",
    "toss",
  );
  assert.deepEqual(batch.complete, []);
  assert(!JSON.stringify(batch).includes("123456789123"));
  const st = fresh();
  acceptBatch(st, "toss", batch);
  assert.equal(holdings(st)[1].values["갱신일"], undefined);
  assert.equal(holdings(st)[0].proof, null);
  const labelled = parseSelection(
    "카드명: 첫 상품\n카페 할인율: 7%\n계약번호: 123456789\n\n카드명: 둘째 상품",
    "hyundai",
  );
  assert.equal(labelled.rows.length, 2);
  assert.equal(labelled.rows[0].issuer, "현대카드");
  assert(!JSON.stringify(labelled).includes("123456789"));
  for (const sample of [
    "",
    "카드명: 상품",
    "카드사\t카드명\t카드명\n현대카드\tA\tA",
    "카드사\t카드명\n현대카드",
    "x".repeat(100001),
  ])
    assert.throws(() => parseSelection(sample, "toss"));
});
test("a selected screen only supplies observations, even when the input asserts ownership or completeness", () => {
  const state = startPortfolio("2026-11");
  acceptBatch(state, "selectedScreen", {
    rows: [{ kind: "policy", issuer: "삼성생명", name: "합성 건강보험", role: "본인", proof: "contractABC" }],
    complete: ["card", "policy"],
  });
  const batch = state.batches.get("selectedScreen");
  assert.equal(batch.rows[0].role, null);
  assert.equal(batch.rows[0].proof, null);
  assert.equal(batch.complete.size, 0);
});

test("reject mismatched institution and illegal fields atomically, show unsupported gaps", () => {
  const state = fresh();
  assert.throws(() =>
    acceptBatch(state, "hyundai", {
      rows: [card, { ...card, issuer: "우리카드" }],
    }),
  );
  assert.equal(state.batches.size, 0);
  assert.throws(() =>
    acceptBatch(state, "toss", { rows: [{ ...card, name: "제품 1234 5678" }] }),
  );
  assert.throws(() => acceptBatch(state, "toString", { rows: [card] }));
  acceptBatch(state, "toss", {
    rows: [
      {
        ...policy,
        issuer: "가상보험",
        values: {
          "보장 항목": "시험 보장",
          "보장 한도": "-1원",
          secret: "hello",
        },
      },
    ],
    complete: ["policy"],
  });
  assert.equal(unsupportedGaps(state).length, 1);
  assert.equal(holdings(state)[0].values["secret"], undefined);
  assert.equal(holdings(state)[0].values["보장 한도"], undefined);
  assert.equal(columns.policy.length, 5);
});
test("each card category uses its own limits and requests only its missing terms", () => {
  const s = fresh();
  acceptBatch(s, "toss", {
    rows: [
      {
        ...card,
        values: {
          ...terms,
          "온라인 쇼핑 할인율": 5,
          "온라인 쇼핑 건당 최소 결제금액": 0,
          "남은 온라인 쇼핑 할인 한도": 900,
        },
      },
    ],
    complete: ["card", "policy"],
  });
  const [item] = holdings(s);
  assert.equal(comparison(item, 20000, month, "온라인 쇼핑"), 900);
  assert.equal(comparison(item, 20000, month, "대중교통"), null);
  assert.deepEqual(nextSources(s, "대중교통"), [
    {
      source: "hyundai",
      needs: [
        "대중교통 할인율",
        "대중교통 건당 최소 결제금액",
        "남은 대중교통 할인 한도",
      ],
    },
  ]);
});
test("one contract keeps two riders and their own payout conditions and limits", () => {
  const s = fresh();
  acceptBatch(s, "toss", {
    rows: [
      { ...policy, values: protection },
      {
        ...policy,
        values: {
          "보장 항목": "진단비",
          "지급 조건": "최초 진단",
          "보장 한도": 700000,
        },
      },
    ],
    complete: ["card", "policy"],
  });
  const [item] = holdings(s);
  assert.equal(item.coverages.size, 2);
  assert.equal(
    item.coverages.get("진단비").values["지급 조건"].value,
    "최초 진단",
  );
  assert.equal(item.coverages.get("입원비").values["보장 한도"].value, 500000);
  assert.deepEqual(nextSources(s), []);
});
test("only an exact issuer and product edition attach a public guide, never a personal allowance", async () => {
  const { officialProduct, publicProducts } = await import("./portfolio.mjs");
  for (const [id, name, issuer] of [
    ["zero3discount", "ZERO Edition3(할인형)", "현대카드"],
    ["every2discount", "카드의정석2 EVERY DISCOUNT", "우리카드"],
    ["bbig", "B.Big(삑)", "신한카드"],
  ]) {
    const item = { ...card, issuer, name };
    assert.equal(officialProduct(item)?.id, id);
    assert.equal(comparison(item, 20000, month), null);
    assert.equal(officialProduct({ ...item, name: name + " 체크" }), null);
    assert.equal(officialProduct({ ...item, issuer: "가상 카드" }), null);
    assert.equal(Object.hasOwn(publicProducts[id], "remaining"), false);
  }
  assert.equal(
    officialProduct({ ...card, name: "현대카드ZERO Edition3(포인트형)" }),
    null,
  );
});
