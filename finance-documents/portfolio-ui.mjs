import {
  providers,
  publicProducts,
  officialProduct,
  categories,
  cardFieldsFor,
  columns,
  holdings,
  startPortfolio,
  comparison,
  matchCandidates,
  confirmMatch,
  nextSources,
  unsupportedGaps,
  missingFields,
  acceptBatch,
  readPortfolio,
  parseSelection,
} from "./portfolio.mjs";
const periodFormat = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Seoul",
  year: "numeric",
  month: "2-digit",
});
let month = periodFormat.format(new Date());
let state = startPortfolio(month),
  active = false,
  demo = false,
  extra = null,
  category = "카페",
  amount = 20000,
  selection = null,
  pending = null;
const root = document.querySelector("#app"),
  msg = document.querySelector("#message");
function el(tag, text, cl) {
  const n = document.createElement(tag);
  if (text !== null && text !== undefined) n.textContent = text;
  if (cl) n.className = cl;
  return n;
}
function btn(title, fn, cl) {
  const n = el("button", title, cl);
  n.onclick = fn;
  return n;
}
function anchor(title, url) {
  const n = el("a", title, "btn");
  n.href = url;
  n.target = "_blank";
  n.rel = "noopener noreferrer";
  return n;
}
const native = () =>
  new URL(document.baseURI).origin === "https://documents.pobi.invalid";
let sealed = null,
  fileRequest = null;
let screenToken = null;
let screenRows = null;
const acknowledgements = new Map(),
  launches = new Set();
