// Only explicit, issuer-scoped identity evidence may join different sources.
import sources from "../mobile/assets/finance/sources.json" with { type: "json" };
const entries = Object.entries(sources);
export const providers = Object.freeze({
  ...Object.fromEntries(entries.filter(([, s]) => s.type !== "publicProduct")),
  selectedScreen: { name: "내가 선택한 화면" },
});
export const publicProducts = Object.freeze(
  Object.fromEntries(entries.filter(([, s]) => s.type === "publicProduct")),
);
export function officialProduct(item) {
  if (item.kind !== "card") return null;
  const key = (s) => s.normalize("NFKC").replace(/\s+/gu, "").toLowerCase();
  const issuer = key(item.issuer);
  const short = (name) => {
    const n = key(name);
    return n.startsWith(issuer) ? n.slice(issuer.length) : n;
  };
  for (const [id, product] of Object.entries(publicProducts)) {
    if (
      key(product.issuer) === issuer &&
      short(product.name) === short(item.name)
    )
      return { id, ...product };
  }
  return null;
}
export const inventories = { card: "cardWeb", policy: "policyWeb" };
const sharedTerms = ["기준월", "필요 전월 실적", "확인된 전월 실적"];
export const categories = ["카페", "온라인 쇼핑", "대중교통"];
function benefitTerms(category) {
  return {
    rate: category + " 할인율",
    min:
      category === "카페"
        ? "건당 최소 결제금액"
        : category + " 건당 최소 결제금액",
    cap: "남은 " + category + " 할인 한도",
  };
}
export function cardFieldsFor(category = "카페") {
  if (!categories.includes(category)) return [];
  return [...sharedTerms, ...Object.values(benefitTerms(category))];
}
export const columns = {
  card: [...new Set(categories.flatMap(cardFieldsFor))],
  policy: ["월 보험료", "갱신일", "보장 항목", "지급 조건", "보장 한도"],
};
const noPrivateNumbers = (s) =>
  typeof s === "string" &&
  s.length > 0 &&
  s.length <= 70 &&
  !/[\u0000-\u001f<>]/u.test(s) &&
  !/(?:\d[\s-]*){7,}|@/u.test(s);
function cleanValue(key, v) {
  if (
    [
      "월 보험료",
      "보장 한도",
      "필요 전월 실적",
      "확인된 전월 실적",
      "건당 최소 결제금액",
      "남은 카페 할인 한도",
    ].includes(key) ||
    key.endsWith("건당 최소 결제금액") ||
    key.endsWith("할인 한도")
  ) {
    const m = String(v).match(
      /^(0|[1-9]\d{0,9}|[1-9]\d{0,2}(?:,\d{3}){1,3})\s*원?$/u,
    );
    return m ? Number(m[1].replaceAll(",", "")) : null;
  }
  if (key.endsWith(" 할인율")) {
    const m = String(v).match(/^(\d{1,2}(?:\.\d{1,2})?|100)\s*%?$/u);
    return m ? Number(m[1]) : null;
  }
  if (key === "기준월") return /^20\d{2}-(0[1-9]|1[012])$/u.test(v) ? v : null;
  if (key === "갱신일") {
    if (!/^20\d{2}-\d{2}-\d{2}$/u.test(v)) return null;
    const d = new Date(v + "T00:00:00Z");
    return Number.isFinite(+d) && d.toISOString().startsWith(v + "T")
      ? v
      : null;
  }
  return noPrivateNumbers(v) ? v : null;
}
const norm = (s) => s.replace(/\s+/gu, "");
const issuerKey = (name) =>
  Object.keys(providers).find(
    (k) =>
      !["toss", "cardWeb", "policyWeb", "selectedScreen"].includes(k) &&
      norm(providers[k].name) === norm(name),
  );
