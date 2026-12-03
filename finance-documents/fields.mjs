export class DocumentInputError extends Error {}
const won = /^(0|[1-9]\d{0,8}|[1-9]\d{0,2}(?:,\d{3}){1,2})\s*원$/u;
const money = (s) => (won.test(s) ? Number(s.replace(/[,원\s]/gu, "")) : null);
const month = (s) =>
  /^20\d{2}[-.](?:0[1-9]|1[0-2])$/u.test(s) ? s.replace(".", "-") : null;
const rate = (s) =>
  /^\d{1,2}(?:\.\d{1,2})?\s*%$/u.test(s) ? Number(s.replace("%", "")) : null;
const date = (s) => {
  if (!/^20\d{2}-\d{2}-\d{2}$/u.test(s)) return null;
  const d = new Date(s + "T00:00:00Z");
  return Number.isFinite(d.getTime()) && d.toISOString().startsWith(s + "T")
    ? s
    : null;
};
const allowed =
  (...values) =>
  (s) =>
    values.includes(s) ? s : null;
export const fields = {
  card: [
    ["month", "혜택 기준월", month],
    ["spent", "확인된 전월 실적", money],
    ["threshold", "필요 전월 실적", money],
    ["rate", "카페 할인율", rate],
    ["minimum", "건당 최소 결제금액", money],
    ["remaining", "남은 카페 할인 한도", money],
  ],
  policy: [
    ["premium", "월 보험료", money],
    ["renew", "갱신일", date],
    ["end", "만기일", date],
    [
      "rider",
      "특약명",
      allowed("골절진단비", "입원의료비", "일상생활 배상책임"),
    ],
    ["fractureLimit", "골절진단비 가입금액", money],
    [
      "condition",
      "골절진단비 지급 조건",
      allowed("약관상 골절 진단 확정 시", "사고당 1회"),
    ],
    [
      "exclusion",
      "골절진단비 제외 조건",
      allowed("치아 파절 제외", "약관 별표 참조"),
    ],
  ],
};
export function readFields(kind, pages) {
  const header = kind === "card" ? "현대카드 이용대금명세서" : "보험증권";
  if (
    !pages[0]?.some(
      (line) => line.replaceAll(" ", "") === header.replaceAll(" ", ""),
    )
  )
    throw new DocumentInputError(
      "선택한 자료의 종류를 확인해 주세요. 이 버전에서 읽을 수 있는 표제를 찾지 못했어요.",
    );
  return Object.fromEntries(
    fields[kind].map(([key, label, parse]) => {
      const hits = [];
      for (const [i, lines] of pages.entries()) {
        for (const line of lines) {
          const match = line.match(/^(.+?)\s*[:：]\s*(.*)$/u);
          if (
            !match ||
            match[1].replaceAll(" ", "") !== label.replaceAll(" ", "")
          )
            continue;
          hits.push({ page: i + 1, value: parse(match[2].trim()) });
        }
      }
      const distinct = new Set(hits.map((x) => x.value));
      const status = !hits.length
        ? "missing"
        : distinct.size === 1 && !distinct.has(null)
          ? "ok"
          : "review";
      return [
        key,
        {
          label,
          status,
          value: status === "ok" ? hits[0].value : null,
          pages: [...new Set(hits.map((x) => x.page))],
        },
      ];
    }),
  );
}
export function cafeEstimate(f, purchase) {
  if (!Number.isSafeInteger(purchase) || purchase <= 0 || purchase > 999999999)
    return null;
  if (
    ["month", "rate", "spent", "threshold", "minimum", "remaining"].some(
      (k) => f[k]?.status !== "ok",
    )
  )
    return null;
  if (purchase < f.minimum.value || f.spent.value < f.threshold.value) return 0;
  return Math.min(
    Math.floor((purchase * Math.round(f.rate.value * 100)) / 10000),
    f.remaining.value,
  );
}
