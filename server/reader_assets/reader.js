"use strict";

const endpoint = location.pathname + "/events";
const pending = new Map();

// A retry keeps the same ID even when the server committed before the connection broke.
function record(kind, product, done) {
  const event = { kind, event_id: crypto.randomUUID() };
  if (kind === "request") event.product = product;
  const entry = { event, done, sending: false, attempts: 0 };
  pending.set(event.event_id, entry);
  deliver(entry);
  return entry;
}

async function deliver(entry) {
  if (entry.sending || !pending.has(entry.event.event_id)) return;
  entry.sending = true;
  entry.attempts++;
  try {
    const response = await fetch(endpoint, {
      method: "POST", credentials: "omit", keepalive: true,
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(entry.event),
    });
    if (response.status === 204 || (response.status >= 400 && response.status < 500 && response.status !== 429)) {
      pending.delete(entry.event.event_id);
      const outcome = { 204: "sent", 400: "invalid", 404: "closed" };
      entry.done?.(outcome[response.status] || "unavailable");
      return;
    }
  } catch {
    // The request may already have arrived. Keep the original event for the next attempt.
  } finally {
    entry.sending = false;
  }
  entry.done?.("waiting");
  if (entry.attempts < 4) {
    setTimeout(() => deliver(entry), 1000 * 2 ** (entry.attempts - 1));
  }
}

window.addEventListener("online", () => pending.forEach(deliver));
let opened = false;
function countOpen() {
  if (!opened && !document.prerendering && document.visibilityState === "visible") {
    opened = true;
    record("open");
  }
}
document.addEventListener("visibilitychange", countOpen);
document.addEventListener("prerenderingchange", countOpen);
countOpen();

const calculator = document.querySelector("#calculator");
const result = document.querySelector("#result");
const formatWon = value => value.toLocaleString("ko-KR") + "원";
calculator.addEventListener("input", event => {
  event.target.setCustomValidity("");
  result.hidden = true;
});
calculator.addEventListener("submit", event => {
  event.preventDefault();
  const rows = [];
  for (const card of calculator.querySelectorAll("fieldset")) {
    const price = Number(card.dataset.price);
    const coupon = card.querySelector('[name="coupon"]');
    const shipping = card.querySelector('[name="shipping"]');
    for (const input of [coupon, shipping]) {
      if (!/^[0-9]{1,9}$/.test(input.value)) {
        input.setCustomValidity("0원 이상의 정수를 입력해 주세요.");
        input.reportValidity();
        return;
      }
    }
    if (Number(coupon.value) > price) {
      coupon.setCustomValidity("쿠폰 할인액은 상품 금액 이내로 입력해 주세요.");
      coupon.reportValidity();
      return;
    }
    rows.push({ name: card.querySelector("legend").textContent, total: price - Number(coupon.value) + Number(shipping.value) });
  }
  const [low, high] = rows.slice().sort((a, b) => a.total - b.total);
  const difference = high.total - low.total;
  document.querySelector("#winner").textContent = difference
    ? low.name + "에서 " + formatWon(difference) + " 더 저렴해요."
    : "두 곳 모두 " + formatWon(low.total) + "이에요.";
  const totals = document.querySelector("#totals");
  totals.replaceChildren();
  for (const row of rows) {
    const name = document.createElement("dt");
    const amount = document.createElement("dd");
    name.textContent = row.name;
    amount.textContent = formatWon(row.total);
    totals.append(name, amount);
  }
  result.hidden = false;
  record("calculate");
});

const suggestion = document.querySelector("#suggestion");
const product = document.querySelector("#product");
const send = suggestion.querySelector("button");
const feedback = document.querySelector("#feedback");
let waitingRequest;
suggestion.addEventListener("submit", event => {
  event.preventDefault();
  send.disabled = true;
  feedback.textContent = "상품 요청을 보내고 있어요.";
  if (waitingRequest) {
    deliver(waitingRequest);
    return;
  }
  product.readOnly = true;
  waitingRequest = record("request", product.value.trim(), status => {
    send.disabled = false;
    if (status === "waiting") {
      send.textContent = "같은 요청 다시 보내기";
      feedback.textContent = "연결을 기다리고 있어요. 이 페이지에서 다시 보낼 수 있어요.";
      return;
    }
    send.textContent = "이 상품 비교 요청하기";
    product.readOnly = false;
    waitingRequest = undefined;
    if (status === "sent") {
      product.value = "";
      feedback.textContent = "요청을 받았어요. 다음 비교 후보에 담았어요.";
    } else if (status === "closed") {
      feedback.textContent = "이 비교표가 닫혔어요. 블로그에서 최신 링크를 확인해 주세요.";
    } else if (status === "unavailable") {
      feedback.textContent = "요청을 받지 못했어요. 블로그의 비교표 링크를 다시 열어 주세요.";
    } else {
      feedback.textContent = "요청을 받지 못했어요. 링크나 개인정보 없이 상품명과 규격을 2~64자로 입력해 주세요.";
    }
  });
});