export function comparison(item, purchase, month, category = "카페") {
  if (!categories.includes(category)) return null;
  // These products have merchant, payment-method or frequency exceptions
  // that a personal spend/limit table alone does not resolve.
  if (officialProduct(item)) return null;
  const { min, cap, rate } = benefitTerms(category);
  const v = (k) => item.values[k]?.value;
  if (
    !Number.isSafeInteger(purchase) ||
    purchase <= 0 ||
    purchase > 999999999 ||
    cardFieldsFor(category).some(
      (k) => v(k) == null || !item.values[k].fresh,
    ) ||
    v("기준월") !== month
  )
    return null;
  if (v("확인된 전월 실적") < v("필요 전월 실적") || purchase < v(min))
    return 0;
  return Math.min(
    v(cap),
    Math.floor((purchase * Math.round(v(rate) * 100)) / 10000),
  );
}
export function startPortfolio(month) {
  return { month, batches: new Map(), attempts: new Map(), links: new Map() };
}
function sourceAccepts(source, row) {
  if (source === "toss" || source === "selectedScreen") return true;
  if (source === inventories[row.kind]) return true;
  return (
    issuerKey(row.issuer) === source &&
    (source === "samsungLife" ? row.kind === "policy" : row.kind === "card")
  );
}
export function acceptBatch(state, source, batch) {
  if (
    !Object.hasOwn(providers, source) ||
    !Array.isArray(batch?.rows) ||
    batch.rows.length > 300
  )
    throw Error("목록 형식을 확인해 주세요.");
  const rows = batch.rows.map((row, index) => {
    if (
      !Object.hasOwn(columns, row?.kind) ||
      !noPrivateNumbers(row.issuer) ||
      !noPrivateNumbers(row.name) ||
      !sourceAccepts(source, row)
    )
      throw Error("출처와 항목이 맞지 않아 반영하지 않았어요.");
    const values = {};
    for (const key of columns[row.kind]) {
      const value = cleanValue(key, row.values?.[key] ?? "");
      if (value !== null && value !== "") values[key] = value;
    }
    const role = source !== "selectedScreen" && ["본인", "가족", "계약자", "피보험자"].includes(row.role)
      ? row.role
      : null;
    const proof =
      typeof row.proof === "string" &&
      /^[a-zA-Z][a-zA-Z0-9_-]{2,63}$/.test(row.proof) &&
      role
        ? row.proof
        : null;
    return {
      kind: row.kind,
      issuer: row.issuer,
      name: row.name,
      values,
      role,
      proof,
      source,
      index,
    };
  });
  const complete = new Set(
    (Array.isArray(batch.complete) ? batch.complete : []).filter(
      (k) =>
        Object.hasOwn(inventories, k) &&
        (source === "toss" || inventories[k] === source),
    ),
  );
  // A failed/partial retry must not erase an earlier result. A source importer
  // submits a cumulative snapshot, or reports no fresh evidence at all.
  if (!rows.length && !complete.size) return false;
  const old = state.batches.get(source);
  if (old) {
    // Distinct unkeyed observations from one response may be identical twins.
    // Preserve their multiplicity across retries without inventing identity.
    const token = (r) =>
      JSON.stringify([r.kind, r.issuer, r.role, r.proof, r.name, r.values]);
    const counts = new Map();
    for (const r of rows) counts.set(token(r), (counts.get(token(r)) ?? 0) + 1);
    for (const r of old.rows) {
      if (complete.has(r.kind)) continue;
      const key = token(r),
        n = counts.get(key) ?? 0;
      if (n) counts.set(key, n - 1);
      else rows.push(r);
    }
  }
  state.batches.set(source, {
    rows,
    complete: new Set([...(old?.complete ?? []), ...complete]),
  });
  state.attempts.set(source, "자료 반영");
  return true;
}
const coverageFields = ["보장 항목", "지급 조건", "보장 한도"];
function reconcile(target, field, value, source, fresh) {
  const prior = target.values[field];
  if (!prior || (!prior.fresh && fresh)) {
    target.values[field] = { value, source, fresh };
    target.conflicts.delete(field);
  } else if (prior.fresh === fresh && prior.value !== value) {
    target.values[field] = { value: null, source: null, fresh };
    target.conflicts.add(field);
  }
}
export function holdings(state) {
  const result = new Map();
  for (const [source, batch] of state.batches) {
    const occurrences = new Map();
    for (const row of batch.rows) {
      const weak = JSON.stringify([
        source,
        row.kind,
        row.issuer,
        row.name,
        row.role,
        row.values,
      ]);
      const n = occurrences.get(weak) ?? 0;
      occurrences.set(weak, n + 1);
      const token = row.proof
        ? JSON.stringify([row.kind, norm(row.issuer), row.role, row.proof])
        : JSON.stringify([weak, n]);
      const key = state.links.get(token) ?? token;
      const item = result.get(key) ?? {
        ...row,
        key,
        tokens: new Set(),
        sources: new Set(),
        values: {},
        conflicts: new Set(),
        coverages: new Map(),
      };
      item.tokens.add(token);
      item.sources.add(source);
      item.role ??= row.role;
      item.proof ??= row.proof;
      for (const [field, value] of Object.entries(row.values)) {
        if (row.kind === "policy" && coverageFields.includes(field)) {
          const name = row.values["보장 항목"];
          if (!name) continue;
          const key = norm(name),
            group = item.coverages.get(key) ?? {
              name,
              values: {},
              conflicts: new Set(),
            };
          reconcile(
            group,
            field,
            field === "보장 항목" ? group.name : value,
            source,
            true,
          );
          item.coverages.set(key, group);
        } else {
          reconcile(
            item,
            field,
            value,
            source,
            row.kind !== "card" || row.values["기준월"] === state.month,
          );
        }
      }
      result.set(key, item);
    }
  }
  for (const item of result.values()) {
    for (const field of item.conflicts) delete item.values[field];
    for (const rider of item.coverages.values())
      for (const field of rider.conflicts) delete rider.values[field];
    if (item.coverages.size === 1) {
      const rider = item.coverages.values().next().value;
      Object.assign(item.values, rider.values);
      for (const field of rider.conflicts) item.conflicts.add(field);
    }
  }
  return [...result.values()];
}
export function canMatch(a, b) {
  return (
    a.key !== b.key &&
    a.kind === b.kind &&
    norm(a.issuer) === norm(b.issuer) &&
    norm(a.name) === norm(b.name) &&
    !(a.role && b.role && a.role !== b.role) &&
    !(a.proof && b.proof && a.proof !== b.proof) &&
    ![...a.sources].some((s) => b.sources.has(s))
  );
}
export function matchCandidates(items) {
  const groups = new Map();
  for (const item of items) {
    const key = JSON.stringify([item.kind, norm(item.issuer), norm(item.name)]);
    const group = groups.get(key) ?? [];
    group.push(item);
    groups.set(key, group);
  }
  const pairs = [];
  for (const group of groups.values()) {
    if (group.length < 2) continue;
    const overlaps = (left, right) =>
      [...left.sources].some((s) => right.sources.has(s));
    for (const [i, a] of group.entries()) {
      for (const b of group.slice(i + 1)) {
        if (!canMatch(a, b)) continue;
        const ambiguous = group.some(
          (other) =>
            other !== a &&
            other !== b &&
            ((overlaps(a, other) && canMatch(other, b)) ||
              (overlaps(b, other) && canMatch(a, other))),
        );
        if (!ambiguous) pairs.push([a, b]);
      }
    }
  }
  return pairs;
}
export function confirmMatch(state, a, b) {
  if (
    !matchCandidates(holdings(state)).some(
      ([x, y]) =>
        (x.key === a.key && y.key === b.key) ||
        (x.key === b.key && y.key === a.key),
    )
  )
    return false;
  const key = a.key;
  for (const token of [...a.tokens, ...b.tokens]) state.links.set(token, key);
  return true;
}
export function missingFields(item, category = "카페") {
  if (item.kind === "card")
    return cardFieldsFor(category).filter((k) => !item.values[k]?.fresh);
  return columns.policy.filter((k) =>
    coverageFields.includes(k)
      ? !item.coverages.size ||
        [...item.coverages.values()].some((r) => !r.values[k])
      : !item.values[k],
  );
}
export function unsupportedGaps(state, category = "카페") {
  return holdings(state).filter(
    (item) => !issuerKey(item.issuer) && missingFields(item, category).length,
  );
}
export function nextSources(state, category = "카페") {
  if (!state.attempts.has("toss") && !state.batches.has("toss"))
    return [{ source: "toss", needs: ["보유 카드", "가입 보험"] }];
  const work = new Map(),
    complete = new Set(
      [...state.batches.values()].flatMap((b) => [...b.complete]),
    );
  const add = (source, needs) => {
    const fields = work.get(source) ?? new Set();
    for (const n of needs) fields.add(n);
    work.set(source, fields);
  };
  for (const [kind, source] of Object.entries(inventories))
    if (!complete.has(kind))
      add(source, [kind === "card" ? "보유 카드 목록" : "보험 주계약 목록"]);
  for (const item of holdings(state)) {
    const key = issuerKey(item.issuer);
    if (!key) continue;
    const gaps = missingFields(item, category);
    if (
      item.kind === "card" &&
      item.values["기준월"]?.value !== state.month &&
      !gaps.includes("기준월")
    )
      gaps.push("기준월");
    if (gaps.length) add(key, gaps);
  }
  return [...work].map(([source, fields]) => ({ source, needs: [...fields] }));
}
// A provider may return a batch only after authorized data delivery.
// Launch acknowledgements and empty/unavailable replies are never batches.
export async function readPortfolio(state, read) {
  const visited = new Set();
  for (;;) {
    const request = nextSources(state).find((r) => !visited.has(r.source));
    if (!request) return;
    visited.add(request.source);
    try {
      const reply = await read(request);
      if (reply?.rows && acceptBatch(state, request.source, reply)) continue;
      state.attempts.set(request.source, "자료 수신 대기");
    } catch {
      state.attempts.set(request.source, "조회 보류");
    }
  }
}
const aliases = {
  보험회사명: "보험사",
  보험회사: "보험사",
  카드사명: "카드사",
  카드회사: "카드사",
  카드상품명: "카드명",
  보험상품명: "보험명",
  계약관계: "관계",
  카드구분: "관계",
  혜택기준월: "기준월",
  특약명: "보장 항목",
};
const recognized = [
  "카드사",
  "보험사",
  "카드명",
  "보험명",
  "상품명",
  "관계",
  ...columns.card,
  ...columns.policy,
];
const fieldName = (s) =>
  aliases[norm(s)] ?? recognized.find((k) => norm(k) === norm(s));