const filePicker = document.querySelector("#sourcefile");
function originLink(id, title) {
  if (native()) {
    const n = el("a", title, "btn");
    n.href = "https://sources.pobi.invalid/" + id;
    return n;
  }
  return anchor(
    title,
    id === "pdf" ? "index.html" : (providers[id] ?? publicProducts[id]).web,
  );
}
const money = (n) => n.toLocaleString("ko-KR") + "원";
function displayField(key, value) {
  if (key.endsWith(" 할인율")) return value + "%";
  return typeof value === "number" ? money(value) : value;
}
function reset() {
  screenToken = screenRows = null;
  fileRequest = null;
  filePicker.value = "";
  sealed = null;
  acknowledgements.clear();
  launches.clear();
  state = startPortfolio(month);
  active = false;
  demo = false;
  extra = selection = pending = null;
  category = "카페";
  amount = 20000;
  msg.textContent = "";
  paint();
}
function opened(source) {
  screenToken = screenRows = null;
  if (native()) launches.add(source);
  state.attempts.set(
    source,
    native()
      ? "출처 열기 요청 · 자료 미수신"
      : source === "toss"
        ? "토스 공식 웹 안내 · 자료 미수신"
        : "공식 웹 열기 요청 · 자료 미수신",
  );
  selection = source;
  pending = null;
  // Let the system receive the original link click before refreshing the DOM.
  setTimeout(paint, 0);
}
window.pobiSourceOpened = (source, route) => {
  if (
    !Object.hasOwn(providers, source) ||
    !["app", "web", "missing", "failed"].includes(route)
  )
    return;
  if (!launches.has(source)) return;
  if (sealed) {
    acknowledgements.set(source, route);
    return;
  }
  if (!active || demo) return;
  launches.delete(source);
  state.attempts.set(
    source,
    {
      app: "설치 앱 열림 · 자료 미수신",
      web: "공식 웹 주소 열림 · 자료 미수신",
      missing: "앱 없음 · 공식 조회 가능",
      failed: "열기 실패 · 다시 시도 가능",
    }[route],
  );
  paint();
};
function markedLink(source, label) {
  const link = originLink(source, label);
  link.addEventListener("click", () => {
    active = true;
    opened(source);
  });
  return link;
}
function exampleBatch({ source }) {
  const base = {
    kind: "card",
    issuer: "현대카드",
    name: "가상 데일리",
    role: "본인",
    proof: "example-H1",
  };
  const other = {
    kind: "card",
    issuer: "우리카드",
    name: "가상 베이직",
    role: "본인",
    proof: "example-W1",
  };
  const p = {
    kind: "policy",
    issuer: "삼성생명",
    name: "가상 안심보험",
    role: "계약자",
    proof: "example-P1",
  };
  const card = {
    기준월: month,
    "카페 할인율": 10,
    "온라인 쇼핑 할인율": 1,
    "온라인 쇼핑 건당 최소 결제금액": 0,
    "남은 온라인 쇼핑 할인 한도": 3000,
    "필요 전월 실적": 300000,
    "확인된 전월 실적": 374000,
    "건당 최소 결제금액": 1000,
  };
  const ins = {
    "월 보험료": 37000,
    갱신일: "2027-11-30",
    "보장 항목": "골절진단비",
    "지급 조건": "약관상 골절 진단",
    "보장 한도": 300000,
  };
  if (source === "toss")
    return {
      rows: [
        { ...base, values: card },
        {
          ...other,
          values: {
            ...card,
            "온라인 쇼핑 할인율": 5,
            "카페 할인율": 2,
            "남은 카페 할인 한도": 5000,
          },
        },
        { ...p, values: ins },
      ],
      complete: ["card"],
    };
  if (source === "policyWeb")
    return {
      rows: [
        p,
        {
          kind: "policy",
          issuer: "가상 B보험",
          name: "가상 건강보험",
          role: "피보험자",
          proof: "example-P2",
          values: { "보장 항목": "골절진단비" },
        },
      ],
      complete: ["policy"],
    };
  if (source === "hyundai")
    return {
      rows: [
        { ...base, values: { 기준월: month, "남은 카페 할인 한도": 1800 } },
      ],
    };
  return null;
}
function cardFields(item, box) {
  const val = comparison(item, amount, month, category);
  box.append(
    el("strong", val === null ? "예상 할인 미확인" : money(val) + " 예상 할인"),
  );
}
function rowsPanel(kind, items) {
  const box = el("section", null, "section");
  box.append(el("h2", kind === "card" ? "내 카드 비교" : "내 보험 비교"));
  if (!items.length) {
    const confirmed = [...state.batches.values()].some((b) =>
      b.complete.has(kind),
    );
    box.append(
      el(
        "p",
        confirmed ? "이 조회 범위에서 확인된 항목 0건" : "보유 목록 미확인",
        "sub",
      ),
    );
    return box;
  }
  if (kind === "card") {
    const select = el("select");
    select.setAttribute("aria-label", "혜택 비교 업종");
    for (const c of categories) {
      const option = el("option", c);
      option.value = c;
      select.append(option);
    }
    select.value = category;
    select.onchange = () => {
      category = select.value;
      paint();
    };
    const label = el("label", " 결제 예정액 ");
    box.append(select);
    const input = el("input", null, "amount");
    input.inputMode = "numeric";
    input.value = String(amount ?? "");
    input.setAttribute("aria-label", category + " 결제 예정액");
    input.oninput = () => {
      amount = /^[1-9]\d{0,8}$/.test(input.value) ? Number(input.value) : null;
      for (const [i, n] of [...box.querySelectorAll(".forecast")].entries()) {
        n.replaceChildren();
        cardFields(items[i], n);
      }
    };
    label.append(input, document.createTextNode(" 원"));
    box.append(label);
  }
  for (const item of items) {
    const row = el("article", null, "item");
    row.append(
      el("h3", item.name),
      el(
        "small",
        item.issuer +
          " · " +
          (item.role ? item.role + " · " : "") +
          [...item.sources].map((s) => providers[s].name).join(" + "),
      ),
    );
    if (kind === "card") {
      const discount = el("div", null, "forecast");
      cardFields(item, discount);
      row.append(discount);
    }
    const publicTerms = officialProduct(item);
    if (publicTerms) {
      const ref = el("div", null, "public-terms");
      ref.append(
        el("strong", "공식 상품 조건"),
        el("p", publicTerms.summary),
        originLink(publicTerms.id, "상품설명 원문"),
        el("small", " 확인일 " + publicTerms.checked),
      );
      row.append(ref);
    }
    const facts = el("details");
    facts.append(
      el("summary", kind === "card" ? "혜택 조건과 출처" : "보장 조건과 출처"),
    );
    const lines =
      kind === "card"
        ? cardFieldsFor(category).map((k) => [k, item])
        : columns.policy.slice(0, 2).map((k) => [k, item]);
    if (kind === "policy") {
      for (const rider of item.coverages.size
        ? item.coverages.values()
        : [item]) {
        lines.push(...columns.policy.slice(2).map((k) => [k, rider]));
      }
    }
    for (const [key, origin] of lines) {
      const field = origin.values[key];
      const shown = field
        ? displayField(key, field.value) +
          " · " +
          providers[field.source].name +
          (!field.fresh ? " · 기준월 재확인" : "")
        : origin.conflicts.has(key)
          ? "출처 간 값이 다름"
          : "미확인";
      facts.append(el("p", key + " · " + shown, "sub"));
    }
    if (kind === "policy") {
      if (item.coverages.size)
        row.append(
          el("p", [...item.coverages.values()].map((r) => r.name).join(" · ")),
        );
    }
    row.append(facts);
    box.append(row);
  }
  return box;
}
function drawImport(source) {
  const group = el("section", null, "section");
  group.append(
    el("h2", providers[source].name + " 조회 표 가져오기"),
    el(
      "p",
      "조회 결과에서 복사할 수 있는 표나 ‘항목명: 값’ 형식의 내용을 붙여넣으세요. 기기에서 상품명과 비교 항목만 골라 읽어요.",
      "sub",
    ),
  );
  const area = el("textarea");
  area.placeholder = "카드사·카드명 또는 보험사·상품명 열이 있는 표";
  area.autocomplete = "off";
  area.spellcheck = false;
  area.setAttribute("aria-label", "복사한 조회 표");
  const action = btn("표 확인", () => {
    try {
      preview(source, area.value);
    } catch (e) {
      area.value = "";
      msg.textContent = e.message;
    }
  });
  if (!pending) {
    group.append(
      area,
      action,
      btn("조회 표 파일 선택", () => {
        fileRequest = { source };
        filePicker.value = "";
        filePicker.click();
      }),
    );
  } else {
    const info = pending.batch.rows;
    for (const [kind, label] of [
      ["card", "카드"],
      ["policy", "보험"],
    ]) {
      if (
        !info.some((r) => r.kind === kind) ||
        !(
          source === "toss" ||
          source === (kind === "card" ? "cardWeb" : "policyWeb")
        )
      )
        continue;
      const check = el("input");
      check.type = "checkbox";
      check.checked = pending.batch.complete.includes(kind);
      check.onchange = () => {
        pending.batch.complete = pending.batch.complete.filter(
          (k) => k !== kind,
        );
        if (check.checked) pending.batch.complete.push(kind);
      };
      const tag = el("label");
      tag.append(
        check,
        document.createTextNode(
          " 이 출처에 표시된 " + label + " 목록 전체를 가져왔어요",
        ),
      );
      group.append(tag);
    }
    group.append(
      el(
        "p",
        info.length +
          "개 항목 · " +
          info
            .slice(0, 4)
            .map((r) => r.name)
            .join(", "),
      ),
      btn(
        "선택한 표 반영",
        () => {
          acceptBatch(state, source, pending.batch);
          pending = selection = null;
          msg.textContent =
            "사용자가 제공한 표를 반영했어요. 다른 미조회 항목이 있을 수 있어요.";
          paint();
        },
        "primary",
      ),
    );
  }
  group.append(
    btn("닫기", () => {
      pending = selection = null;
      paint();
    }),
  );
  return group;
}
function preview(source, raw) {
  const parsed = parseSelection(raw, source),
    dry = startPortfolio(month);
  acceptBatch(dry, source, parsed);
  pending = {
    source,
    batch: { rows: dry.batches.get(source).rows, complete: [] },
  };
  msg.textContent = "";
  paint();
}

