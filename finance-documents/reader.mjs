import { getDocument } from "pdfjs-dist/legacy/build/pdf.mjs";
import { WorkerMessageHandler } from "pdfjs-dist/legacy/build/pdf.worker.mjs";
import { readFields, cafeEstimate, DocumentInputError } from "./fields.mjs";
globalThis.pdfjsWorker = { WorkerMessageHandler };
const $ = (id) => document.getElementById(id);
const names = { card: "현대카드 명세서", policy: "보험증권" };
const kinds = Object.keys(names);
const storageKey = "pobi.document.review.1";
const maxBytes = 8 * 1024 * 1024;
const slots = {};
const original = $("original");
let drawing,
  renderVersion = 0;
function fresh() {
  return { id: crypto.randomUUID(), paused: false, accepted: {}, waiting: {} };
}
function recover() {
  try {
    const data = JSON.parse(sessionStorage.getItem(storageKey));
    if (
      data &&
      /^[a-f0-9-]{36}$/.test(data.id) &&
      data.accepted &&
      typeof data.paused === "boolean" &&
      Object.entries(data.accepted).every(
        ([k, v]) => kinds.includes(k) && /^[a-f0-9]{64}$/.test(v),
      )
    )
      return {
        ...data,
        waiting: Object.fromEntries(
          kinds.filter((k) => data.waiting?.[k] === true).map((k) => [k, true]),
        ),
      };
  } catch {}
  return fresh();
}
let job = recover();
function save() {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(job));
  } catch {}
}
function empty() {
  return {
    revision: 0,
    task: null,
    doc: null,
    values: null,
    confirmed: false,
    loading: false,
    error: "",
  };
}
function message(text) {
  $("notice").textContent = text;
}
function element(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function button(text, fn, cls) {
  const b = element("button", text, cls);
  b.onclick = fn;
  return b;
}
function money(n) {
  return n.toLocaleString("ko-KR") + "원";
}
function display(k, v) {
  if (v.status === "missing") return "미확인";
  if (v.status === "review") return "확인 필요";
  if (k === "rate") return v.value + "%";
  return typeof v.value === "number" ? money(v.value) : v.value;
}
function dismissPage() {
  renderVersion++;
  drawing?.cancel();
  drawing = null;
  if (original.open) original.close();
  const c = original.querySelector("canvas");
  c.width = c.height = 0;
}
async function showPage(k, page) {
  dismissPage();
  const version = renderVersion,
    slot = slots[k];
  if (!slot.doc || job.paused) return;
  $("evidenceTitle").textContent = names[k] + " · " + page + "쪽";
  $("renderStatus").textContent = "원문을 여는 중";
  original.showModal();
  try {
    const pdfPage = await slot.doc.getPage(page);
    if (version !== renderVersion) return;
    const base = pdfPage.getViewport({ scale: 1 });
    const viewport = pdfPage.getViewport({
      scale: Math.min(2, 1250 / Math.max(base.width, base.height)),
    });
    const canvas = original.querySelector("canvas");
    canvas.width = Math.ceil(viewport.width);
    canvas.height = Math.ceil(viewport.height);
    drawing = pdfPage.render({ canvas, viewport });
    await drawing.promise;
    if (version === renderVersion)
      $("renderStatus").textContent = "선택한 PDF의 원문";
  } catch {
    if (version === renderVersion)
      $("renderStatus").textContent =
        "원문을 표시하지 못했어요. 원본 파일에서 해당 쪽을 확인하세요.";
  }
}
function release(k) {
  const old = slots[k];
  if (old?.task) void old.task.destroy().catch(() => {});
  slots[k] = empty();
}
function panel(k) {
  const slot = slots[k];
  const box = element("section", undefined, "card");
  box.dataset.kind = k;
  const head = element("h2", names[k]);
  head.append(
    element(
      "span",
      slot.loading
        ? "읽는 중"
        : slot.confirmed
          ? "대조 완료"
          : slot.values
            ? "대조 대기"
            : job.accepted[k]
              ? "다시 선택"
              : job.waiting[k]
                ? "인증·발급 대기"
                : "자료 대기",
      "state",
    ),
  );
  box.append(head);
  const actions = element("div", undefined, "actions");
  const pick = element("input");
  pick.type = "file";
  pick.accept = ".pdf,application/pdf";
  pick.hidden = true;
  pick.setAttribute("aria-label", names[k] + " PDF 선택");
  pick.onchange = () => {
    if (pick.files[0]) void ingest(k, pick.files[0]);
  };
  const choose = button("PDF 선택", () => pick.click(), "primary");
  const sample = button(
    "예시 PDF 읽기",
    () => {
      const raw = Uint8Array.from(atob(SAMPLE_PDFS[k]), (s) => s.charCodeAt(0));
      void ingest(k, new Blob([raw], { type: "application/pdf" }), true);
    },
    "samples",
  );
  choose.disabled = sample.disabled = job.paused || slot.loading;
  actions.append(choose, sample, pick);
  box.append(actions);
  if (slot.error)
    box.append(
      element(
        "p",
        slot.error + (slot.doc ? " 아래는 앞서 연 자료의 결과예요." : ""),
        "error",
      ),
    );
  if (!slot.values) {
    box.append(
      element(
        "p",
        job.accepted[k]
          ? "작업을 계속하려면 전에 확인한 PDF를 다시 선택하세요."
          : k === "card"
            ? "전월 실적과 남은 할인 한도를 확인해요."
            : "보험료, 특약, 지급·제외 조건을 확인해요.",
        "note",
      ),
    );
    if (job.waiting[k]) {
      box.append(
        element(
          "p",
          "발급처에서 본인 확인을 마친 후 받은 PDF를 선택하면 같은 작업에서 이어 읽어요.",
          "note",
        ),
      );
    } else if (!job.accepted[k]) {
      const wait = button(
        "발급처 인증 후 이어가기",
        () => {
          job.waiting[k] = true;
          save();
          paint();
        },
        "samples",
      );
      wait.disabled = job.paused || slot.loading;
      box.append(wait);
    }
    return box;
  }
  box.append(
    element(
      "small",
      slot.sample
        ? "자료 출처 · 포비 합성 예시 PDF"
        : "자료 출처 · 직접 선택한 PDF",
    ),
  );
  const list = element("dl");
  for (const [key, value] of Object.entries(slot.values)) {
    const row = element("div", undefined, "field"),
      dd = element("dd", display(key, value));
    row.append(element("dt", value.label), dd);
    for (const page of value.pages) {
      const b = button(page + "쪽", () => void showPage(k, page));
      b.setAttribute("aria-label", value.label + " 원문 " + page + "쪽");
      b.disabled = job.paused;
      dd.append(b);
    }
    list.append(row);
  }
  box.append(list);
  if (!slot.confirmed) {
    const accept = button(
      "확인한 항목 반영",
      () => {
        slot.confirmed = true;
        job.accepted[k] = slot.digest;
        delete job.waiting[k];
        save();
        message("");
        paint();
      },
      "primary",
    );
    accept.disabled = job.paused;
    box.append(accept);
  }
  return box;
}
function calc() {
  const card = slots.card;
  $("estimate").hidden = !card?.confirmed || job.paused;
  if ($("estimate").hidden) return;
  const raw = $("purchase").value.trim();
  const v = cafeEstimate(
    card.values,
    /^[1-9]\d{0,8}$/.test(raw) ? Number(raw) : null,
  );
  $("discount").textContent = v === null ? "계산 보류" : money(v);
  const period = card.values.month;
  $("reason").textContent =
    v === null
      ? "결제액과 원문에서 확인된 조건이 모두 필요해요."
      : period.value +
        " 기준 · 카페 할인율, 최소 금액, 전월 실적과 남은 한도를 적용했어요.";
}
function paint() {
  const count = kinds.filter((k) => slots[k].confirmed).length;
  const pending = kinds.reduce(
    (n, k) =>
      n +
      Object.values(slots[k].values || {}).filter((v) => v.status !== "ok")
        .length,
    0,
  );
  $("progress").textContent =
    "작업 " +
    job.id.slice(0, 8) +
    " · " +
    (job.paused
      ? "일시 중지"
      : count === 2
        ? "대조 완료" + (pending ? " · 미확정 " + pending + "개" : "")
        : "문서 확인 " + count + " / 2");
  $("pause").textContent = job.paused ? "이어서 확인" : "잠시 멈춤";
  $("documents").replaceChildren(...kinds.map(panel));
  calc();
}
function linesFrom(items) {
  const lines = [];
  let parts = [];
  for (const x of items) {
    if (typeof x.str !== "string") continue;
    parts.push(x.str.replaceAll("\u0001", " "));
    if (x.hasEOL) {
      lines.push(parts.join("").normalize("NFKC").trim());
      parts = [];
    }
  }
  if (parts.length) lines.push(parts.join("").normalize("NFKC").trim());
  return lines;
}
async function signature(data, id) {
  const salt = new TextEncoder().encode(id),
    buffer = new Uint8Array(salt.length + data.byteLength);
  buffer.set(salt);
  buffer.set(new Uint8Array(data), salt.length);
  const hash = await crypto.subtle.digest("SHA-256", buffer);
  return [...new Uint8Array(hash)]
    .map((x) => x.toString(16).padStart(2, "0"))
    .join("");
}
async function ingest(k, file, sample = false) {
  if (job.paused || slots[k].loading) return;
  const slot = slots[k],
    run = ++slot.revision;
  slot.error = "";
  slot.loading = true;
  paint();
  const active = () =>
    slots[k] === slot && run === slot.revision && !job.paused;
  let incoming;
  try {
    if (!file.size || file.size > maxBytes)
      throw new DocumentInputError(
        "파일 크기를 확인해 주세요. 최대 8MB까지 읽어요.",
      );
    const data = await file.arrayBuffer();
    if (!active()) return;
    if (!new TextDecoder().decode(data.slice(0, 8)).startsWith("%PDF-"))
      throw new DocumentInputError("PDF 파일을 선택해 주세요.");
    const digest = await signature(data, job.id);
    if (!active()) return;
    if (job.accepted[k] && digest !== job.accepted[k])
      throw new DocumentInputError(
        "앞서 확인한 문서와 달라요. 다른 자료는 새 작업에서 열어 주세요.",
      );
    incoming = getDocument({
      data: new Uint8Array(data),
      isEvalSupported: false,
      useWasm: false,
      useWorkerFetch: false,
      disableFontFace: true,
      useSystemFonts: true,
      isOffscreenCanvasSupported: false,
      verbosity: 0,
      stopAtErrors: true,
      maxImageSize: 6000000,
    });
    slot.incoming = incoming;
    const pdf = await incoming.promise;
    if (pdf.numPages > 24)
      throw new DocumentInputError("24쪽 이내의 문서를 선택해 주세요.");
    const pages = [];
    for (let n = 1; n <= pdf.numPages; n++) {
      if (!active()) return;
      const page = await pdf.getPage(n),
        content = await page.getTextContent();
      pages.push(linesFrom(content.items));
    }
    if (!active()) return;
    const values = readFields(k, pages);
    if (!Object.values(values).some((v) => v.pages.length))
      throw new DocumentInputError(
        "지원하는 항목을 찾지 못했어요. 스캔본이나 다른 양식은 원문 확인이 필요해요.",
      );
    const previous = slot.task;
    Object.assign(slot, {
      task: incoming,
      doc: pdf,
      values,
      digest,
      sample,
      confirmed: job.accepted[k] === digest,
    });
    incoming = null;
    if (previous) void previous.destroy().catch(() => {});
    delete job.waiting[k];
    save();
    message("원문 쪽과 값을 대조해 주세요.");
  } catch (e) {
    if (active())
      slot.error =
        e.name === "PasswordException"
          ? "암호로 잠긴 문서예요. 직접 열 수 있는 PDF를 선택해 주세요."
          : e instanceof DocumentInputError
            ? e.message
            : "문서를 읽지 못했어요. 파일 형식이나 손상 여부를 확인해 주세요.";
  } finally {
    if (incoming) void incoming.destroy().catch(() => {});
    if (active()) {
      slot.loading = false;
      slot.incoming = null;
      paint();
    }
  }
}
function interrupt() {
  for (const slot of Object.values(slots)) {
    if (slot.loading) {
      slot.revision++;
      slot.loading = false;
      void slot.incoming?.destroy().catch(() => {});
      slot.incoming = null;
    }
  }
  dismissPage();
}
function forgetFiles() {
  interrupt();
  for (const k of kinds) release(k);
  $("purchase").value = "20000";
  message("");
  paint();
}
for (const k of kinds) release(k);
$("pause").onclick = () => {
  interrupt();
  job.paused = !job.paused;
  save();
  paint();
};
$("clear").onclick = () => {
  job = fresh();
  save();
  forgetFiles();
  message("이전 자료와 대조 기록을 비웠어요.");
};
$("purchase").oninput = calc;
$("close").onclick = dismissPage;
original.addEventListener("cancel", (e) => {
  e.preventDefault();
  dismissPage();
});
window.addEventListener("pagehide", forgetFiles);
document.addEventListener("visibilitychange", () => {
  document.body.classList.toggle("covered", document.hidden);
  if (document.hidden) dismissPage();
});
// Native hosts call this on backgrounding outside the system document chooser.
globalThis.pobiForgetFiles = forgetFiles;
save();
paint();
