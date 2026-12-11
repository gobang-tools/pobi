"""Submit one owner-prepared event form in Pobi's dedicated Mac Chrome.

Open an official form with `python event_browser.py open HTTPS_URL`. The phone
service supplies a trusted catalog event and owns approval, expiry and deduplication.
Only the owner fills the form. The phone receives a summary, and the official
site receives the answers only upon submission.
"""

import argparse
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

BASE = Path.home() / "Library/Application Support/PobiMobile/EventBrowser"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
PORT = 9335
CONNECT_HINT = "맥에서 포비 전용 Chrome으로 공식 신청서를 열어 주세요."
REVIEW_HINT = "맥에서 해당 행사의 신청서와 입력값, 마지막 제출 버튼을 확인해 주세요."
ATTACH_HINT = "맥 전용 Chrome 사용 차례를 받지 못했어요. 잠시 뒤 다시 시도해 주세요."
UNKNOWN_HINT = (
    "제출 결과를 확인할 수 없습니다. 공식 사이트의 접수 내역을 확인해 주세요."
)
WAIT_MS = 4000


class NeedsUser(ValueError):
    """Safe, owner-facing message. Never include the raw browser exception."""


def _resolve_base(base_dir: Path | None = None) -> Path:
    return BASE if base_dir is None else Path(base_dir)


def _require_darwin() -> None:
    if sys.platform != "darwin":
        raise NeedsUser("행사 브라우저 자동 실행은 macOS(darwin) 환경에서만 지원됩니다.")


def _official_url(value):
    try:
        u = urlsplit(value)
        host = u.hostname or ""
        if (
            u.scheme != "https"
            or u.port not in (None, 443)
            or u.username is not None
            or u.password is not None
            or "." not in host
            or host.endswith((".local", ".localhost"))
            or not re.fullmatch(r"[A-Za-z0-9.-]+", host)
            or not host[-1].isalpha()
            or any(ord(ch) <= 32 for ch in value)
            or "\\" in value
        ):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return value
    except (ValueError, TypeError, AttributeError):
        pass
    raise NeedsUser("공식 행사 HTTPS 주소를 확인해 주세요.")