function screenPickerLink() {
  const link = el("a", "목록 화면 선택", "btn");
  const path = "https://sources.pobi.invalid/screen/";
  link.href = path;
  link.addEventListener("click", () => {
    const hex = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte =>
      byte.toString(16).padStart(2, "0"),
    ).join("");
    const token = [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16),
      hex.slice(16, 20), hex.slice(20)].join("-");
    link.href = path + token;
    screenToken = token;
    screenRows = null;
    root.querySelector(".screen-candidates")?.remove();
    msg.textContent = "카드 또는 보험 목록 이미지 한 장을 선택하세요.";
  });
  return link;
}

window.pobiScreenRead = (token, status, rows) => {
  if (!screenToken || token !== screenToken || sealed || document.hidden || demo) return;
  screenToken = screenRows = null;
  if (status === "cancelled") {
    msg.textContent = "화면 선택을 취소했어요.";
    paint();
    return;
  }
  if (status !== "read" || !Array.isArray(rows) || !rows.length) {
    msg.textContent = "확인 필요 · 기관과 상품을 함께 읽을 수 있는 목록 화면을 선택해 주세요.";
    paint();
    return;
  }
  try {
    const dry = startPortfolio(month);
    acceptBatch(dry, "selectedScreen", { rows, complete: [] });
    screenRows = dry.batches.get("selectedScreen").rows;
    active = true;
    pending = selection = null;
    msg.textContent = "";
    paint();
    root.querySelector(".screen-candidates")?.scrollIntoView({ block: "start" });
  } catch {
    msg.textContent = "확인 필요 · 읽은 항목을 구분할 수 없어요.";
    paint();
  }
};