function selectedRow(data, source) {
  const fixed =
    Object.hasOwn(providers, source) &&
    !["toss", "cardWeb", "policyWeb"].includes(source)
      ? providers[source].name
      : null;
  const isPolicy = Boolean(
    data["보험사"] ||
    data["보험명"] ||
    source === "samsungLife" ||
    source === "policyWeb",
  );
  const kind = isPolicy ? "policy" : "card",
    issuer = data[isPolicy ? "보험사" : "카드사"] || fixed;
  const name = data[isPolicy ? "보험명" : "카드명"] || data["상품명"];
  if (!name || !issuer || (data["카드사"] && data["보험사"]))
    throw Error(
      "카드사·카드명 또는 보험사·상품명이 있는 조회 자료가 필요해요.",
    );
  return {
    kind,
    issuer,
    name,
    role: data["관계"],
    values: Object.fromEntries(
      columns[kind]
        .filter((f) => data[f] !== undefined)
        .map((f) => [f, data[f]]),
    ),
  };
}
// Read supported table columns and labelled source text only. A shared excerpt
// provides observations, never proof of identity or of a complete inventory.
export function parseSelection(text, source) {
  if (
    typeof text !== "string" ||
    text.length > 100000 ||
    !Object.hasOwn(providers, source)
  )
    throw Error("조회 자료의 크기와 출처를 확인해 주세요.");
  const lines = text.trim().split(/\r?\n/u);
  const rows = [];
  if (lines.some((l) => l.includes("\t"))) {
    let header;
    for (const line of lines.filter((l) => l.trim())) {
      const cells = line.split("\t").map((s) => s.trim()),
        keys = cells.map(fieldName);
      if (
        keys.some((k) => ["카드명", "보험명", "상품명"].includes(k)) &&
        (keys.includes("카드사") ||
          keys.includes("보험사") ||
          !["toss", "cardWeb", "policyWeb"].includes(source))
      ) {
        const known = keys.filter(Boolean);
        if (new Set(known).size !== known.length)
          throw Error("중복된 열 제목이 있어요.");
        header = keys;
        continue;
      }
      if (!header || cells.length !== header.length)
        throw Error("열 제목을 포함한 조회 표를 선택해 주세요.");
      rows.push(
        selectedRow(
          Object.fromEntries(
            header.flatMap((k, i) => (k ? [[k, cells[i]]] : [])),
          ),
          source,
        ),
      );
    }
  } else {
    let data = {};
    const flush = () => {
      if (Object.keys(data).length) rows.push(selectedRow(data, source));
      data = {};
    };
    for (const line of lines) {
      if (!line.trim()) {
        flush();
        continue;
      }
      const m = line.match(/^([^:：]{1,24})[:：]\s*(.*)$/u);
      if (!m)
        throw Error(
          "열 제목이 있는 표나 ‘항목명: 값’ 형태의 조회 자료가 필요해요.",
        );
      const key = fieldName(m[1].trim());
      if (!key) continue;
      if (Object.hasOwn(data, key))
        throw Error("여러 상품의 조회 자료는 빈 줄로 구분해 주세요.");
      data[key] = m[2].trim();
    }
    flush();
  }
  if (!rows.length)
    throw Error(
      "카드사·카드명 또는 보험사·상품명이 있는 조회 자료가 필요해요.",
    );
  return { rows, complete: [] };
}
