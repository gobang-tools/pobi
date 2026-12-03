import test from "node:test";
import assert from "node:assert/strict";
import { readFields, cafeEstimate } from "./fields.mjs";
const card1 = [
  "현대카드 이용대금명세서",
  "혜택 기준월: 2026-11",
  "확인된 전월 실적: 374,000원",
];
const card2 = [
  "필요 전월 실적: 300,000원",
  "카페 할인율: 10%",
  "건당 최소 결제금액: 1,000원",
  "남은 카페 할인 한도: 1,800원",
];
test("confirmed terms cap cash, condition failures, invalid input and zero cap", () => {
  const f = readFields("card", [card1, card2]);
  assert.equal(cafeEstimate(f, 20000), 1800);
  assert.equal(cafeEstimate(f, 500), 0);
  assert.equal(cafeEstimate(f, -1), null);
  assert.equal(cafeEstimate(f, Infinity), null);
  assert.equal(
    cafeEstimate(readFields("card", [card1, card2.slice(0, -1)]), 20000),
    null,
  );
  assert.equal(
    cafeEstimate(
      readFields("card", [
        card1,
        [...card2.slice(0, -1), "남은 카페 할인 한도: 0원"],
      ]),
      20000,
    ),
    0,
  );
  assert.equal(
    cafeEstimate(
      readFields("card", [
        [...card1.slice(0, -1), "확인된 전월 실적: 0원"],
        card2,
      ]),
      20000,
    ),
    0,
  );
});
test("a conflicting or malformed source retains both citations and excludes the estimate", () => {
  for (const amount of [
    "1,700원",
    "1,8,00원",
    "-1,800원",
    "1,800원 이상",
    "1,800원 3,000원",
  ]) {
    const f = readFields("card", [
      card1,
      card2,
      ["남은 카페 할인 한도: " + amount],
    ]);
    assert.equal(f.remaining.status, "review");
    assert.deepEqual(f.remaining.pages, [2, 3]);
    assert.equal(cafeEstimate(f, 20000), null);
  }
  const f = readFields("card", [card1, card2, [card2.at(-1)]]);
  assert.equal(f.remaining.status, "ok");
  assert.deepEqual(f.remaining.pages, [2, 3]);
});
test("dates retain their meaning; arbitrary private text never becomes an extracted field", () => {
  const f = readFields("policy", [
    [
      "보험증권",
      "만기일: 2027-11-30",
      "갱신일: 2027-02-31",
      "특약명: 개인식별표시",
      "가입자명: 개인식별표시",
      "골절진단비 제외 조건: 치아 파절 제외",
    ],
  ]);
  assert.equal(f.renew.status, "review");
  assert.equal(f.end.value, "2027-11-30");
  assert.equal(f.exclusion.value, "치아 파절 제외");
  assert.ok(!JSON.stringify(f).includes("개인식별표시"));
  assert.throws(() => readFields("policy", [card1]), /자료의 종류/);
  assert.throws(() => readFields("card", [[]]), /자료의 종류/);
});