function screenReview() {
  const group = el("section", null, "section screen-candidates");
  group.append(el("h2", "화면에서 읽은 후보"), el("p", "내가 보유한 항목만 선택하세요. 화면 밖의 상품과 조건은 미확인으로 남아요.", "sub"));
  const apply = btn("선택한 항목 반영", () => {
    const selected = choices.filter(x => x.box.checked).map(x => x.row);
    if (!selected.length) return;
    acceptBatch(state, "selectedScreen", { rows: selected, complete: [] });
    screenRows = null;
    msg.textContent = selected.length + "개 항목을 비교에 반영했어요.";
    paint();
  }, "primary");
  apply.disabled = true;
  const choices = screenRows.map(row => {
    const label = el("label");
    const box = el("input");
    box.type = "checkbox";
    box.onchange = () => {
      apply.disabled = !choices.some(({ box }) => box.checked);
    };
    label.append(box, document.createTextNode(" " + (row.kind === "card" ? "카드" : "보험") + " · " + row.issuer + " · " + row.name));
    group.append(label);
    for (const [key, value] of Object.entries(row.values))
      group.append(el("p", key + " · " + displayField(key, value), "sub"));
    return { box, row };
  });
  group.append(apply, btn("후보 버리기", () => {
    screenRows = null;
    msg.textContent = "";
    paint();
  }));
  return group;
}
filePicker.onchange = async () => {
  const request = fileRequest,
    file = filePicker.files?.[0];
  filePicker.value = "";
  if (!request || !file) return;
  try {
    if (document.hidden)
      await new Promise((resolve) => {
        const shown = () => {
          if (!document.hidden) {
            document.removeEventListener("visibilitychange", shown);
            resolve();
          }
        };
        document.addEventListener("visibilitychange", shown);
      });
    if (sealed) await resume();
    if (file.size > 400000)
      throw Error("400KB 이하의 조회 자료를 선택해 주세요.");
    const content = await file.text();
    if (
      request === fileRequest &&
      active &&
      !demo &&
      !sealed &&
      selection === request.source
    )
      preview(selection, content);
  } catch (e) {
    if (request === fileRequest && !sealed) msg.textContent = e.message;
  } finally {
    if (request === fileRequest) fileRequest = null;
  }
};
function paint() {
  if (sealed) return;
  month = periodFormat.format(new Date());
  state.month = month;
  root.replaceChildren();
  if (!active) {
    const intro = el("section", null, "section");
    intro.append(
      el("h2", "토스에서 시작"),
      el(
        "p",
        native() && window.pobiCanPickScreen
          ? "토스에서 내 카드나 보험 목록을 캡처한 뒤 돌아오세요. ‘목록 화면 선택’에서 사진 한 장을 고르면 이 iPhone에서 읽어요."
          : "연결한 카드와 보험을 확인하세요. 개인 목록을 직접 받는 토스 연동은 아직 연결되지 않았어요.",
        "sub",
      ),
    );
    const actions = el("div", null, "actions");
    actions.append(
      markedLink(
        "toss",
        native() ? "토스 열고 조회 시작" : "토스 공식 안내 열기",
      ),
      btn("토스 없이 공식 웹으로", () => {
        active = true;
        state.attempts.set("toss", "건너뜀");
        paint();
      }),
      btn("예시 비교 보기", async () => {
        active = true;
        demo = true;
        await readPortfolio(state, exampleBatch);
        paint();
      }),
    );
    if (native() && window.pobiCanPickScreen) actions.append(screenPickerLink());
    intro.append(actions);
    root.append(intro);
    return;
  }
  const items = holdings(state);
  root.append(
    el(
      "p",
      demo
        ? "합성 자료 예시 · 실제 계정과 분리"
        : "내 조회 · 내가 확인한 자료를 기기에서 비교",
      "summary",
    ),
  );
  if (!demo && native() && window.pobiCanPickScreen) {
    root.append(screenPickerLink());
    if (screenRows) root.append(screenReview());
  }
  const grid = el("div", null, "grid");
  grid.append(
    rowsPanel(
      "card",
      items.filter((i) => i.kind === "card"),
    ),
    rowsPanel(
      "policy",
      items.filter((i) => i.kind === "policy"),
    ),
  );
  root.append(grid);
  const coverage = new Map();
  for (const i of items.filter((i) => i.kind === "policy")) {
    for (const [k, rider] of i.coverages) {
      const group = coverage.get(k) ?? { name: rider.name, set: new Set() };
      group.set.add(i.key);
      coverage.set(k, group);
    }
  }
  for (const { name: cover, set } of coverage.values())
    if (set.size > 1)
      root.append(
        el(
          "p",
          cover +
            " · " +
            set.size +
            "개 기록에서 발견. 같은 계약인지, 지급 조건이 겹치는지 확인하세요.",
          "summary",
        ),
      );
  for (const [left, right] of matchCandidates(items)) {
    const line = el(
      "p",
      left.issuer +
        " " +
        left.name +
        " · " +
        [...left.sources, ...right.sources]
          .map((k) => providers[k].name)
          .join(" / ") +
        " ",
    );
    line.append(
      btn("동일 항목으로 확인", () => {
        confirmMatch(state, left, right);
        paint();
      }),
    );
    root.append(line);
  }
  const sources = el("section", null, "section");
  sources.append(el("h2", "보완할 조회"));
  const needs = nextSources(state, category);
  if (extra && !needs.some((x) => x.source === extra))
    needs.push({ source: extra, needs: ["보유 목록 추가 확인"] });
  const unsupported = unsupportedGaps(state, category);
  for (const i of unsupported) {
    sources.append(
      el(
        "p",
        i.issuer +
          " · 지원 경로 미등록 · " +
          missingFields(i, category).join(" · "),
        "sub",
      ),
    );
  }
  if (!needs.length && !unsupported.length)
    sources.append(el("p", "확인된 범위에서 더 필요한 조회가 없어요.", "sub"));
  for (const n of needs) {
    const row = el("div", null, "item");
    row.append(
      el("strong", providers[n.source].name),
      el("div", n.needs.join(" · "), "sub"),
    );
    if (!demo) {
      const acts = el("div", null, "actions");
      acts.append(
        markedLink(n.source, "조회 열기"),
        btn("조회 표 가져오기", () => {
          selection = n.source;
          pending = null;
          paint();
        }),
      );
      row.append(acts);
    }
    sources.append(row);
  }
  if (!demo) {
    const select = el("select");
    select.setAttribute("aria-label", "추가 카드사");
    for (const id of ["hyundai", "woori", "shinhan"]) {
      const op = el("option", providers[id].name);
      op.value = id;
      select.append(op);
    }
    const more = el("details");
    more.append(
      el("summary", "빠진 카드사 추가"),
      select,
      btn("추가", () => {
        extra = select.value;
        paint();
      }),
    );
    sources.append(more);
  }
  root.append(sources);
  if (!demo && selection) {
    root.append(drawImport(selection));
  }
  const history = el("section", null, "section");
  history.append(el("h2", "출처별 상태"));
  for (const [id, status] of state.attempts) {
    const row = el("p", providers[id].name + " · " + status + " ");
    if (!demo && id === "toss")
      row.append(
        markedLink(id, native() ? "토스 다시 열기" : "토스 공식 안내 열기"),
        btn("토스 표 가져오기", () => {
          selection = id;
          pending = null;
          paint();
        }),
      );
    history.append(row);
  }
  root.append(history);
  const actions = el("div", null, "actions");
  actions.append(
    originLink("pdf", "보조 자료로 PDF 대조"),
    btn(demo ? "예시 닫기" : "조회 끝내고 비우기", reset),
  );
  root.append(actions);
}
// Keep cleartext out of the background DOM. The encrypted copy and its
// non-exportable key live only in this view and are discarded when it closes.
function suspend() {
  screenToken = screenRows = null;
  document.body.classList.add("masked");
  if (!active || sealed) return;
  const snapshot = {
    batches: [...state.batches].map(([id, b]) => [
      id,
      { rows: b.rows, complete: [...b.complete] },
    ]),
    attempts: [...state.attempts],
    links: [...state.links],
    demo,
    extra,
    amount,
    category,
    selection,
  };
  const bytes = new TextEncoder().encode(JSON.stringify(snapshot));
  const ticket = {};
  sealed = ticket;
  state = startPortfolio(month);
  active = demo = false;
  extra = selection = pending = null;
  amount = null;
  root.replaceChildren();
  msg.textContent = "";
  ticket.result = (async () => {
    try {
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const key = await crypto.subtle.generateKey(
        { name: "AES-GCM", length: 256 },
        false,
        ["encrypt", "decrypt"],
      );
      return {
        key,
        iv,
        data: await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, bytes),
      };
    } finally {
      bytes.fill(0);
    }
  })().catch(() => null);
}
async function resume() {
  if (document.hidden) return;
  document.body.classList.remove("masked");
  const ticket = sealed;
  if (!ticket) return;
  try {
    const box = await ticket.result;
    if (!box) throw Error();
    const plain = new Uint8Array(
      await crypto.subtle.decrypt(
        { name: "AES-GCM", iv: box.iv },
        box.key,
        box.data,
      ),
    );
    let saved;
    try {
      saved = JSON.parse(new TextDecoder().decode(plain));
    } finally {
      plain.fill(0);
    }
    if (
      ticket !== sealed ||
      document.hidden ||
      document.body.classList.contains("masked")
    )
      return;
    state = startPortfolio(month);
    for (const [id, b] of saved.batches)
      state.batches.set(id, { rows: b.rows, complete: new Set(b.complete) });
    state.attempts = new Map(saved.attempts);
    state.links = new Map(saved.links);
    active = true;
    ({ demo, extra, amount, category, selection } = saved);
    sealed = null;
    for (const [source, route] of acknowledgements)
      window.pobiSourceOpened(source, route);
    acknowledgements.clear();
    paint();
  } catch {
    if (ticket === sealed) {
      reset();
      msg.textContent = "조회 내용을 복구할 수 없어 비웠어요.";
    }
  }
}
window.pobiPortfolioBackground = suspend;
window.pobiPortfolioForeground = resume;
document.addEventListener("visibilitychange", () =>
  document.hidden ? suspend() : resume(),
);
window.addEventListener("pagehide", reset);
paint();