def _private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (
        path.is_symlink()
        or not path.is_dir()
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise NeedsUser("맥의 포비 전용 Chrome 프로필 권한을 확인해 주세요.")


def _key(base_dir: Path | None = None):
    root = _resolve_base(base_dir)
    _private_dir(root)
    fd = os.open(
        root / "fingerprint.key", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(fd, "r+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        info = os.fstat(f.fileno())
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise NeedsUser(CONNECT_HINT)
        key = f.read(33)
        if not key:
            key = secrets.token_bytes(32)
            f.write(key)
            f.flush()
            os.fsync(f.fileno())
        if len(key) != 32:
            raise NeedsUser(CONNECT_HINT)
        return key


def _listeners(port: int = PORT):
    _require_darwin()
    run = subprocess.run(
        ["/usr/sbin/lsof", "-nP", f"-iTCP:{int(port)}", "-sTCP:LISTEN", "-Fpn"],
        capture_output=True,
        timeout=3,
        check=False,
    )
    if run.returncode == 1 and not run.stdout and not run.stderr:
        return []
    if run.returncode or run.stderr:
        raise NeedsUser(CONNECT_HINT)
    return [
        line
        for line in run.stdout.decode("ascii").splitlines()
        if line.startswith(("p", "n"))
    ]


def _attached_lease_ok(root: Path, port: int) -> bool:
    """An existing Chrome on ``port`` that runs this data folder's own profile."""
    if not port:
        return False
    try:
        listeners = _listeners(port)
        if (
            len(listeners) != 2
            or not listeners[0].startswith("p")
            or not listeners[0][1:].isdecimal()
            or listeners[1] != f"n127.0.0.1:{int(port)}"
        ):
            return False
        cmd = subprocess.check_output(
            ["/bin/ps", "-p", listeners[0][1:], "-o", "command="], timeout=3
        ).decode(errors="ignore")
    except (OSError, subprocess.SubprocessError, NeedsUser):
        return False
    profiles = {str(root / "profile"), str((root / "profile").resolve())}
    has_profile = any(
        re.search(rf"(?:^|\s)--user-data-dir={re.escape(p)}(?:\s|$)", cmd)
        for p in profiles
    )
    has_port = re.search(rf"(?:^|\s)--remote-debugging-port={int(port)}(?:\s|$)", cmd)
    return bool(has_profile and has_port)


def _owns_port(base_dir: Path | None = None):
    _require_darwin()
    root = _resolve_base(base_dir)
    try:
        pid = (root / "chrome.pid").read_text().strip()
        return (
            pid.isdecimal()
            and _listeners() == [f"p{pid}", f"n127.0.0.1:{PORT}"]
            and (
                subprocess.check_output(
                    ["/bin/ps", "-p", pid, "-o", "comm="], timeout=3
                )
                .decode()
                .strip()
                == str(CHROME)
            )
        )
    except (OSError, subprocess.SubprocessError):
        return False


@contextmanager
def _browser(base_dir: Path | None = None, *, attach_port: int | None = None):
    _require_darwin()
    root = _resolve_base(base_dir)
    port = PORT if attach_port is None else int(attach_port)
    if attach_port is not None:
        owns = _attached_lease_ok(root, port)
    else:
        owns = _owns_port() if base_dir is None else _owns_port(base_dir=root)
    if not owns:
        raise NeedsUser(ATTACH_HINT if attach_port is not None else CONNECT_HINT)
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(
            f"http://127.0.0.1:{port}", timeout=WAIT_MS
        )
        session = browser.new_browser_cdp_session()
        try:
            args = session.send("Browser.getBrowserCommandLine")["arguments"]
        finally:
            session.detach()
        if (
            not (
                f"--user-data-dir={root / 'profile'}" in args
                or f"--user-data-dir={(root / 'profile').resolve()}" in args
            )
            or "--remote-debugging-address=127.0.0.1" not in args
            or f"--remote-debugging-port={port}" not in args
            or len(browser.contexts) != 1
        ):
            raise NeedsUser(CONNECT_HINT)
        # Stopping Playwright disconnects CDP; browser.close() would close the owner's Chrome.
        yield browser.contexts[0]


def open_form(event, *, base_dir: Path | None = None, attach_port: int | None = None):
    _require_darwin()
    root = _resolve_base(base_dir)
    url = _official_url(event.get("form_url") if isinstance(event, dict) else event)
    if attach_port is not None:
        # Attach-only: another process owns this Chrome; never launch one here.
        try:
            with _browser(base_dir=root, attach_port=attach_port) as context:
                _open_in_context(context, url)
        except NeedsUser:
            raise
        except Exception:  # noqa: BLE001 - browser exceptions can contain owner-entered values.
            raise NeedsUser(ATTACH_HINT) from None
        return
    try:
        _private_dir(root)
        _private_dir(root / "profile")
        with (root / "launch.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            owns = _owns_port() if base_dir is None else _owns_port(base_dir=root)
            if not owns:
                if _listeners() or not CHROME.is_file():
                    raise NeedsUser(CONNECT_HINT)
                process = subprocess.Popen(
                    [
                        str(CHROME),
                        f"--user-data-dir={root / 'profile'}",
                        "--remote-debugging-address=127.0.0.1",
                        f"--remote-debugging-port={PORT}",
                        "--enable-automation",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "about:blank",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                (root / "chrome.pid").write_text(str(process.pid))
                deadline = time.monotonic() + 8
                while not (_owns_port() if base_dir is None else _owns_port(base_dir=root)):
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise NeedsUser(CONNECT_HINT)
                    time.sleep(0.15)
        browser_ctx = _browser() if base_dir is None else _browser(base_dir=root)
        with browser_ctx as context:
            _open_in_context(context, url)
    except NeedsUser:
        raise
    except Exception:  # noqa: BLE001 - browser exceptions can contain owner-entered values.
        raise NeedsUser(CONNECT_HINT) from None


def _open_in_context(context, url):
    matches = [p for p in context.pages if p.url == url]
    if matches:
        page = matches[0]
        page.bring_to_front()
    else:
        page = context.new_page()
        page.goto(url, wait_until="commit", timeout=10000)
    if _is_naver(url):
        page.wait_for_selector("form.nsv_survey_reply", timeout=10000)
        page.evaluate(_NAVER_OBSERVER)


def _is_naver(url):
    u = urlsplit(url)
    return u.netloc == "form.naver.com" and bool(
        re.fullmatch(r"/response/[\w-]+", u.path)
    )


# At the owner's own Next click record only a session-keyed digest of each
# reviewed question. Naver keeps earlier and later questions mounted but hidden.
# A platform change that unmounts or changes a prior question fails verification.
_NAVER_OBSERVER = r"""() => {
  if (window.__pobiEventReview) return;
  const form = document.querySelector('form.nsv_survey_reply');
  const progress = () => (document.querySelector('.nsv_survey_reply_progress_bar_text')?.textContent || '').trim().split('/').map(Number);
  if (!form || progress()[0] !== 1) return;
  const norm = s => (s || '').replace(/\s+/g,' ').trim();
  const questions = () => [...form.querySelectorAll('.nsv_survey_question')];
  const serialize = q => JSON.stringify([norm(q.textContent), [...q.querySelectorAll('input,select,textarea')].map(e =>
    [e.tagName,e.type,e.id,e.name,e.disabled,e.required,e.checked ?? null,
     e.tagName === 'SELECT' ? [...e.selectedOptions].map(o=>o.value) : e.value])]);
  const key = crypto.subtle.generateKey({name:'HMAC',hash:'SHA-256'},false,['sign']);
  const digest = async text => Array.from(new Uint8Array(await crypto.subtle.sign('HMAC',await key,
     new TextEncoder().encode(text)))).join('.');
  const session = crypto.randomUUID(), reviewed = new Map();
  let revision = 0, used = false;
  const touch = () => {revision++};
  form.addEventListener('input',touch,true);
  form.addEventListener('change',touch,true);
  form.addEventListener('click', ev => {
    const button = ev.target.closest('button');
    if (!button) return;
    touch();
    const [step] = progress();
    if (button.id === 'nsv_page_control_submit') used = true;
    if (button.id === 'nsv_page_control_prev') {
      for (const i of reviewed.keys()) if (i >= step-1) reviewed.delete(i);
    }
    if (ev.isTrusted && button.id === 'nsv_page_control_next') {
      const selected = questions().map((q,index)=>({q,index})).filter(({q})=>q.checkVisibility());
      reviewed.set(step, selected.map(({q,index})=>({index,signature:digest(serialize(q))})));
    }
  },true);
  Object.defineProperty(window,'__pobiEventReview',{value:{
    stamp:()=>[session,revision,used],
    verify:async() => {
      const [step,total] = progress(), start = revision;
      if (!form.isConnected || used || step !== total || !Number.isInteger(total) || total < 1 || total > 30) return false;
      if (questions().some(q=>!q.querySelector('input,textarea,select'))) return false;
      const covered = new Set();
      for (let i=1;i<total;i++) {
        if (!reviewed.has(i)) return false;
        for (const entry of reviewed.get(i)) {
          const question = questions()[entry.index];
          if (!question || await entry.signature !== await digest(serialize(question))) return false;
          covered.add(entry.index);
        }
      }
      return start === revision && questions().every((q,index)=>q.checkVisibility() || covered.has(index));
    }
  }});
}"""


# This function runs synchronously in the document for both reads and the final
# activation. Compare the entire reviewed snapshot again in the same JS task
# that activates the button, so a timer/re-render cannot swap answers in between.
_RECEIPT = r"""() => {
  const marker = /^(?:(?:신청|예약|응모|설문|제출|접수|응답)(?:이|가|서가)?\s*(?:접수|제출)?\s*완료(?:되었습니다|됐습니다)?|응답이 기록되었습니다|(?:your )?(?:response|submission|registration|reservation) (?:was |has been )?(?:recorded|received|confirmed|submitted))[.!]?$/i;
  if (location.hostname === 'form.naver.com') return [...document.querySelectorAll('.nsv_survey_complete p.nsv_survey_complete_title')].some(
    n => n.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) && /^답변이 제출되었습니다[.!]?$/.test(n.innerText.trim()));
  return [...document.querySelectorAll('main h1,main h2,h1,h2,[role=status],p')].some(
    n => n.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) && marker.test(n.innerText.trim()));
}"""

_INSPECT = r"""({url, title, organizer, expected, naver}) => {
  const fail = code => ({error: code});
  const visible = e => e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) && !!e.getClientRects().length;
  const norm = s => (s || '').normalize('NFC').replace(/\s+/g, ' ').trim();
  if (location.href !== url || document.visibilityState !== 'visible') return fail('page');
  const body = norm(document.body.innerText);
  const headings = [document.title, ...[...document.querySelectorAll('h1,h2,h3,legend,[role=heading]')].filter(visible).map(n=>n.innerText)];
  const organizerText = naver ? norm(document.querySelector('form.nsv_survey_reply .nsv_survey_header')?.textContent) : body;
  if (!headings.some(s => norm(s).includes(norm(title))) || (organizer && !organizerText.includes(norm(organizer)))) return fail('identity');
  if (document.querySelector('iframe,frame,input[type=password],input[type=file],input[autocomplete^="cc-"],input[autocomplete="one-time-code"],[data-sitekey],.g-recaptcha,.h-captcha,.cf-turnstile')) return fail('restricted');
  if (/captcha|본인\s*인증|인증\s*번호|보안\s*문자|사람인지 확인|로봇이 아닙니다/i.test(body)) return fail('restricted');
  const forms = [...document.forms].filter(visible);
  if (forms.length !== 1) return fail('form');
  const form = forms[0];
  const controls = [...form.elements];
  const tracker = naver && window.__pobiEventReview;
  if (naver && (!tracker || tracker.stamp()[2] || !form.matches('.nsv_survey_reply')
      || !document.querySelector('.nsv_survey_reply_progress_bar_text') || form.hasAttribute('action'))) return fail('naver');
  const formWords = naver ? form.textContent : form.innerText;
  const risk = /결제|카드\s*번호|계좌\s*번호|비밀번호|로그인|인증번호|보안문자|유료|구매|주문|자동이체|구독료|\b(?:payment|checkout|password|purchase|pay|credit card|log[ -]?in|sign[ -]?in|one[ -]?time code|subscribe)\b/i;
  if (risk.test(body + ' ' + formWords + ' ' + controls.map(e=>[e.name,e.id,e.autocomplete,e.placeholder].join(' ')).join(' '))) return fail('restricted');
  if ((!naver && form.method !== 'post') || new URL(form.action).origin !== location.origin || !['','_self'].includes(form.target)
      || form.noValidate || form.closest('[inert]') || document.querySelector('base[target]')
      || form.querySelector('iframe,[contenteditable=true],[role=button],dialog[open]')) return fail('form');
  const buttons = controls.filter(e => ['submit','image','button','reset'].includes(e.type) && visible(e));
  const finalButtons = naver ? buttons.filter(b => b.id !== 'nsv_page_control_prev' || norm(b.innerText) !== '이전') : buttons;
  if (finalButtons.length !== 1) return fail('button');
  const button = finalButtons[0];
  if (naver && (button.id !== 'nsv_page_control_submit' || norm(button.innerText) !== '제출')) return fail('naver');
  const label = norm(button.tagName === 'INPUT' ? button.value : button.innerText);
  if ((naver ? !['button','submit'].includes(button.type) : button.type !== 'submit') || button.matches(':disabled,[aria-disabled=true]') || button.closest('[inert]')
      || !/^(?:(?:참가\s*)?신청(?:하기)?|예약(?:하기)?|응모(?:하기)?|(?:설문\s*|응답\s*|최종\s*)?제출(?:하기)?|submit(?: response| survey)?|register|reserve)$/i.test(label)
      || ['formaction','formtarget','formmethod','formenctype','formnovalidate'].some(a=>button.hasAttribute(a))) return fail('button');
  const rect = button.getBoundingClientRect();
  const hit = document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2);
  if (!hit || !button.contains(hit)) return fail('button');
  if (!naver && !form.__pobiNativeReview) {
    const token = crypto.randomUUID();
    let revision = 0, used = false;
    for (const kind of ['input','change']) form.addEventListener(kind, () => {revision++},true);
    form.addEventListener('submit',() => {used = true},true);
    form.addEventListener('click', ev => {if (button.contains(ev.target)) used = true},true);
    Object.defineProperty(form,'__pobiNativeReview',{value:()=>[token,revision,used]});
  }
  const stamp = naver ? tracker.stamp() : form.__pobiNativeReview();
  if (stamp[2]) return fail('changed');
  const fields = [];
  let filled = 0;
  for (const e of controls) {
    if (e === button || (naver && e.id === 'nsv_page_control_prev') || e.tagName === 'FIELDSET') continue;
    if (!['INPUT','SELECT','TEXTAREA'].includes(e.tagName) || !form.contains(e)) return fail('form');
    if (!e.validity.valid && !e.matches(':disabled')) return fail('incomplete');
    const values = e.tagName === 'SELECT' ? [...e.selectedOptions].map(o=>o.value) : [e.value];
    const check = ['checkbox','radio'].includes(e.type);
    const shown = visible(e);
    if ((shown || naver) && !e.matches(':disabled') && (e.name || naver) && e.type !== 'hidden'
       && (check ? e.checked : values.some(v => v.trim()))) filled++;
    fields.push([e.tagName,e.type,e.name,e.id,shown,e.matches(':disabled'),e.required,
                 norm([...e.labels || []].map(l=>l.innerText).join(' ')),e.checked ?? null,values]);
  }
  if (!filled) return fail('incomplete');
  if (RECEIPT_CHECK()) return fail('receipt');
  const snapshot = JSON.stringify([location.href,form.action,form.method,form.enctype,norm(formWords),stamp,
     button.name,button.value,label,fields]);
  if (expected !== null) {
    if (snapshot !== expected) return fail('changed');
    // No typing, checkbox toggles, requestSubmit, hidden actions or click retries.
    button.click();
    return {activated:true};
  }
  return {snapshot,filled,label};
}""".replace("RECEIPT_CHECK()", f"({_RECEIPT})()")


def _target(context, event):
    url = _official_url(event.get("form_url"))
    title = event.get("form_title") or event.get("title")
    if urlsplit(url).netloc == "docs.google.com":
        raise NeedsUser("이 Google 설문은 맥에서 직접 입력하고 제출해 주세요.")
    if not isinstance(title, str) or not title.strip():
        raise NeedsUser(REVIEW_HINT)
    matches = [p for p in context.pages if p.url == url]
    if len(matches) != 1:
        raise NeedsUser(
            "포비 전용 Chrome에서 해당 행사의 공식 신청서 탭 하나를 열어 주세요."
        )
    return matches[0], {
        "url": url,
        "title": title,
        "organizer": event.get("form_organizer", event.get("organizer", "")),
        "expected": None,
        "naver": _is_naver(url),
    }


def _inspect(page, args):
    result = page.evaluate(_INSPECT, args)
    if (
        args["naver"]
        and args["expected"] is None
        and not result.get("error")
        and not page.evaluate("() => window.__pobiEventReview.verify()")
    ):
        raise NeedsUser(
            "네이버 폼 첫 페이지부터 직접 입력하고 다음을 눌러 마지막 페이지까지 확인해 주세요."
        )
    if result.get("error"):
        if result["error"] == "naver":
            raise NeedsUser(
                "맥의 네이버 폼에서 직접 입력하고 다음을 눌러 마지막 제출 버튼까지 진행해 주세요."
            )
        if result["error"] == "restricted":
            raise NeedsUser(
                "인증·결제 또는 보호 절차가 있어 맥에서 직접 진행해야 합니다."
            )
        if result["error"] == "button":
            raise NeedsUser(
                "맥에서 마지막 제출 버튼 하나가 보이도록 신청서를 확인해 주세요."
            )
        raise NeedsUser(REVIEW_HINT)
    return result


def _fingerprint(event, snapshot, *, base_dir: Path | None = None):
    data = json.dumps(
        [
            event.get("id"),
            event.get("title"),
            event.get("organizer"),
            event.get("source_url"),
            snapshot,
        ],
        ensure_ascii=False,
    ).encode()
    key = _key() if base_dir is None else _key(base_dir=base_dir)
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def observe(event: dict, *, base_dir: Path | None = None, attach_port: int | None = None) -> dict:
    try:
        _require_darwin()
        if attach_port is not None:
            browser_ctx = _browser(base_dir=base_dir, attach_port=attach_port)
        else:
            browser_ctx = _browser() if base_dir is None else _browser(base_dir=base_dir)
        with browser_ctx as context:
            page, args = _target(context, event)
            result = _inspect(page, args)
            fp = (
                _fingerprint(event, result["snapshot"])
                if base_dir is None
                else _fingerprint(event, result["snapshot"], base_dir=base_dir)
            )
            return {
                "fingerprint": fp,
                "summary": f"값이 있는 항목 {result['filled']}개 · 마지막 버튼 “{result['label']}”",
            }
    except NeedsUser:
        raise
    except Exception:  # noqa: BLE001 - browser exceptions can contain owner-entered values.
        raise NeedsUser(CONNECT_HINT) from None


def submit(
    event: dict,
    fingerprint: str,
    *,
    base_dir: Path | None = None,
    attach_port: int | None = None,
) -> dict:
    attempted = False
    try:
        _require_darwin()
        if attach_port is not None:
            browser_ctx = _browser(base_dir=base_dir, attach_port=attach_port)
        else:
            browser_ctx = _browser() if base_dir is None else _browser(base_dir=base_dir)
        with browser_ctx as context:
            page, args = _target(context, event)
            result = _inspect(page, args)
            expected_fp = (
                _fingerprint(event, result["snapshot"])
                if base_dir is None
                else _fingerprint(event, result["snapshot"], base_dir=base_dir)
            )
            if not isinstance(fingerprint, str) or not hmac.compare_digest(
                expected_fp, fingerprint
            ):
                raise NeedsUser(
                    "검토한 신청서가 바뀌었습니다. 맥에서 내용을 다시 확인해 주세요."
                )
            attempted = True
            _inspect(page, dict(args, expected=result["snapshot"]))
            # An ambiguous navigation/timeout consumes the attempt. Only a new
            # visible receipt on the reviewed origin with the old form gone is success.
            page.wait_for_function(
                """url => location.origin === new URL(url).origin &&
                   (location.hostname !== 'form.naver.com' || location.pathname === new URL(url).pathname) &&
                   ![...document.forms].some(f =>
                   f.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})) && ("""
                + _RECEIPT
                + ")()",
                arg=args["url"],
                timeout=WAIT_MS,
            )
            return {
                "state": "confirmed",
                "detail": "공식 신청서에 접수 완료 문구가 표시됐습니다.",
            }
    except NeedsUser as exc:
        return {"state": "needs_user", "detail": str(exc)}
    except Exception:  # noqa: BLE001 - once dispatched, all unclassified failures consume the attempt.
        if attempted:
            return {"state": "unknown", "detail": UNKNOWN_HINT}
        return {"state": "needs_user", "detail": CONNECT_HINT}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="포비 전용 Chrome에서 행사 신청서 열기"
    )
    parser.add_argument("command", choices=["open"])
    parser.add_argument("url", metavar="HTTPS_URL")
    parser.add_argument("--base-dir", type=Path, default=None)
    args = parser.parse_args()
    try:
        open_form(args.url, base_dir=args.base_dir)
        print("맥에서 입력 내용을 확인하고 마지막 제출 버튼이 보이도록 두세요.")
    except NeedsUser as exc:
        parser.exit(1, f"{exc}\n")
