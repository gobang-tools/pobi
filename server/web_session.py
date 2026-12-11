"""Open-source self-hosted isolated Chrome session agent with zero-bypass security gates."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta
import fcntl
import hashlib
import hmac
import importlib.util
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
import threading
from urllib.parse import quote, quote_plus, urlsplit

from agent_memory import KST, _atomic_write_json_0600, get_site_playbook
from custom_sites import CustomSiteStore, MAX_CUSTOM_SITES, merged_sites, resolve_site, verify_host_global_ips
from free_chat import _SENSITIVE_PATTERNS, contains_sensitive_text
from ledger import LedgerError
from reservation_ledger import ReservationLedger
from site_recipes import (
    clean_place_search_query,
    describe_default_terminal_mappings,
    extract_slots_from_goal,
    get_site_recipe,
    is_booking_policy_inquiry,
    is_generic_place_discovery_query,
    render_slot_text,
    screen_already_satisfies,
)
from subscription_chat import SubscriptionChat

DEFAULT_PORT = 9336
MAX_EXCERPT = 500
MAX_SCREENSHOT_BYTES = 300_000

SITES = {
    'catchtable': {
        'label': '캐치테이블',
        'url': 'https://app.catchtable.co.kr/',
        'search_url': None,
    },
    'naver_booking': {
        'label': '네이버 예약·플레이스',
        'url': 'https://m.place.naver.com/',
        'search_url': 'https://m.place.naver.com/place/list?query={q}',
    },
    'naver_shopping': {
        'label': '네이버 쇼핑·가격비교',
        'url': 'https://msearch.shopping.naver.com/',
        'search_url': 'https://msearch.shopping.naver.com/search/all?query={q}',
    },
    'korail': {
        'label': '코레일 승차권 예매',
        'url': 'https://www.korail.com/ticket/search/general',
        'search_url': None,
    },
    'srt': {
        'label': 'SRT 승차권 예매',
        'url': 'https://etk.srail.kr/',
        'search_url': None,
    },
    'kobus': {
        'label': '고속버스 티머니 (KOBUS)',
        'url': 'https://www.kobus.co.kr/main.do',
        'search_url': None,
    },
    'tmoney_bus': {
        'label': '시외버스 티머니',
        'url': 'https://txbus.t-money.co.kr/',
        'search_url': None,
    },
    'naver_search': {
        'label': '네이버 검색·정보',
        'url': 'https://m.search.naver.com/',
        'search_url': 'https://m.search.naver.com/search.naver?query={q}',
    },
    'coupang': {
        'label': '쿠팡',
        'url': 'https://cart.coupang.com/cartView.pang',
        'search_url': 'https://www.coupang.com/np/search?q={q}',
    },
    '11st': {
        'label': '11번가',
        'url': 'https://www.11st.co.kr/',
        'search_url': 'https://search.11st.co.kr/MW/Search/searchProduct.tmall?decSearchKeyword={q}',
    },
    'gmarket': {
        'label': 'G마켓',
        'url': 'https://m.gmarket.co.kr/',
        'search_url': 'https://browse.gmarket.co.kr/m/search?keyword={q}',
    },
    'kurly': {
        'label': '컬리',
        'url': 'https://www.kurly.com/cart',
        'search_url': 'https://www.kurly.com/search?sword={q}',
    },
    'daisomall': {
        'label': '다이소몰',
        'url': 'https://www.daisomall.co.kr/',
        'search_url': 'https://www.daisomall.co.kr/ds/dst/SCR_DST_0015?searchTerm={q}',
    },
    'oliveyoung': {
        'label': '올리브영',
        'url': 'https://www.oliveyoung.co.kr/',
        'search_url': 'https://www.oliveyoung.co.kr/store/search/getSearchMain.do?query={q}',
    },
    'musinsa': {
        'label': '무신사',
        'url': 'https://www.musinsa.com/',
        'search_url': 'https://www.musinsa.com/search/goods?keyword={q}',
    },
    'ohouse': {
        'label': '오늘의집',
        'url': 'https://ohou.se/',
        'search_url': 'https://ohou.se/productions/feed?query={q}',
    },
    'cgv': {
        'label': 'CGV 영화 예매',
        'url': 'https://m.cgv.co.kr/',
        'search_url': None,
    },
    'yes24_ticket': {
        'label': 'YES24 티켓',
        'url': 'https://ticket.yes24.com/',
        'search_url': None,
    },
    'interpark_ticket': {
        'label': '인터파크 티켓',
        'url': 'https://tickets.interpark.com/',
        'search_url': None,
    },
    'gov24': {
        'label': '정부24',
        'url': 'https://www.gov.kr/',
        'search_url': None,
    },
    'yeyak_seoul': {
        'label': '서울시 공공서비스예약',
        'url': 'https://yeyak.seoul.go.kr/web/main.do',
        'search_url': None,
    },
    'tabling': {
        'label': '테이블링',
        'url': 'https://www.tabling.co.kr/',
        'search_url': None,
    },
    'kakao_map': {
        'label': '카카오맵',
        'url': 'https://map.kakao.com/',
        'search_url': 'https://m.map.kakao.com/actions/searchView?q={q}',
    },
    'kakao_booking': {
        'label': '카카오 예약하기',
        'url': 'https://booking.kakao.com/',
        'search_url': None,
    },
}
BUILTIN_SITES = SITES

_BANKING_TOKENS = (
    'kbstar', 'wooribank', 'kakaobank', 'shinhan', 'nhbank', 'ibk', 'tossbank',
    'kebhana', 'citibank', 'binance', 'upbit', 'bithumb', 'coinone',
)
_LOGIN_HOSTS = frozenset({
    'nid.naver.com', 'kauth.kakao.com', 'accounts.kakao.com',
    'accounts.google.com', 'appleid.apple.com',
})
_PAYMENT_TOKENS = (
    'pay.naver.com', 'kakaopay', 'inicis', 'tosspayments', 'kcp.co.kr',
    'nicepay', 'payco.com', 'kspay',
)

_PAYMENT_BUTTON = re.compile(
    r'결제(?:\s*/\s*발권)?|발권|보증금|카드\s*결제|계좌\s*이체|송금|충전|반환|환불|'
    r'승차권\s*(?:반환|변경|전달)|열차시간\s*변경|\b(?:pay|checkout|refund)\b',
    re.IGNORECASE,
)
_COMMIT_BUTTON = re.compile(
    r'예약(?!\s*가능)|신청|접수|제출|주문|확정|예매|취소|대기\s*등록|웨이팅\s*등록|\b(?:reserve|book|submit)\b',
    re.IGNORECASE,
)
_CAPTCHA_TEXT = re.compile(
    r'cloudflare|attention required|verify you are human|cf-turnstile|g-recaptcha|h-captcha|'
    r'access\s+denied.*reference\s*#\s*18\.|reference\s*#\s*18\.[0-9a-f.]+|you do not have permission to access|'
    r'보안\s*문자|보안\s*확인을?\s*완료|실제\s*사용자임을\s*확인|실제\s*영수증\s*사진이\s*아닙니다|'
    r'사람인지\s*확인|로봇이\s*아닙니다|'
    r'서비스\s*(?:이용|접속)이?\s*(?:일시적으로\s*)?제한되었습니다|과도한\s*접근\s*요청|비정상적인\s*접근이\s*감지|'
    r'자동화된\s*요청(?:으로)?\s*감지|자동화\s*요청.*차단|code\s*:?\s*-(?:4003|8003)',
    re.IGNORECASE,
)
_LOGIN_TEXT = re.compile(
    r'본인\s*인증|휴대폰\s*인증|간편\s*로그인|카카오\s*로그인|네이버\s*로그인|one-time\s*code',
    re.IGNORECASE,
)
_PAYMENT_TEXT = re.compile(
    r'보증금\s*결제|카드\s*결제(?!\s*(?:중단|안내|불가|오류|공지))|결제\s*수단(?!\s*안내)|카드\s*번호(?!를\s*매표)|유효기간|cvc|cvv',
    re.IGNORECASE,
)

_REDACT_PATTERNS = (
    re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'),
    re.compile(r'(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    re.compile(r'(?<!\d)(?:\d[- ]?){13,}(?!\d)'),
)

_URL_TEXT = re.compile(r'https?://|www\.|[A-Za-z0-9-]+\.(?:com|net|org|kr|co\.kr|io|ai)\b', re.IGNORECASE)


def resolve_chrome_executable(env: dict[str, str] | os._Environ[str] | None = None) -> Path | None:
    """Locate Google Chrome / Chromium cross-platform for open-source self-hosting."""
    active_env = os.environ if env is None else env
    override = str(active_env.get('POBI_CHROME_PATH', '')).strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate
        return None

    mac_candidates = (
        Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
        Path('/Applications/Chromium.app/Contents/MacOS/Chromium'),
    )
    for p in mac_candidates:
        if p.is_file():
            return p

    for name in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser'):
        found = shutil.which(name)
        if found:
            return Path(found)

    for root_var in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        base = str(active_env.get(root_var, '')).strip()
        if base:
            win_chrome = Path(base) / 'Google' / 'Chrome' / 'Application' / 'chrome.exe'
            if win_chrome.is_file():
                return win_chrome
    return None


def playwright_available() -> bool:
    return importlib.util.find_spec('playwright.sync_api') is not None


def is_ready(env: dict[str, str] | os._Environ[str] | None = None) -> bool:
    return resolve_chrome_executable(env) is not None and playwright_available()


def validate_safe_input(value, *, max_len: int = 80, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        if allow_empty and value is None:
            return ''
        raise LedgerError(400, '입력 형식을 확인해 주세요.')
    cleaned = ' '.join(value.split()).strip()
    if not cleaned:
        if allow_empty:
            return ''
        raise LedgerError(400, '입력 내용을 적어 주세요.')
    if len(cleaned) > max_len or any(ord(ch) < 32 for ch in cleaned):
        raise LedgerError(400, '입력 길이나 문자를 확인해 주세요.')
    if _URL_TEXT.search(cleaned):
        raise LedgerError(400, '웹 주소는 입력칸에 넣을 수 없어요.')
    blocked = contains_sensitive_text(cleaned)
    if blocked:
        raise LedgerError(400, blocked)
    return cleaned


def classify_url_safety(url: str) -> str | None:
    """Return 'blocked', 'login', 'payment', or None for public/safe navigation targets."""
    if not isinstance(url, str) or not url.strip():
        return 'blocked'
    if url == 'about:blank':
        return None
    try:
        u = urlsplit(url)
        host = (u.hostname or '').lower()
        if (
            u.scheme != 'https'
            or u.port not in (None, 443)
            or u.username is not None
            or u.password is not None
            or '.' not in host
            or host.endswith(('.local', '.localhost', '.internal', '.lan', '.home', '.arpa', '.ts.net'))
            or not re.fullmatch(r'[A-Za-z0-9.-]+', host)
            or not host[-1].isalpha()
        ):
            return 'blocked'
        try:
            ipaddress.ip_address(host)
            return 'blocked'
        except ValueError:
            pass
    except (ValueError, TypeError):
        return 'blocked'

    if any(tok in host for tok in _BANKING_TOKENS):
        return 'blocked'
    if (
        any(tok in host for tok in _PAYMENT_TOKENS)
        or host.startswith(('pay.', 'online-pay.', 'checkout.'))
        or '/checkout' in u.path.lower()
        or '/pay' in u.path.lower()
    ):
        return 'payment'
    if host in _LOGIN_HOSTS or '/login' in u.path.lower() or '/signin' in u.path.lower():
        return 'login'
    return None


def redact_text(value: str, limit: int = MAX_EXCERPT) -> str:
    if not isinstance(value, str):
        return ''
    text = ' '.join(value.split()).strip()
    for pat in (*_REDACT_PATTERNS, *_SENSITIVE_PATTERNS):
        text = pat.sub('[REDACTED]', text)
    return text[:limit]


def _classify_button(label: str) -> tuple[bool, bool]:
    payment = bool(_PAYMENT_BUTTON.search(label))
    commit = bool(payment or _COMMIT_BUTTON.search(label))
    return commit, payment


_FILL_UNSUPPORTED = '이 입력칸에는 값을 넣을 수 없어요. 맥 Chrome에서 직접 선택해 주세요.'
_FILL_READONLY = '이 입력칸은 직접 입력할 수 없는 선택창이에요. 화면 버튼으로 고르거나 맥 Chrome에서 직접 선택해 주세요.'

_DATE_HEAD = re.compile(r'(\d{4})\s*(?:[-./]|년)\s*(\d{1,2})\s*(?:[-./]|월)\s*(\d{1,2})\s*일?|(\d{4})(\d{2})(\d{2})(?!\d)')
_CLOCK = re.compile(r'(오전|오후|저녁)?\s*(\d{1,2})(?::(\d{2})|\s*시(?:\s*(\d{1,2})\s*분)?)')
_MONTH = re.compile(r'(\d{4})\s*(?:[-./]|년)\s*(\d{1,2})\s*월?')
_WEEK = re.compile(r'(\d{4})-W(\d{2})', re.ASCII)
_PLAIN_NUMBER = re.compile(r'-?\d+(?:\.\d+)?', re.ASCII)


def _split_iso_date(value: str) -> tuple[str, str] | None:
    """Read a full calendar date off the front of `value`; a date without a year is never guessed."""
    m = _DATE_HEAD.match(value)
    if not m:
        return None
    y, mo, d = (int(g) for g in (m.group(1, 2, 3) if m.group(1) else m.group(4, 5, 6)))
    try:
        return datetime(y, mo, d).strftime('%Y-%m-%d'), value[m.end():]
    except ValueError:
        return None


def _fill_date(value: str) -> str | None:
    got = _split_iso_date(value)
    return got[0] if got and not got[1].strip(' .') else None  # '2026. 12. 25.' ends with a dot


def _fill_time(value: str) -> str | None:
    m = _CLOCK.fullmatch(value.strip())
    if not m:
        return None
    h, mm = int(m.group(2)), int(m.group(3) or m.group(4) or 0)
    if m.group(1) in ('오후', '저녁') and h < 12:
        h += 12
    elif m.group(1) == '오전' and h == 12:
        h = 0
    return f'{h:02d}:{mm:02d}' if h <= 23 and mm <= 59 else None


def _fill_datetime(value: str) -> str | None:
    got = _split_iso_date(value)
    clock = _fill_time(got[1].strip().removeprefix('T')) if got else None
    return f'{got[0]}T{clock}' if clock else None


def _fill_month(value: str) -> str | None:
    m = _MONTH.fullmatch(value.strip())
    return f'{m.group(1)}-{int(m.group(2)):02d}' if m and 1 <= int(m.group(2)) <= 12 else None


def _fill_week(value: str) -> str | None:
    m = _WEEK.fullmatch(value.strip().upper())
    return m.group(0) if m and 1 <= int(m.group(2)) <= 53 else None


def _fill_number(value: str) -> str | None:
    digits = value.replace(',', '').replace(' ', '')
    return digits if _PLAIN_NUMBER.fullmatch(digits) else None


def _fill_text(value: str) -> str | None:
    return value


# Single source of truth for fillable inputs: the page inspector lists only these kinds, the live
# re-check accepts only these kinds, and `_fill_plan` turns a value into what each kind accepts.
# Each entry is (normalizer returning None for a value the control cannot hold, hint shown for that
# value). A kind missing here cannot reach Playwright, so a new kind needs an entry plus a sample
# in test_playwright_fill_handles_every_listed_input_kind_and_refuses_the_rest.
_FILL_KINDS = {
    'text': (_fill_text, ''),
    'search': (_fill_text, ''),
    'email': (_fill_text, ''),
    'tel': (_fill_text, ''),
    'url': (_fill_text, ''),
    'textarea': (_fill_text, ''),
    'number': (_fill_number, '이 칸에는 숫자만 넣을 수 있어요. 예: 2'),
    'date': (_fill_date, '날짜는 연도까지 적어 주세요. 예: 2026-12-25'),
    'time': (_fill_time, '시간은 19:30이나 ‘오후 7시 30분’처럼 적어 주세요.'),
    'datetime-local': (_fill_datetime, '날짜와 시간을 함께 적어 주세요. 예: 2026-12-25 19:30'),
    'month': (_fill_month, '연도와 월을 적어 주세요. 예: 2026-12'),
    'week': (_fill_week, '주차는 2026-W52처럼 적어 주세요.'),
    'select': (None, ''),
}


def _match_option(value: str, options) -> int:
    """Index of the one enabled <option> that `value` names: exact label, else exact value, else unique part of a label."""
    fold = lambda text: ' '.join(str(text or '').split()).casefold()  # noqa: E731
    want = fold(value)
    live = [(idx, fold(opt.get('label')), fold(opt.get('value')), opt)
            for idx, opt in enumerate(options or ()) if isinstance(opt, dict) and not opt.get('disabled')]
    if want:
        for rule in (lambda label, val: label == want, lambda label, val: val == want, lambda label, val: want in label):
            hits = [idx for idx, label, val, _ in live if rule(label, val)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                break  # Several options fit: never pick one of them on the owner's behalf.
    names = [name for name in (redact_text(str(opt.get('label') or ''), 20) for *_, opt in live) if name]
    listed = ', '.join(names[:8]) + (f' 외 {len(names) - 8}개' if len(names) > 8 else '')
    raise LedgerError(400, f'“{redact_text(value, 20)}” 항목을 고를 수 없어요. 고를 수 있는 값: {listed or "없음"}')


def _fill_plan(kind: str, value: str, options=()) -> tuple[str, object]:
    """How an input of `kind` takes `value`: ('fill', text in the control's own format) or ('select', option index)."""
    spec = _FILL_KINDS.get(kind)
    if spec is None:
        raise LedgerError(409, _FILL_UNSUPPORTED)
    if kind == 'select':
        return 'select', _match_option(value, options)
    normalize, hint = spec
    text = normalize(value)
    if text is None:
        raise LedgerError(400, hint)
    return 'fill', text


# Eligibility, label and kind of one form control. Shared by the inspector and the pre-fill
# re-check so the two can never disagree about what counts as a fillable input.
_INPUT_META_JS = r"""(el) => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const fillKinds = __POBI_FILL_KINDS__;
  if (!el.matches('input, textarea, select') || el.matches(':disabled')) return null;
  const tp = (el.type || '').toLowerCase();
  if ((el.autocomplete || '').toLowerCase().startsWith('cc-')) return null;
  const kind = el.tagName === 'SELECT' ? 'select' : (tp || 'text');
  if (!fillKinds.includes(kind)) return null;
  const lbl = norm(([...(el.labels || [])].map(l => l.innerText).join(' ')) || el.placeholder || el.getAttribute('aria-label') || el.name || tp || '입력');
  if (!lbl) return null;
  return {label: lbl.slice(0, 40), kind, readonly: !!el.readOnly};
}""".replace('__POBI_FILL_KINDS__', json.dumps(sorted(_FILL_KINDS)))

_LIVE_INPUT_JS = r"""(el) => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const meta = (__POBI_INPUT_META__)(el);
  if (!meta || meta.kind !== 'select') return meta;
  meta.options = [...el.options].slice(0, 500).map(o => ({
    label: norm(o.label || o.text).slice(0, 40),
    value: String(o.value).slice(0, 40),
    disabled: o.disabled || !!(o.parentElement && o.parentElement.matches('optgroup:disabled')),
  }));
  return meta;
}""".replace('__POBI_INPUT_META__', _INPUT_META_JS)


# Text of the row a button sits in. Identical labels ("좌석선택" x N) are only told apart by it, so it is
# bound into snapshot_id and re-read right before the real click.
_BTN_CTX_JS = r"""(el) => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const row = el.closest('tr, li, [role=row], [role=listitem], article, [data-rail-row], .rail-row');
  if (row && row !== document.body) return norm(row.innerText).slice(0, 200);
  let ctx = '';
  for (let a = el.parentElement, depth = 0; a && a !== document.body && depth < 6; a = a.parentElement, depth++) {
    const t = norm(a.innerText);
    if (t.length > 200) break;
    ctx = t;
  }
  return ctx;
}"""

_LIVE_BTN_JS = r"""(el) => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const ctxOf = __POBI_BTN_CTX__;
  const inputMeta = __POBI_INPUT_META__;
  let label;
  if (el.hasAttribute('data-pobi-btn')) {
    const meta = inputMeta(el);
    const base = meta ? meta.label : '';
    const val = norm(el.value || '');
    label = (base && val) ? (base + ': ' + val).slice(0, 48) : (base || val);
  } else {
    const imgAlt = (el.querySelector && el.querySelector('img[alt]')) ? (el.querySelector('img[alt]').getAttribute('alt') || '') : '';
    label = norm(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || imgAlt || ''));
  }
  return {
    label,
    ctx: ctxOf(el),
  };
}""".replace('__POBI_BTN_CTX__', _BTN_CTX_JS).replace('__POBI_INPUT_META__', _INPUT_META_JS)

_INSPECT_DOM_JS = r"""() => {
  const visible = e => e && e.checkVisibility && e.checkVisibility({checkOpacity:true, checkVisibilityCSS:true}) && !!e.getClientRects().length;
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const ctxOf = __POBI_BTN_CTX__;
  const inputMeta = __POBI_INPUT_META__;
  const body = norm(document.body ? document.body.innerText : '');
  const hasCaptcha = !!document.querySelector('.g-recaptcha,.h-captcha,.cf-turnstile,[data-sitekey],iframe[src*="challenges.cloudflare.com"]');
  const hasPassword = !![...document.querySelectorAll('input[type=password]')].some(visible);
  const hasOtp = !![...document.querySelectorAll('input[autocomplete="one-time-code"]')].some(visible);
  const hasCc = !![...document.querySelectorAll('input[autocomplete^="cc-"]')].some(visible);

  document.querySelectorAll('[data-pobi-wid]').forEach(el => el.removeAttribute('data-pobi-wid'));
  document.querySelectorAll('[data-pobi-btn]').forEach(el => el.removeAttribute('data-pobi-btn'));

  const skipBoilerplate = /^(본문\s*바로가기|주메뉴\s*바로가기|이용약관|개인정보처리방침|여객운송약관.*|이메일무단수집거부|저작권정책|지원\s*브라우저\s*안내|관련\s*사이트|인쇄|팝업열기|Language)$/i;
  const actionRe = /열차\s*조회|더보기|예매|예약|선택|일반실|특실|매진임박|입석|결제|발권|취소|신청|장바구니|적용|확인|다음|이전|\d{1,2}시|\d{1,2}:\d{2}|[\d,]+원/;
  const modalSel = '[role="dialog"], [aria-modal="true"], .layer_pop, .pop_wrap, .modal, .ui-datepicker, [class*="layer"], [class*="popup"], [class*="pop_"], [class*="_pop"], [class*="modal"], [class*="Modal"], [class*="Layer"], [class*="Dialog"]';
  const closestModal = (el) => {
    const m = el ? el.closest(modalSel) : null;
    return (m && m !== document.documentElement && m !== document.body) ? m : null;
  };
  const isOccludedInViewport = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return true;
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    if (cx >= 0 && cy >= 0 && cx <= window.innerWidth && cy <= window.innerHeight) {
      const topEl = document.elementFromPoint(cx, cy);
      if (topEl && topEl !== el && !el.contains(topEl) && !topEl.contains(el)) {
        const topModal = closestModal(topEl);
        const elModal = closestModal(el);
        // Only skip when occluded by a different foreground modal/overlay (not a sticky footer inside the same scrollable modal).
        if (topModal && topModal !== elModal) return true;
        if (!elModal && topEl.closest('[class*="sticky"], [class*="fixed"]')) return false;
        if (!elModal && topModal) return true;
      }
    }
    return false;
  };
  const rawBtns = [];
  const seenBtnEls = new Set();
  const btnNodes = [...document.querySelectorAll('button, a[href], input[type=submit], input[type=button], input[type=radio], [role=button], [role=option], [role=tab], [role=radio]')];
  for (let order = 0; order < btnNodes.length; order++) {
    const el = btnNodes[order];
    if (!visible(el) || el.matches(':disabled,[aria-disabled=true]') || isOccludedInViewport(el)) continue;
    const imgAlt = (el.querySelector && el.querySelector('img[alt]')) ? (el.querySelector('img[alt]').getAttribute('alt') || '') : '';
    const label = norm(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || imgAlt || ''));
    if (!label || label.length > 48 || skipBoilerplate.test(label)) continue;
    const inModal = !!closestModal(el);
    const inMain = inModal || !!el.closest('main, table, .tckList, .sub_content');
    const inChrome = !inMain && !!el.closest('header, nav, footer, .gnb, #header, #footer');
    const r = el.getBoundingClientRect();
    const inView = r.bottom > 0 && r.top < window.innerHeight && r.right > 0 && r.left < window.innerWidth;
    const isSelected = (
      el.getAttribute('aria-pressed') === 'true'
      || el.getAttribute('aria-selected') === 'true'
      || el.getAttribute('aria-checked') === 'true'
      || /\b(?:on|active|selected|is_selected|checked)\b/i.test(el.className || '')
    );
    const score = (inModal ? 10 : 0) + (inView ? 3 : 0) + (actionRe.test(label) ? 2 : 0) + (inMain ? 2 : 0) - (inChrome ? 2 : 0);
    seenBtnEls.add(el);
    rawBtns.push({el, label, score, order, selected: isSelected});
  }
  const calCells = [...document.querySelectorAll('[class*="_cell_"], [role=gridcell]')];
  for (let ci = 0; ci < calCells.length; ci++) {
    const el = calCells[ci];
    if (seenBtnEls.has(el) || !visible(el) || el.matches(':disabled,[aria-disabled=true]') || isOccludedInViewport(el)) continue;
    if (el.querySelector('[class*="_cell_"]')) continue;
    const label = norm(el.innerText || '');
    if (!/^(?:[1-9]|[12]\d|3[01])(?:\s*오늘)?$/.test(label)) continue;
    const cs = getComputedStyle(el);
    if (cs.pointerEvents === 'none' || Number(cs.opacity || '1') < 0.5) continue;
    seenBtnEls.add(el);
    rawBtns.push({el, label, score: 8, order: btnNodes.length + ci, selected: /\b(?:selected|active|on)\b/i.test(el.className || '')});
  }
  rawBtns.sort((a, b) => (b.score - a.score) || (a.order - b.order));
  const buttons = [];
  for (const item of rawBtns) {
    if (buttons.length >= 72) break;
    const id = buttons.length;
    item.el.setAttribute('data-pobi-wid', 'btn-' + id);
    const bObj = {id, label: item.label, ctx: ctxOf(item.el)};
    if (item.selected) bObj.selected = true;
    buttons.push(bObj);
  }

  const inputs = [];
  const fieldValues = {};
  let editableCount = 0;
  const inNodes = [...document.querySelectorAll('input, textarea, select')];
  for (const el of inNodes) {
    if (!visible(el)) continue;
    const meta = inputMeta(el);
    if (!meta) continue;
    const rawVal = norm(el.tagName === 'SELECT' && el.selectedOptions && el.selectedOptions[0] ? (el.selectedOptions[0].label || el.selectedOptions[0].text || '') : (el.value || ''));
    if (rawVal && Object.keys(fieldValues).length < 12) {
      fieldValues[meta.label] = rawVal.slice(0, 40);
    }
    if (meta.readonly && meta.kind !== 'select' && buttons.length < 72 && !el.hasAttribute('data-pobi-wid')) {
      const rect = el.getBoundingClientRect();
      const topEl = (rect.width > 0 && rect.height > 0)
        ? document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2)
        : null;
      const clickTarget = (topEl && topEl !== el && !el.contains(topEl) && topEl.closest('a[href], button, [role=button]')) || null;
      if (clickTarget && clickTarget.hasAttribute('data-pobi-wid')) {
        // An interactive overlay link/button (e.g. Korail <a title="출발일" class="btn_pop">) already covers this readonly field; let that button be clicked directly without duplicating or mutating its click-guard ctx.
      } else {
        const bid = buttons.length;
        const rawVal = norm(el.value || '');
        const roLabel = rawVal ? (meta.label + ': ' + rawVal).slice(0, 48) : meta.label;
        el.setAttribute('data-pobi-btn', 'btn-' + bid);
        buttons.push({id: bid, label: roLabel, ctx: ctxOf(el)});
      }
    }
    if (el.hasAttribute('data-pobi-wid')) continue;
    if (!meta.readonly) {
      if (editableCount >= 8) continue;
      editableCount++;
    } else if (inputs.length >= 16) {
      continue;
    }
    const id = inputs.length;
    el.setAttribute('data-pobi-wid', 'in-' + id);
    inputs.push({id, label: meta.label, kind: meta.kind, readonly: meta.readonly});
  }

  const toMin = (hhmm) => {
    const m = /^(\d{1,2}):(\d{2})$/.exec(hhmm || '');
    return m ? (Number(m[1]) * 60 + Number(m[2])) : null;
  };
  const path = location.pathname || '';
  const isMyTicketPath = /\/ticket\/myticket|\/hpg\/hta\/02/i.test(path);
  const isSearchPath = /\/ticket\/search|\/mrs\/rotinf/i.test(path);
  const isReservationHoldPath = !isMyTicketPath && /\/ticket\/reservation|\/mrs\/mrstck/i.test(path);

  const classifySeatCell = (cellTxt) => {
    if (!cellTxt) return '';
    if (/매진(?!임박)/.test(cellTxt) && !/입석/.test(cellTxt)) return '매진';
    if (/입석\s*\+\s*좌석|입석/.test(cellTxt)) return '입석+좌석';
    if (/매진임박|예약하기|예약가능|선택|[\d,]+원/.test(cellTxt)) return '예약가능';
    if (/신청하기|예약대기/.test(cellTxt) && !/마감/.test(cellTxt)) return '예약대기';
    return '';
  };

  const getHeaderMap = (tbl) => {
    const map = {stdIdx: -1, firstIdx: -1, waitIdx: -1};
    if (!tbl) return map;
    const ths = [...tbl.querySelectorAll('thead th, tr:first-child th')];
    ths.forEach((th, idx) => {
      const h = norm(th.innerText);
      if (map.stdIdx < 0 && h.includes('일반실')) map.stdIdx = idx;
      if (map.firstIdx < 0 && h.includes('특실')) map.firstIdx = idx;
      if (map.waitIdx < 0 && h.includes('예약대기')) map.waitIdx = idx;
    });
    return map;
  };

  const railRows = [];
  if (!isMyTicketPath && !isReservationHoldPath) {
    const rowNodes = [...document.querySelectorAll('tr, [data-rail-row], .rail-row, li')];
    for (const row of rowNodes) {
      if (railRows.length >= 12 || !visible(row)) continue;
      if (row.tagName === 'LI' && row.querySelector('tr, li')) continue;
      const text = norm(row.innerText);
      if (!/(KTX|SRT|ITX|새마을|무궁화|누리로)/i.test(text) || !/\d{1,2}:\d{2}/.test(text)) continue;
      const trainM = text.match(/(KTX(?:[-\s]?(?:산천|청룡|이음))?|SRT|ITX(?:[-\s]?[가-힣A-Za-z]+)?|새마을호?|무궁화호?|누리로)\s*0*\d{1,4}/i);
      if (!trainM && !row.hasAttribute('data-rail-row')) continue;
      const times = text.match(/\b\d{1,2}:\d{2}\b/g) || [];
      const durM = text.match(/소요시간\s*:?\s*(?:(\d+)\s*시간)?\s*(?:(\d+)\s*분)?/);
      let durMin = null;
      if (durM && (durM[1] || durM[2])) {
        durMin = (Number(durM[1] || 0) * 60) + Number(durM[2] || 0);
      } else if (times.length >= 2) {
        const dm = toMin(times[0]), am = toMin(times[1]);
        if (dm !== null && am !== null) durMin = (am - dm + 1440) % 1440;
      }
      const viaM = text.match(/((?:구포|수원|서대구|영등포)\s*(?:정차|경유))/);
      const fareM = text.match(/[\d,]+원/);

      const cells = row.tagName === 'TR' && row.cells ? [...row.cells] : [];
      const hMap = cells.length ? getHeaderMap(row.closest('table')) : {stdIdx: -1, firstIdx: -1, waitIdx: -1};
      const stdCell = hMap.stdIdx >= 0 && hMap.stdIdx < cells.length ? cells[hMap.stdIdx] : null;
      const firstCell = hMap.firstIdx >= 0 && hMap.firstIdx < cells.length ? cells[hMap.firstIdx] : null;
      const waitCell = hMap.waitIdx >= 0 && hMap.waitIdx < cells.length ? cells[hMap.waitIdx] : null;
      const stdCellText = stdCell ? norm(stdCell.innerText) : '';
      const firstCellText = firstCell ? norm(firstCell.innerText) : '';
      const waitCellText = waitCell ? norm(waitCell.innerText) : '';

      const stdText = text.replace(/특실\s*(?:매진임박|매진|예약가능|예약하기|선택|[\d,]+원)/g, ' ');
      const stdSoldCount = (stdText.match(/매진(?!임박)/g) || []).length;
      let stdState = row.getAttribute('data-standard') || '';
      if (!stdState && stdCellText) {
        stdState = classifySeatCell(stdCellText) || '매진';
      }
      if (!stdState) {
        if (/일반실\s*매진(?!임박)/.test(text)) stdState = '매진';
        else if (/입석\s*\+\s*좌석/.test(stdText)) stdState = '입석+좌석';
        else if (/매진임박|예약하기|예약가능/.test(stdText) || (/일반실/.test(stdText) && /[\d,]+원/.test(stdText))) stdState = '예약가능';
        else if (/예약대기|신청하기/.test(stdText) && !/예약대기\s*마감/.test(stdText)) stdState = '예약대기';
        else if (stdSoldCount >= 1 && !/예약가능|예약하기|선택|[\d,]+원/.test(stdText)) stdState = '매진';
        else stdState = (/[\d,]+원/.test(stdText) || /일반실|예약/.test(stdText) ? '예약가능' : '확인');
      }

      let firstState = row.getAttribute('data-first') || '';
      if (!firstState && firstCellText) {
        firstState = classifySeatCell(firstCellText) === '예약가능' ? '예약가능' : '매진';
      }
      if (!firstState) {
        firstState = /특실\s*매진(?!임박)/.test(text)
          ? '매진'
          : (/특실\s*(?:매진임박|예약|가능|선택|[\d,]+원)/.test(text) ? '예약가능' : '매진');
      }

      let waitState = row.getAttribute('data-waitlist') || '';
      if (!waitState && waitCellText) {
        waitState = (/신청하기|가능|예약대기/.test(waitCellText) && !/마감|매진/.test(waitCellText)) ? '가능' : '마감';
      }
      if (!waitState) {
        waitState = (/예약대기\s*가능|예약대기|신청하기/.test(stdText) && !/예약대기\s*마감/.test(stdText)) ? '가능' : '마감';
      }

      const btnScope = (stdCell && stdState !== '매진') ? stdCell : ((firstCell && firstState === '예약가능') ? firstCell : row);
      const rawRowBtns = [...btnScope.querySelectorAll('button, a[href], input[type=submit], input[type=button], [role=button]')].filter(b => visible(b) && !b.matches(':disabled,[aria-disabled=true]'));
      const bookEl = rawRowBtns.find(b => {
        const lbl = norm(b.tagName === 'INPUT' ? b.value : (b.innerText || b.getAttribute('aria-label') || ''));
        return /매진임박|일반실|[\d,]+원|예약하기|예약가능|선택|입석/.test(lbl) && !/운임요금|매진$|^특실\s*매진|예약대기|신청하기/.test(lbl);
      }) || null;
      let bookId = null;
      let bookLabel = '';
      if (bookEl) {
        bookLabel = norm(bookEl.tagName === 'INPUT' ? bookEl.value : (bookEl.innerText || bookEl.getAttribute('aria-label') || ''));
        let wid = bookEl.getAttribute('data-pobi-wid') || '';
        if (!wid.startsWith('btn-') && buttons.length < 36) {
          const newId = buttons.length;
          wid = 'btn-' + newId;
          bookEl.setAttribute('data-pobi-wid', wid);
          buttons.push({id: newId, label: bookLabel, ctx: ctxOf(bookEl)});
        }
        bookId = wid.startsWith('btn-') ? Number(wid.slice(4)) : null;
      }

      railRows.push({
        train: trainM ? norm(trainM[0]) : '열차',
        departure: times[0] || '',
        arrival: times[1] || '',
        durationMinutes: durMin,
        durationText: durMin ? (Math.floor(durMin / 60) + '시간 ' + (durMin % 60) + '분') : '',
        via: viaM ? norm(viaM[1]) : '',
        standard: stdState,
        first: firstState,
        waitlist: waitState,
        fare: row.getAttribute('data-fare') || (fareM ? fareM[0] : ''),
        bookButtonId: Number.isInteger(bookId) ? bookId : null,
        buttonLabel: bookLabel,
      });
    }
  }

  let railHold = null;
  const dlMatches = [...body.matchAll(/결제기한\s*:?\s*(\d{4}[.\-/]\s*\d{1,2}[.\-/]\s*\d{1,2}\.?\s*\d{1,2}:\d{2})/g)];
  const dlM = dlMatches.length ? dlMatches[0] : null;
  const seatM = body.match(/((?:일반실|특실)\s*\d+호차\s*[0-9A-Z]+(?:\s*\([가-힣\s·]+\))?)/);
  if (!isMyTicketPath && (isReservationHoldPath || (!isSearchPath && (dlM || seatM)) || (dlM && seatM))) {
    railHold = {
      paymentDeadline: dlM ? norm(dlM[1]) : '',
      heldCount: dlMatches.length || (seatM || isReservationHoldPath ? 1 : 0),
      seatDetail: seatM ? norm(seatM[1]) : '',
    };
  }

  let naverSearchCards = [];
  if (/search\.naver\.com/i.test(location.hostname || '')) {
    const adRe = /(?:^|\s)(?:파워링크|스폰서|광고|AD)(?:\s|$)/i;
    const seenTitle = new Set();
    const candNodes = [...document.querySelectorAll('li, article, section, [data-search-card]')];
    for (const node of candNodes) {
      if (naverSearchCards.length >= 8 || !visible(node)) continue;
      if (node.querySelector('article, [data-search-card]')) continue;
      const rawText = norm(node.innerText);
      if (!rawText || rawText.length < 12) continue;
      const isAd = adRe.test(rawText) || !!node.querySelector('[data-ad], .ad_badge, .link_ad');
      const titleEl = node.querySelector('a, h2, h3, strong, .title');
      const titleText = norm(titleEl ? titleEl.innerText : rawText.slice(0, 60));
      if (!titleText || seenTitle.has(titleText)) continue;
      seenTitle.add(titleText);
      const dateM = rawText.match(/\b20\d{2}[.\-/]\d{1,2}[.\-/]\d{1,2}\b/);
      let sourceKind = 'web';
      if (/지식iN|지식인/i.test(rawText)) sourceKind = 'kin';
      else if (/블로그/i.test(rawText)) sourceKind = 'blog';
      else if (/카페/i.test(rawText)) sourceKind = 'cafe';
      else if (/플레이스|위치|영업/i.test(rawText)) sourceKind = 'place';
      else if (/뉴스|기사/i.test(rawText)) sourceKind = 'news';
      naverSearchCards.push({
        source_kind: isAd ? 'ad' : sourceKind,
        title: titleText.slice(0, 80),
        date: dateM ? dateM[0] : '',
        snippet: rawText.slice(0, 140),
        is_ad: isAd,
      });
    }
  }

  let naverShoppingCards = [];
  if (/shopping\.naver\.com/i.test(location.hostname || '')) {
    const rawShopNodes = [...document.querySelectorAll(
      '[class*="product_list_item__"], [class*="adProduct_list_item__"], [class*="adProduct_item_inner__"], [class*="basicList_item__"]'
    )];
    const topShopNodes = rawShopNodes.filter(
      el => visible(el) && !rawShopNodes.some(other => other !== el && other.contains(el))
    );
    for (const node of topShopNodes) {
      if (naverShoppingCards.length >= 16) break;
      const cls = (node.className || '').toString();
      const rawText = norm(node.innerText);
      if (!rawText || !/\d\s*원/.test(rawText)) continue;
      const isAd = /adProduct/i.test(cls)
        || !!node.querySelector('[class*="ad_badge"], [class*="ad_mark"], [data-ad]')
        || /(?:^|\s)광고(?:\s|$)/.test(rawText);
      const titleEl = node.querySelector(
        '[class*="product_info_tit"], [class*="adProduct_info_tit"], [class*="product_title"], [class*="title"]'
      );
      const mallEl = node.querySelector(
        '[class*="product_mall_title"], [class*="adProduct_mall"], [class*="mall"]'
      );
      const linkEl = node.querySelector('[data-pobi-wid^="btn-"]');
      const wid = linkEl ? (linkEl.getAttribute('data-pobi-wid') || '') : '';
      const bid = wid.startsWith('btn-') ? Number(wid.slice(4)) : null;
      naverShoppingCards.push({
        title: norm(titleEl ? titleEl.innerText : '').slice(0, 100),
        mall: norm(mallEl ? mallEl.innerText : '').slice(0, 40),
        text: rawText.slice(0, 260),
        is_ad: isAd,
        button_id: Number.isInteger(bid) ? bid : null,
      });
    }
  }

  return {
    url: location.href,
    title: norm(document.title),
    excerpt: body.slice(0, 700),
    hasCaptcha,
    hasPassword,
    hasOtp,
    hasCc,
    buttons,
    inputs,
    fieldValues,
    railRows,
    railHold,
    naverSearchCards,
    naverShoppingCards,
  };
}""".replace('__POBI_BTN_CTX__', _BTN_CTX_JS).replace('__POBI_INPUT_META__', _INPUT_META_JS)


def _private_dir(path: Path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise LedgerError(503, '맥의 포비 전용 Chrome 프로필 권한을 확인해 주세요.')


_SCREEN_CHANGED = '화면 내용이 바뀌었어요. ‘다시 확인’을 눌러 최신 화면을 불러와 주세요.'
_STEP_FAILED = '이 단계를 끝까지 확인하지 못해 멈췄어요. ‘다시 확인’으로 현재 화면을 확인해 주세요.'


def classify_observation_gate(
    raw: dict,
    *,
    allow_empty_url: bool = False,
    include_raw_gate: bool = True,
) -> str | None:
    """Single canonical safety-gate classifier shared by driver, poller, formatter, and offline replay."""
    url = str(raw.get('url') or '')
    url_gate = classify_url_safety(url) if (url or not allow_empty_url) else None
    raw_gate = raw.get('gate') if include_raw_gate else None
    excerpt = str(raw.get('excerpt') or '')
    if url_gate == 'blocked' or raw_gate == 'blocked':
        return 'blocked'
    if url_gate == 'payment' or raw_gate == 'payment' or raw.get('hasCc') or _PAYMENT_TEXT.search(excerpt):
        return 'payment'
    if (
        url_gate == 'login'
        or raw_gate == 'login'
        or raw.get('hasPassword')
        or raw.get('hasOtp')
        or _LOGIN_TEXT.search(excerpt)
    ):
        return 'login'
    if raw_gate == 'captcha' or raw.get('hasCaptcha') or _CAPTCHA_TEXT.search(excerpt):
        return 'captcha'
    return None


def _macos_chrome_bundle(chrome: Path) -> Path | None:
    if sys.platform != 'darwin' or len(chrome.parts) < 3:
        return None
    if chrome.parts[-3:-1] != ('Contents', 'MacOS'):
        return None
    bundle = chrome.parents[2]
    if bundle.suffix == '.app' and bundle.is_dir():
        return bundle
    return None


class _PlaywrightCdpDriver:
    """Controls the owner's isolated Chrome profile via loopback CDP (no default Chrome profile access)."""

    def __init__(self, base_dir: Path, port: int, *, headless: bool | None = None):
        self.base_dir = base_dir
        self.port = port
        self.headless = bool(
            os.environ.get('POBI_HEADLESS_BROWSER') == '1'
            if headless is None
            else headless
        )
        self._active_url: str | None = None
        self._parent_url: str | None = None
        self._proc: subprocess.Popen | None = None

    def has_back_tab(self) -> bool:
        return bool(self._parent_url)

    def get_parent_url(self) -> str | None:
        return self._parent_url

    def _pid_file(self) -> Path:
        return self.base_dir / 'chrome.pid'

    def _listeners(self) -> list[str]:
        run = subprocess.run(
            ['/usr/sbin/lsof', '-nP', f'-iTCP:{self.port}', '-sTCP:LISTEN', '-Fpn'],
            capture_output=True,
            timeout=3,
            check=False,
        )
        if run.returncode == 1 and not run.stdout and not run.stderr:
            return []
        if run.returncode or run.stderr:
            raise LedgerError(503, '맥의 포비 전용 Chrome 포트를 확인할 수 없어요.')
        return [
            line for line in run.stdout.decode('ascii', errors='ignore').splitlines()
            if line.startswith(('p', 'n'))
        ]

    def is_running(self) -> bool:
        try:
            pid = self._pid_file().read_text().strip()
            if not pid.isdecimal():
                return False
            listeners = self._listeners()
            return listeners == [f'p{pid}', f'n127.0.0.1:{self.port}']
        except (OSError, subprocess.SubprocessError, LedgerError):
            return False

    def _ensure_browser(self):
        chrome = resolve_chrome_executable()
        if chrome is None or not playwright_available():
            raise LedgerError(503, '맥에서 Google Chrome 및 Playwright 환경을 확인해 주세요.')
        _private_dir(self.base_dir)
        _private_dir(self.base_dir / 'profile')
        with (self.base_dir / 'launch.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not self.is_running():
                if self._listeners():
                    raise LedgerError(503, f'포트 {self.port}이 다른 프로그램에서 사용 중이에요.')
                chrome_args = [
                    f"--user-data-dir={self.base_dir / 'profile'}",
                    '--remote-debugging-address=127.0.0.1',
                    f'--remote-debugging-port={self.port}',
                    '--enable-automation',
                    '--no-first-run',
                    '--no-default-browser-check',
                    '--disable-background-timer-throttling',
                    '--disable-backgrounding-occluded-windows',
                    '--disable-renderer-backgrounding',
                ]
                if self.headless:
                    chrome_args.extend(['--headless=new', '--window-size=1280,900'])
                chrome_args.append('about:blank')

                bundle = None if self.headless else _macos_chrome_bundle(chrome)
                if bundle is not None:
                    res = subprocess.run(
                        ['/usr/bin/open', '-g', '-n', '-a', str(bundle), '--args', *chrome_args],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=6,
                        check=False,
                    )
                    if res.returncode != 0:
                        raise LedgerError(503, '맥에서 포비 전용 Chrome을 시작하지 못했어요.')
                    deadline = time.monotonic() + 8
                    while True:
                        listeners = self._listeners()
                        if (
                            len(listeners) == 2
                            and listeners[0].startswith('p')
                            and listeners[0][1:].isdecimal()
                            and listeners[1] == f'n127.0.0.1:{self.port}'
                        ):
                            self._pid_file().write_text(listeners[0][1:])
                            if self.is_running():
                                break
                        if time.monotonic() >= deadline:
                            self.shutdown()
                            raise LedgerError(503, '맥에서 포비 전용 Chrome을 시작하지 못했어요.')
                        time.sleep(0.15)
                else:
                    proc = subprocess.Popen(
                        [str(chrome), *chrome_args],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    self._proc = proc
                    self._pid_file().write_text(str(proc.pid))
                    deadline = time.monotonic() + 8
                    while not self.is_running():
                        if proc.poll() is not None or time.monotonic() >= deadline:
                            try:
                                proc.terminate()
                                proc.wait(timeout=2)
                            except Exception:
                                try:
                                    proc.kill()
                                except Exception:
                                    pass
                            self._proc = None
                            self._pid_file().unlink(missing_ok=True)
                            raise LedgerError(503, '맥에서 포비 전용 Chrome을 시작하지 못했어요.')
                        time.sleep(0.15)

    def _ps_command(self, pid: int) -> str | None:
        if type(pid) is not int or pid <= 0:
            return None
        try:
            res = subprocess.run(
                ['/bin/ps', '-p', str(pid), '-o', 'command='],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if res.returncode != 0:
            return None
        out = (res.stdout or '').strip()
        return out or None

    def _matches_owned_chrome(self, pid: int) -> bool:
        cmdline = self._ps_command(pid)
        if not cmdline:
            return False
        profile_dir = self.base_dir / 'profile'
        candidates = {str(profile_dir)}
        try:
            candidates.add(str(profile_dir.resolve()))
        except OSError:
            pass
        has_profile = any(
            re.search(rf'(?:^|\s)--user-data-dir={re.escape(cand)}(?:\s|$)', cmdline) is not None
            for cand in candidates
        )
        has_port = re.search(rf'(?:^|\s)--remote-debugging-port={int(self.port)}(?:\s|$)', cmdline) is not None
        return has_profile and has_port

    def shutdown(self) -> None:
        proc = self._proc
        self._proc = None
        handled_pid: int | None = None
        if proc is not None:
            raw_proc_pid = getattr(proc, 'pid', None)
            if type(raw_proc_pid) is int and raw_proc_pid > 0:
                handled_pid = raw_proc_pid
            if proc.poll() is None and handled_pid is not None and self._matches_owned_chrome(handled_pid):
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    if self._matches_owned_chrome(handled_pid):
                        try:
                            proc.kill()
                            proc.wait(timeout=2)
                        except Exception:
                            pass
        try:
            pid_file = self._pid_file()
            if pid_file.is_file():
                raw_pid = pid_file.read_text().strip()
                if raw_pid.isdecimal():
                    import signal
                    pid_int = int(raw_pid)
                    need_pid_kill = pid_int > 0 and (
                        pid_int != handled_pid or (proc is not None and proc.poll() is None)
                    )
                    if need_pid_kill and self._matches_owned_chrome(pid_int):
                        try:
                            os.kill(pid_int, signal.SIGTERM)
                        except OSError:
                            pass
                        try:
                            if os.getpgid(pid_int) == pid_int:
                                os.killpg(pid_int, signal.SIGTERM)
                        except OSError:
                            pass
                        deadline = time.monotonic() + 1.5
                        while time.monotonic() < deadline:
                            try:
                                listeners = self._listeners()
                            except Exception:
                                break
                            if not any(x == f'p{pid_int}' for x in listeners):
                                break
                            time.sleep(0.1)
                        else:
                            if self._matches_owned_chrome(pid_int):
                                try:
                                    os.kill(pid_int, signal.SIGKILL)
                                except OSError:
                                    pass
                pid_file.unlink(missing_ok=True)
        except Exception:
            pass

    @contextmanager
    def _context(self):
        if not self.is_running():
            raise LedgerError(409, '먼저 맥 전용 Chrome에서 사이트를 열어 주세요.')
        for key in ('NO_PROXY', 'no_proxy'):
            cur = os.environ.get(key, '')
            parts = [p.strip() for p in cur.split(',') if p.strip()]
            for lo in ('127.0.0.1', 'localhost'):
                if lo not in parts:
                    parts.append(lo)
            os.environ[key] = ','.join(parts)
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            saved_proxy = {k: os.environ.pop(k) for k in ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'all_proxy', 'ALL_PROXY') if k in os.environ}
            try:
                browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{self.port}', timeout=4000)
            finally:
                os.environ.update(saved_proxy)
            session = browser.new_browser_cdp_session()
            try:
                args = session.send('Browser.getBrowserCommandLine')['arguments']
            finally:
                session.detach()
            if (
                f"--user-data-dir={self.base_dir / 'profile'}" not in args
                or '--remote-debugging-address=127.0.0.1' not in args
                or f'--remote-debugging-port={self.port}' not in args
                or not browser.contexts
            ):
                raise LedgerError(503, '포비 전용 Chrome 프로필을 확인할 수 없어요.')
            yield browser.contexts[0]

    def _pick_page(self, context):
        pages = [p for p in context.pages if not p.is_closed()]
        if self._active_url:
            for p in reversed(pages):
                if p.url == self._active_url:
                    return p
        non_blank = [p for p in pages if p.url and p.url != 'about:blank']
        if non_blank:
            return non_blank[-1]
        if pages:
            return pages[-1]
        return None

    _REDIRECT_HOSTS = frozenset({'cr.shopping.naver.com', 'adcr.naver.com', 'link.coupang.com'})

    def _settle_redirect_if_needed(self, page) -> None:
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            cur_url = str(getattr(page, 'url', '') or '')
            parsed = urlsplit(cur_url)
            host = (parsed.hostname or '').lower()
            is_redir = (
                cur_url in ('', 'about:blank')
                or host in self._REDIRECT_HOSTS
                or 'redirect' in parsed.path.lower()
            )
            if not is_redir:
                break
            try:
                page.wait_for_timeout(250)
            except Exception:
                break

    def _cap_open_pages(self, ctx, keep_pages: set) -> None:
        live = [p for p in ctx.pages if not p.is_closed()]
        while len(live) > 6:
            victim = next(
                (p for p in live if p not in keep_pages and p.url != self._parent_url),
                live[0],
            )
            if victim in keep_pages:
                break
            try:
                victim.close()
            except Exception:
                break
            live = [p for p in ctx.pages if not p.is_closed()]

    def open_url(self, url: str) -> dict:
        self._ensure_browser()
        with self._context() as ctx:
            self._parent_url = None
            matches = [p for p in ctx.pages if not p.is_closed() and p.url == url]
            if matches:
                page = matches[-1]
            else:
                blank = next(
                    (p for p in ctx.pages if not p.is_closed() and p.url in ('about:blank', '')),
                    None,
                )
                page = blank if blank is not None else ctx.new_page()
                try:
                    page.goto(url, wait_until='domcontentloaded', timeout=15000)
                    page.wait_for_timeout(600)
                except Exception:
                    if blank is None:
                        try:
                            page.close()
                        except Exception:
                            pass
                    raise LedgerError(502, '웹 페이지를 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요.')
                self._cap_open_pages(ctx, {page})
            self._active_url = page.url
            return self._read_page(page, settle=True)

    def observe(self) -> dict:
        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is None or page.url == 'about:blank':
                raise LedgerError(409, '열려 있는 포비 웹 탭이 없어요. 먼저 사이트를 열어 주세요.')
            self._active_url = page.url
            return self._read_page(page, settle=True)

    def click(self, target_id: int, *, guard=None) -> dict:
        """Click a tagged button. `guard(live_label, live_ctx)` sees the node as it is now, not as it was observed."""
        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is None:
                raise LedgerError(409, '열려 있는 포비 웹 탭이 없어요.')
            loc = page.locator(f'[data-pobi-wid="btn-{target_id}"], [data-pobi-btn="btn-{target_id}"]')
            if loc.count() != 1:
                raise LedgerError(409, '선택한 버튼을 찾을 수 없어요. 다시 확인해 주세요.')
            if guard is not None:
                live = loc.evaluate(_LIVE_BTN_JS)
                if not isinstance(live, dict) or not guard(str(live.get('label') or ''), str(live.get('ctx') or '')):
                    raise LedgerError(409, _SCREEN_CHANGED)
            before_pages = [p for p in ctx.pages if not p.is_closed()]
            before_url = page.url
            loc.click(timeout=5000)
            page.wait_for_timeout(700)
            after_pages = [p for p in ctx.pages if not p.is_closed()]
            popups = [p for p in after_pages if p not in before_pages]
            if popups:
                popup = popups[-1]
                self._parent_url = before_url
                try:
                    popup.wait_for_load_state('domcontentloaded', timeout=4000)
                except Exception:
                    pass
                self._settle_redirect_if_needed(popup)
                self._cap_open_pages(ctx, {page, popup})
                page = popup
            else:
                self._settle_redirect_if_needed(page)
            self._active_url = page.url
            return self._read_page(page, settle=True)

    def back_tab(self) -> dict | None:
        if not self.is_running() or not self._parent_url:
            self._parent_url = None
            return None
        target_parent = self._parent_url
        with self._context() as ctx:
            current = self._pick_page(ctx)
            pages = [p for p in ctx.pages if not p.is_closed()]
            parent = next((p for p in reversed(pages) if p.url == target_parent), None)
            created_parent = False
            if parent is None or parent.is_closed():
                if classify_url_safety(target_parent) == 'blocked':
                    self._parent_url = None
                    return None
                parent = ctx.new_page()
                created_parent = True
                try:
                    parent.goto(target_parent, wait_until='domcontentloaded', timeout=15000)
                    parent.wait_for_timeout(400)
                except Exception:
                    try:
                        parent.close()
                    except Exception:
                        pass
                    raise LedgerError(502, '이전 목록 페이지를 다시 열지 못했어요.')
            self._parent_url = None
            if current is not None and current is not parent:
                try:
                    current.close()
                except Exception:
                    pass
            self._active_url = parent.url
            return self._read_page(parent)

    def has_naver_auth_cookies(self) -> bool | None:
        if not self.is_running():
            return None
        try:
            with self._context() as ctx:
                cookies = ctx.cookies('https://www.naver.com')
                return any(c.get('name') in ('NID_AUT', 'NID_SES') and c.get('value') for c in cookies)
        except Exception:
            return None

    def has_kakao_auth_cookies(self) -> bool | None:
        if not self.is_running():
            return None
        try:
            with self._context() as ctx:
                cookies = ctx.cookies('https://accounts.kakao.com')
                return any(c.get('name') in ('_kawlt', '_karmt', '_kadu') and c.get('value') for c in cookies)
        except Exception:
            return None

    def fill(self, target_id: int, value: str, *, submit: bool = False, guard=None) -> dict:
        """Put `value` into a tagged input. `guard(live_label, live_kind)` sees the node as it is now, not as it was observed."""
        from playwright.sync_api import Error as PlaywrightError

        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is None:
                raise LedgerError(409, '열려 있는 포비 웹 탭이 없어요.')
            loc = page.locator(f'[data-pobi-wid="in-{target_id}"]')
            if loc.count() != 1:
                raise LedgerError(409, '입력칸을 찾을 수 없어요. 다시 확인해 주세요.')
            live = loc.evaluate(_LIVE_INPUT_JS)
            if not isinstance(live, dict):
                # The tagged node is no longer a fillable input (became a password field, got disabled, ...).
                raise LedgerError(409, _SCREEN_CHANGED)
            kind = str(live.get('kind') or '')
            if guard is not None and not guard(str(live.get('label') or ''), kind):
                raise LedgerError(409, _SCREEN_CHANGED)
            if kind != 'select' and live.get('readonly'):
                raise LedgerError(409, _FILL_READONLY)
            action, arg = _fill_plan(kind, value, live.get('options') or ())
            try:
                if action == 'select':
                    loc.select_option(index=arg, timeout=5000)
                else:
                    loc.fill(arg, timeout=5000)
            except PlaywrightError as exc:
                logging.warning('Web fill into %s input failed (%s)', kind, type(exc).__name__)
                raise LedgerError(409, _FILL_UNSUPPORTED) from None
            if submit and action == 'fill':
                # A <select> already fired change; Enter there would only open its native popup.
                try:
                    loc.press('Enter', timeout=3000)
                except PlaywrightError as exc:
                    logging.warning('Web fill submit on %s input failed (%s)', kind, type(exc).__name__)
                    raise LedgerError(409, _STEP_FAILED) from None
            page.wait_for_timeout(700)
            self._active_url = page.url
            return self._read_page(page, settle=True)

    def close_tab(self) -> bool:
        self._parent_url = None
        if not self.is_running():
            return False
        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is None:
                self._active_url = None
                return False
            page.close()
            self._active_url = None
            return True

    def _http_json_list(self, *, timeout: float = 0.5) -> list[dict] | None:
        from urllib.request import ProxyHandler, Request, build_opener

        opener = build_opener(ProxyHandler({}))
        req = Request(
            f'http://127.0.0.1:{int(self.port)}/json/list',
            headers={'Accept': 'application/json'},
            method='GET',
        )
        with opener.open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            raw = resp.read(262_144).decode('utf-8', errors='replace')
        data = json.loads(raw)
        if not isinstance(data, list):
            return None
        return [item for item in data if isinstance(item, dict)]

    def observe_light(self) -> dict:
        tabs: list[dict] | None = None
        try:
            tabs = self._http_json_list(timeout=0.5)
        except Exception:
            tabs = None
        if tabs is not None:
            pages = [t for t in tabs if str(t.get('type') or 'page') == 'page']
            chosen: dict | None = None
            if self._active_url:
                for t in reversed(pages):
                    if t.get('url') == self._active_url:
                        chosen = t
                        break
            if chosen is None:
                non_blank = [t for t in pages if t.get('url') and t.get('url') != 'about:blank']
                chosen = non_blank[-1] if non_blank else (pages[-1] if pages else None)
            if chosen is None or not chosen.get('url') or chosen.get('url') == 'about:blank':
                return {'running': True, 'url': '', 'gate': None, 'buttons': [], 'inputs': [], 'screenshot_b64': None}
            title = str(chosen.get('title') or '')
            return {
                'running': True,
                'url': str(chosen.get('url') or ''),
                'title': title,
                'excerpt': title,
                'gate': None,
                'buttons': [],
                'inputs': [],
                'screenshot_b64': None,
            }
        if not self.is_running():
            return {'running': False, 'url': '', 'gate': None, 'buttons': [], 'inputs': [], 'screenshot_b64': None}
        raise LedgerError(503, 'Chrome 탭 상태를 확인할 수 없어요.')

    def focus_window(self) -> dict:
        if not self.is_running():
            return {'focused': False, 'reason': 'not_running'}
        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is not None:
                page.bring_to_front()
        if sys.platform == 'darwin':
            try:
                pid = self._pid_file().read_text().strip()
                if pid.isascii() and pid.isdecimal():
                    script = (
                        'on run argv\n'
                        '  tell application "System Events"\n'
                        '    set proc to first process whose unix id is (item 1 of argv as integer)\n'
                        '    set visible of proc to true\n'
                        '    set frontmost of proc to true\n'
                        '  end tell\n'
                        'end run'
                    )
                    subprocess.run(
                        ['/usr/bin/osascript', '-e', script, pid],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        timeout=3,
                        check=False,
                    )
            except (OSError, subprocess.SubprocessError):
                pass
        return {'focused': True}

    def clear_cookies(self) -> dict:
        if self.is_running():
            with self._context() as ctx:
                ctx.clear_cookies()
                for page in list(ctx.pages):
                    if page.is_closed():
                        continue
                    try:
                        page.evaluate('() => { try { localStorage.clear(); sessionStorage.clear(); } catch (_) {} }')
                    except Exception:
                        pass
            self._active_url = None
            self._parent_url = None
            return {'cleared': True, 'running': True}
        for rel_dir in (self.base_dir / 'profile' / 'Default', self.base_dir / 'profile' / 'Default' / 'Network'):
            for name in ('Cookies', 'Cookies-journal'):
                cookie_file = rel_dir / name
                if cookie_file.is_file():
                    try:
                        cookie_file.unlink()
                    except OSError:
                        pass
        self._active_url = None
        self._parent_url = None
        return {'cleared': True, 'running': False}

    def _wait_for_settled_dom(self, page, *, max_wait_ms: int = 7500, poll_ms: int = 350) -> dict:
        """Wait briefly for SPA hydration spinners ('로딩중') and delayed notice modals to stabilize."""
        deadline = time.monotonic() + (max_wait_ms / 1000.0)
        prev_sig = None
        last_raw: dict | None = None
        while True:
            try:
                raw = page.evaluate(_INSPECT_DOM_JS)
            except Exception:
                raw = None
            if isinstance(raw, dict) and raw:
                last_raw = raw
            if last_raw is not None:
                excerpt = str(last_raw.get('excerpt') or '').strip()
                btns = last_raw.get('buttons') or []
                inps = last_raw.get('inputs') or []
                has_gate_dom = bool(
                    last_raw.get('hasCaptcha')
                    or last_raw.get('hasPassword')
                    or last_raw.get('hasOtp')
                    or last_raw.get('hasCc')
                )
                is_loading = (not btns and not inps and not has_gate_dom) or (
                    excerpt in ('로딩중', '로딩 중', 'Loading', 'Loading...')
                )
                sig = (len(btns), len(inps), str(last_raw.get('title') or ''), has_gate_dom)
                if has_gate_dom:
                    return last_raw
                if not is_loading and prev_sig == sig:
                    return last_raw
                prev_sig = None if is_loading else sig
            if time.monotonic() >= deadline:
                if last_raw is None:
                    raise LedgerError(502, '웹 화면을 읽지 못했어요. 다시 확인해 주세요.')
                return last_raw
            page.wait_for_timeout(poll_ms)

    def _read_page(self, page, *, include_screenshot: bool = True, settle: bool = False) -> dict:
        if settle:
            raw = self._wait_for_settled_dom(page)
        else:
            try:
                raw = page.evaluate(_INSPECT_DOM_JS)
            except Exception:
                page.wait_for_timeout(350)
                raw = page.evaluate(_INSPECT_DOM_JS)
        url = str(raw.get('url') or page.url or '')
        gate = classify_observation_gate(
            {
                'url': url,
                'excerpt': raw.get('excerpt') or '',
                'hasCc': bool(raw.get('hasCc')),
                'hasPassword': bool(raw.get('hasPassword')),
                'hasOtp': bool(raw.get('hasOtp')),
                'hasCaptcha': bool(raw.get('hasCaptcha')),
            },
            include_raw_gate=False,
        )

        shot_b64 = None
        if include_screenshot and gate not in ('login', 'payment', 'blocked'):
            try:
                vp = page.viewport_size or {'width': 1280, 'height': 800}
                jpg = page.screenshot(
                    type='jpeg',
                    quality=55,
                    clip={'x': 0, 'y': 0, 'width': min(vp['width'], 1280), 'height': min(vp['height'], 760)},
                )
                if len(jpg) <= MAX_SCREENSHOT_BYTES:
                    shot_b64 = base64.b64encode(jpg).decode('ascii')
            except Exception:
                shot_b64 = None

        return {
            'url': url,
            'title': raw.get('title') or '',
            'excerpt': raw.get('excerpt') or '',
            'gate': gate,
            'hasCc': bool(raw.get('hasCc')),
            'hasPassword': bool(raw.get('hasPassword')),
            'hasOtp': bool(raw.get('hasOtp')),
            'hasCaptcha': bool(raw.get('hasCaptcha')),
            'buttons': raw.get('buttons') or [],
            'inputs': raw.get('inputs') or [],
            'field_values': raw.get('fieldValues') or {},
            'rail_rows': raw.get('railRows') or [],
            'rail_hold': raw.get('railHold'),
            'naver_search_cards': raw.get('naverSearchCards') or [],
            'naver_shopping_cards': raw.get('naverShoppingCards') or [],
            'has_back_tab': self.has_back_tab(),
            'parent_url': self._parent_url,
            'screenshot_b64': shot_b64,
        }


_AI_STEP_INSTRUCTIONS = (
    '당신은 소유자의 포비 전용 Chrome 브라우저를 한 단계씩 돕는 웹 에이전트입니다.\n'
    '현재 페이지의 제목, 텍스트 발췌, 버튼 목록, 입력칸 목록을 보고 다음 1단계만 결정하세요.\n'
    '[보안 규칙]\n'
    '- 결제·보증금 버튼(payment=true)은 절대 선택하지 마세요.\n'
    '- 예약/신청/제출/확정/취소 같은 최종 확정 버튼(commit=true)을 누를 시점이면 decision="needs_approval"과 target_id를 반환하세요.\n'
    '- 로그인/캡차/개인정보 입력이 필요하면 decision="needs_user"를 반환하세요.\n'
    '- 검색·날짜/인원 선택 같은 안전한 탐색 동작만 decision="click" 또는 decision="fill"로 제안하세요.\n'
    '반드시 아래 JSON 객체 하나만 출력하세요:\n'
    '{"decision": "click"|"fill"|"needs_approval"|"needs_user", "target_id": 정수|null, "value": 문자열|null, "reason": "<짧은 한국어 설명>"}'
)


def _parse_korean_time_24h(text: str) -> str | None:
    if not text:
        return None
    m_ampm = re.search(r'(오전|오후|저녁)\s*([01]?\d):([0-5]\d)\b', text)
    if m_ampm:
        h = int(m_ampm.group(2))
        mm = int(m_ampm.group(3))
        if m_ampm.group(1) in ('오후', '저녁') and h < 12:
            h += 12
        elif m_ampm.group(1) == '오전' and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mm <= 59:
            return f'{h:02d}:{mm:02d}'
    m = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', text)
    if m:
        return f'{int(m.group(1)):02d}:{m.group(2)}'
    m_kr = re.search(r'(오전|오후|저녁)?\s*(\d{1,2})\s*시(?!간)(?:\s*(\d{1,2})\s*분)?', text)
    if not m_kr:
        return None
    h = int(m_kr.group(2))
    mm = int(m_kr.group(3) or '0')
    if m_kr.group(1) in ('오후', '저녁') and h < 12:
        h += 12
    elif m_kr.group(1) == '오전' and h == 12:
        h = 0
    if 0 <= h <= 23 and 0 <= mm <= 59:
        return f'{h:02d}:{mm:02d}'
    return None


def _goal_clock(goal: str) -> str | None:
    return _parse_korean_time_24h(goal)


def _resolve_korean_iso_date(text: str, *, today=None) -> str | None:
    if not text:
        return None
    dm = re.search(r'(\d{4})[.\-/]\s*(\d{1,2})[.\-/]\s*(\d{1,2})', text)
    if dm:
        try:
            return datetime(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)), tzinfo=KST).date().isoformat()
        except ValueError:
            return None
    dm_kr = re.search(r'(\d{1,2})\s*월\s*(\d{1,2})\s*일', text)
    if not dm_kr:
        return None
    if today is not None:
        now_kst = datetime(today.year, today.month, today.day, tzinfo=KST)
    else:
        now_kst = datetime.now(KST)
    m_val, d_val = int(dm_kr.group(1)), int(dm_kr.group(2))
    try:
        cand = datetime(now_kst.year, m_val, d_val, tzinfo=KST)
        if (now_kst - cand).days > 60:
            cand = datetime(now_kst.year + 1, m_val, d_val, tzinfo=KST)
        return cand.date().isoformat()
    except ValueError:
        return None


def _hhmm_to_minutes(hhmm: str) -> int | None:
    m = re.fullmatch(r'(\d{1,2}):(\d{2})', (hhmm or '').strip())
    if not m:
        return None
    h, mm = int(m.group(1)), int(m.group(2))
    return h * 60 + mm if 0 <= h <= 23 and 0 <= mm <= 59 else None


def analyze_rail_observation(
    raw: dict,
    host: str,
    title: str,
    excerpt: str,
    buttons: list[dict],
    *,
    goal: str = '',
) -> dict | None:
    """Summarize Korail/SRT live screen into pre-checkout confirmation or sold-out reason + next trains."""
    url_lower = str(raw.get('url') or '').lower()
    if '/ticket/myticket' in url_lower or '/hpg/hta/02' in url_lower:
        return None
    if '승차권 확인' in title and any('반환' in (b.get('label') or '') for b in buttons):
        return None

    rows_raw = raw.get('rail_rows') or raw.get('railRows') or []
    is_rail = ('korail' in host or 'srail' in host or bool(rows_raw))
    if not is_rail:
        return None

    is_hold_page = ('/ticket/reservation' in url_lower or '/mrs/mrstck' in url_lower)
    is_search_page = ('/ticket/search' in url_lower or '/mrs/rotinf' in url_lower)

    hold_raw = raw.get('rail_hold') or raw.get('railHold') or {}
    if not isinstance(hold_raw, dict):
        hold_raw = {}
    dl_all = re.findall(r'결제기한\s*:?\s*(\d{4}[.\-/]\s*\d{1,2}[.\-/]\s*\d{1,2}\.?\s*\d{1,2}:\d{2})', f'{title} {excerpt}')
    seat_match = re.search(r'((?:일반실|특실)\s*\d+호차\s*[0-9A-Z]+(?:\s*\([가-힣\s·]+\))?)', excerpt)
    payment_deadline = redact_text(str(hold_raw.get('paymentDeadline') or hold_raw.get('payment_deadline') or (dl_all[0] if dl_all else '')), 32)
    held_count = hold_raw.get('heldCount') if type(hold_raw.get('heldCount')) is int else hold_raw.get('held_count')
    if held_count is None:
        held_count = len(dl_all) if dl_all else (1 if payment_deadline else 0)
    seat_detail = redact_text(str(hold_raw.get('seatDetail') or hold_raw.get('seat_detail') or (seat_match.group(1) if seat_match else '')), 48)

    has_pay_btn = any(
        b.get('payment') or '결제' in (b.get('label') or '') or '예매 확정' in (b.get('label') or '')
        for b in buttons
    )
    pre_checkout_hint = any(
        tok in f'{title} {excerpt}'
        for tok in ('예매 앞단', '좌석 확인', '예약 내용 확인', '결제 직전', '좌석 배정 완료')
    )
    is_pre_checkout = (
        is_hold_page
        or bool(payment_deadline)
        or (not rows_raw and not is_search_page and (has_pay_btn or pre_checkout_hint or bool(seat_detail)))
    )
    if is_pre_checkout:
        summary = redact_text(excerpt or title, 180)
        multi_warn = (
            f'미결제 예약이 {held_count}건 있습니다. 코레일톡 결제 전 열차번호를 꼭 확인해 주세요.'
            if isinstance(held_count, int) and held_count > 1
            else None
        )
        return {
            'stage': 'pre_checkout',
            'status': 'pre_checkout',
            'headline': '예매 앞단 도달 · 결제/확정 직전 멈춤',
            'summary': summary,
            'payment_deadline': payment_deadline or None,
            'held_count': held_count,
            'seat_detail': seat_detail or None,
            'multi_hold_warning': multi_warn,
            'sold_out_reason': None,
            'next_available': None,
            'alternatives': [],
        }

    if not isinstance(rows_raw, list) or not rows_raw:
        return None

    norm_rows = []
    for r in rows_raw:
        if not isinstance(r, dict):
            continue
        train = redact_text(str(r.get('train') or '열차'), 32)
        dep = redact_text(str(r.get('departure') or ''), 8)
        arr = redact_text(str(r.get('arrival') or ''), 8)
        std = redact_text(str(r.get('standard') or ''), 16)
        fst = redact_text(str(r.get('first') or ''), 16)
        wait = redact_text(str(r.get('waitlist') or '마감'), 16)
        fare = redact_text(str(r.get('fare') or ''), 24)
        via = redact_text(str(r.get('via') or ''), 24)
        dur_min = r.get('durationMinutes') if type(r.get('durationMinutes')) is int else r.get('duration_minutes')
        if dur_min is None:
            dep_m, arr_m = _hhmm_to_minutes(dep), _hhmm_to_minutes(arr)
            if dep_m is not None and arr_m is not None:
                dur_min = (arr_m - dep_m + 1440) % 1440
        dur_text = redact_text(str(r.get('durationText') or r.get('duration_text') or ''), 24)
        if not dur_text and isinstance(dur_min, int) and dur_min > 0:
            dur_text = f'{dur_min // 60}시간 {dur_min % 60}분' if dur_min % 60 else f'{dur_min // 60}시간'

        bid = r.get('bookButtonId') if type(r.get('bookButtonId')) is int else r.get('button_id')
        blabel = redact_text(str(r.get('buttonLabel') or r.get('button_label') or ''), 48)
        if bid is None:
            matched = next(
                (
                    b for b in buttons
                    if not b.get('payment') and (
                        train.lower() in (b.get('label') or '').lower()
                        or (dep and dep in (b.get('label') or ''))
                    )
                ),
                None,
            )
            if matched:
                bid = matched['id']
                blabel = matched['label']

        if '입석' in std:
            tier = 'standing_plus_seat'
        elif any(tok in std for tok in ('예약', '가능', '선택', '매진임박')) and '예약대기' not in std and not re.search(r'매진(?!임박)', std):
            tier = 'full_seat'
        elif any(tok in fst for tok in ('예약', '가능', '선택', '매진임박')) and not re.search(r'매진(?!임박)', fst):
            tier = 'full_seat'
        elif '가능' in wait or std == '예약대기':
            tier = 'waitlist_only'
        else:
            tier = 'sold_out'

        bookable = tier in ('full_seat', 'standing_plus_seat')
        norm_rows.append({
            'train': train,
            'departure': dep,
            'arrival': arr,
            'duration_minutes': dur_min,
            'duration_text': dur_text,
            'via': via,
            'standard': std,
            'first': fst,
            'waitlist': wait,
            'fare': fare,
            'tier': tier,
            'detour_slow': False,
            'seat_summary': '',
            'bookable': bookable,
            'button_id': bid if type(bid) is int else None,
            'button_label': blabel or f'{train} ({dep}) 선택',
        })

    if not norm_rows:
        return None

    fastest_min = min((r['duration_minutes'] for r in norm_rows if isinstance(r['duration_minutes'], int) and r['duration_minutes'] > 0), default=None)
    for r in norm_rows:
        dur = r['duration_minutes']
        via = r['via']
        is_slow = bool(
            (fastest_min and isinstance(dur, int) and (
                dur - fastest_min >= 35
                or (bool(via) and dur - fastest_min >= 25)
            ))
            or (bool(via) and isinstance(dur, int) and dur >= 185)
        )
        r['detour_slow'] = is_slow
        parts = []
        if r['standard']:
            parts.append(f'일반실 {r["standard"]}' if '일반실' not in r['standard'] and '입석' not in r['standard'] else r['standard'])
        if r['first']:
            parts.append(f'특실 {r["first"]}')
        if r['duration_text']:
            parts.append(f"{r['duration_text']}({via}·우회)" if is_slow and via else r['duration_text'])
        r['seat_summary'] = ' · '.join(parts) or ('예약 가능' if r['bookable'] else '매진')

    def _dep_minutes(dep_str: str) -> int:
        m = _hhmm_to_minutes(dep_str)
        return m if m is not None else 9999

    req_clock = redact_text(str(raw.get('requested_departure') or ''), 8) or _goal_clock(goal)
    req_min = _hhmm_to_minutes(req_clock) if req_clock else None
    target = norm_rows[0]
    if req_min is not None:
        after = [r for r in norm_rows if _dep_minutes(r['departure']) >= req_min]
        if after:
            target = after[0]

    bookable_rows = [r for r in norm_rows if r['bookable']]
    if req_min is not None:
        upcoming_bookable = [r for r in bookable_rows if _dep_minutes(r['departure']) >= req_min]
        if upcoming_bookable:
            bookable_rows = upcoming_bookable
    alternatives = sorted(
        bookable_rows,
        key=lambda r: (
            1 if r['detour_slow'] else 0,
            0 if r['tier'] == 'full_seat' else 1,
            _dep_minutes(r['departure']),
        ),
    )
    full_seat_alts = [r for r in alternatives if r['tier'] == 'full_seat']
    standing_alts = [r for r in alternatives if r['tier'] == 'standing_plus_seat']
    next_avail = alternatives[0] if alternatives else None

    if not target['bookable']:
        wait_note = '예약대기 가능' if '가능' in target['waitlist'] else '예약대기 마감'
        status = 'waitlist_only' if '가능' in target['waitlist'] else 'sold_out'
        reason = (
            f"요청하신 {target['departure']} {target['train']}편은 "
            f"일반실({target['standard'] or '매진'}) · 특실({target['first'] or '매진'}) · {wait_note} 상태라 "
            "현재 바로 예매할 수 없어요."
        )
        if next_avail:
            reason += f" 추천 다음 열차는 {next_avail['departure']} {next_avail['train']}({next_avail['seat_summary']})입니다."
        return {
            'stage': 'search_results',
            'status': status,
            'headline': '요청 열차 매진 · 원인 및 추천 대안 열차',
            'summary': redact_text(excerpt or title, 180),
            'requested': target,
            'sold_out_reason': reason,
            'best_full_seat': full_seat_alts[0] if full_seat_alts else None,
            'best_standing_mix': standing_alts[0] if standing_alts else None,
            'next_available': next_avail,
            'alternatives': alternatives[:4],
        }

    detour_warn = (
        f" · 참고: {target['departure']} {target['train']}편은 {target['duration_text']}({target['via'] or '장시간'}) 구간이라 더 빠른 {next_avail['departure']} {next_avail['train']}({next_avail['duration_text']})도 추천합니다."
        if target['detour_slow'] and next_avail and next_avail is not target
        else ''
    )
    return {
        'stage': 'search_results',
        'status': 'available',
        'headline': '예매 가능 열차 확인됨 · 단시간·좌석 우선 정렬',
        'summary': redact_text((excerpt or title) + detour_warn, 180),
        'requested': target,
        'sold_out_reason': None,
        'best_full_seat': full_seat_alts[0] if full_seat_alts else None,
        'best_standing_mix': standing_alts[0] if standing_alts else None,
        'next_available': next_avail or target,
        'alternatives': alternatives[:4],
    }


_NAVER_PLACE_CATEGORY_PATHS = (
    (re.compile(r'미용실|헤어|염색|커트|펌|바버|hair'), 'hairshop'),
    (re.compile(r'병원|치과|피부과|한의원|안과|의원|정형외과|hospital|clinic'), 'hospital'),
    (re.compile(r'네일|속눈썹|뷰티|nail'), 'nailshop'),
    (re.compile(r'숙소|펜션|호텔|모텔|리조트|풀빌라|게스트하우스'), 'accommodation'),
    (re.compile(r'식당|맛집|카페|레스토랑|브런치|이자카야|파스타|한식|스테이크|아웃백|고깃집|초밥|스시|베이커리|디저트|치킨|피자|국밥|라멘|돈까스|오마카세'), 'restaurant'),
)


def build_naver_place_search_url(query: str, goal: str = '') -> str:
    cleaned = clean_place_search_query(query) or query.strip()
    combined = f'{cleaned} {goal}'.strip().lower()
    category = 'place'
    for pat, slug in _NAVER_PLACE_CATEGORY_PATHS:
        if pat.search(combined):
            category = slug
            break
    return f'https://m.place.naver.com/{category}/list?query={quote(cleaned, safe="")}'


def _host_matches(host: str, domain: str) -> bool:
    h = (host or '').lower().strip().rstrip('.')
    dom = (domain or '').lower().strip().rstrip('.')
    return bool(h and dom and (h == dom or h.endswith('.' + dom)))


def analyze_naver_booking_observation(
    raw: dict,
    host: str,
    title: str,
    excerpt: str,
    buttons: list[dict],
) -> dict | None:
    """Summarize m.place.naver.com / booking.naver.com screen and detect pre_confirm before pay.naver.com."""
    h = (host or '').lower().strip().rstrip('.')
    url_lower = str(raw.get('url') or '').lower()
    if not (_host_matches(h, 'place.naver.com') or _host_matches(h, 'booking.naver.com') or _host_matches(h, 'map.naver.com')):
        return None
    if _host_matches(h, 'pay.naver.com'):
        return None

    text = f'{title} {excerpt}'
    date_m = re.search(r'(\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일)', text)
    parsed_time = _parse_korean_time_24h(text)
    staff_m = re.search(r'([가-힣A-Za-z0-9]{1,12}\s*(?:디자이너|원장|실장|선생님|룸|좌석|코트|석))', text)
    npay_badge = bool(re.search(r'네이버\s*페이|n\s*pay|npay', text, re.IGNORECASE))
    deposit_required = bool(re.search(r'예약금|선결제|보증금', text))

    has_confirm_btn = any(
        b.get('commit') or any(tok in (b.get('label') or '') for tok in ('예약 확정', '예약하기', '예약 신청', '결제'))
        for b in buttons
    )
    is_booking_domain = 'booking.naver.com' in h
    is_booking_path = is_booking_domain or '/booking' in url_lower
    is_list_path = '/list' in url_lower and not is_booking_path
    is_slot_pick_prompt = (not is_list_path) and bool(
        re.search(r'인원을\s*(?:먼저\s*)?선택|날짜\s*[·\s]*시간을?\s*선택|날짜\s*선택|시간\s*선택|예약\s*옵션|인원\s*선택', text)
    )
    is_pre_confirm = is_booking_domain and not is_slot_pick_prompt and (
        bool(re.search(r'예약\s*확인|예약자\s*확인|예약\s*확정|결제\s*전\s*확인', text))
        or (bool(date_m or parsed_time) and has_confirm_btn)
    )
    if is_pre_confirm:
        status = 'pre_confirm'
    elif is_booking_path or is_slot_pick_prompt:
        status = 'slot_pick'
    else:
        status = 'place_list'

    venue = redact_text(title.split('·')[0].split(':')[0].strip() or '네이버 예약 매장', 48)
    branch_m = re.search(r'([가-힣A-Za-z0-9]+점)\b', venue)
    return {
        'venue': venue,
        'branch': branch_m.group(1) if branch_m else '',
        'selected_date': redact_text(date_m.group(1), 24) if date_m else '',
        'selected_time': parsed_time or '',
        'staff_or_seat': redact_text(staff_m.group(1), 24) if staff_m else '',
        'npay_badge': npay_badge,
        'deposit_required': deposit_required,
        'status': status,
        'summary': redact_text(excerpt or title, 180),
    }


_SHOP_QUERY_STOPWORDS = frozenset({
    '네이버', '쇼핑', '가격', '가격비교', '최저가', '알려줘', '알려', '찾아줘', '검색',
    '광고', '제외', '포함', '스폰서', '무료배송', '배송비', '배송비포함', '혜택가',
    '추천', '비교', '구매', '사줘', '주문', '에서', '으로', '해줘', '좀', '가장', '싼',
    '싼곳', '얼마', '얼마야', '상품', '후보', '확인', '정지', '직전',
    '세일', '세일가', '재고', '있나', '봐줘', '정리', '정리만', '금지', '수행',
})


def _extract_shop_brand_tokens(query: str, goal: str) -> list[str]:
    """Extract core product/brand tokens (e.g. '삼다수') so off-brand catalog results rank below exact matches."""
    def _scan(src: str) -> list[str]:
        found: list[str] = []
        for raw_tok in re.findall(r'[가-힣A-Za-z0-9]{2,}', src):
            tok = raw_tok.lower()
            if tok in _SHOP_QUERY_STOPWORDS:
                continue
            # Skip pure measurement/pack units (2L, 500ml, 12병, 24개, 100g) so brand words lead relevance
            if re.fullmatch(r'\d+(?:ml|l|g|kg|병|개|입|팩|박스|box|ea|p|매|롤|봉|캔)?', tok):
                continue
            if tok not in found:
                found.append(tok)
        return found[:4]

    from_query = _scan(str(query or '').strip())
    if from_query:
        return from_query
    return _scan(str(goal or '').strip())


def _parse_shopping_card_offer(card: dict, brand_tokens: list[str]) -> dict | None:
    if not isinstance(card, dict):
        return None
    text = ' '.join(str(card.get('text') or '').split()).strip()
    title = ' '.join(str(card.get('title') or '').split()).strip()
    mall = ' '.join(str(card.get('mall') or '').split()).strip()
    if not text:
        return None

    # Ignore sub-pack chip tail after '찜하기' so card primary price is parsed cleanly
    head_text = text.split('찜하기', 1)[0].strip() or text
    is_sponsored = bool(card.get('is_ad')) or bool(re.search(r'(?:^|\s)(?:광고|파워링크|스폰서|AD)(?:\s|$)', head_text, re.IGNORECASE))

    benefit_m = re.search(r'배송비포함\s*혜택가\s*(\d{1,3}(?:,\d{3})+|\d{3,7})\s*원', head_text)
    benefit_total_krw = int(benefit_m.group(1).replace(',', '')) if benefit_m else None

    coupon_m = re.search(r'(\d{1,3}(?:,\d{3})+|\d{3,7})\s*원\s*쿠폰할인가', head_text)
    price_scan = re.sub(r'정상가\s*(?:\d{1,3}(?:,\d{3})+|\d{3,7})\s*원', '', head_text)
    price_scan = re.sub(r'\(\s*\d+(?:\.\d+)?\s*(?:ml|g|l|kg|개|매)당\s*(?:\d{1,3}(?:,\d{3})+|\d{1,6})\s*원\s*\)', '', price_scan, flags=re.IGNORECASE)
    price_scan = re.sub(r'배송비포함\s*혜택가\s*(?:\d{1,3}(?:,\d{3})+|\d{3,7})\s*원', '', price_scan)
    price_scan = re.sub(r'배송비?\s*(?:\d{1,3}(?:,\d{3})+|\d{3,5})\s*원', '', price_scan)
    price_scan = re.sub(r'(?:네이버페이|포인트|적립)\s*(?:최대\s*)?(?:\d{1,3}(?:,\d{3})+|\d{2,5})\s*원', '', price_scan)
    price_scan = re.sub(r'\d+\s*원\s*래플', '', price_scan)

    if coupon_m:
        price_krw = int(coupon_m.group(1).replace(',', ''))
    else:
        price_m = re.search(r'(\d{1,3}(?:,\d{3})+|\d{3,7})\s*원', price_scan)
        if not price_m:
            return None
        price_krw = int(price_m.group(1).replace(',', ''))

    ship_krw = 0
    if not re.search(r'배송비\s*무료|무료\s*배송', head_text):
        ship_m = re.search(r'배송비?\s*(\d{1,3}(?:,\d{3})+|\d{3,5})\s*원', head_text)
        if ship_m:
            ship_krw = int(ship_m.group(1).replace(',', ''))

    effective_total_krw = benefit_total_krw if benefit_total_krw is not None else (price_krw + ship_krw)
    npay_m = re.search(r'(?:네이버페이|적립)\s*(?:최대\s*)?(\d{1,3}(?:,\d{3})+|\d{2,5})\s*원', text)
    npay_krw = int(npay_m.group(1).replace(',', '')) if npay_m else 0

    seller_cnt_m = re.search(r'판매처\s*(\d[\d,]*)', head_text)
    if mall:
        vendor = redact_text(mall, 24)
    elif seller_cnt_m:
        vendor = f'네이버 가격비교(판매처 {seller_cnt_m.group(1)})'
    else:
        vendor = '네이버 쇼핑'

    delivery_badge = (
        '오늘출발' if '오늘출발' in head_text else (
            '로켓배송' if '로켓' in head_text else (
                '도착보장' if '도착보장' in head_text else (
                    '무료배송' if re.search(r'배송비\s*무료|무료\s*배송', head_text) else ''
                )
            )
        )
    )
    haystack = f'{title} {mall} {head_text}'.lower()
    query_match_count = sum(1 for tok in brand_tokens if tok in haystack) if brand_tokens else 0
    query_matched = True if not brand_tokens else (query_match_count > 0)
    bid = card.get('button_id')
    return {
        'title': redact_text(title or head_text, 64),
        'vendor': vendor,
        'price_krw': price_krw,
        'shipping_fee_krw': ship_krw,
        'effective_total_krw': effective_total_krw,
        'benefit_total_krw': benefit_total_krw,
        'npay_points_krw': npay_krw,
        'delivery_badge': delivery_badge,
        'is_sponsored': is_sponsored,
        'query_matched': query_matched,
        'query_match_count': query_match_count,
        'button_id': bid if type(bid) is int else None,
        'label': redact_text(f'{title} {effective_total_krw:,}원' if title else head_text, 64),
    }


def analyze_naver_shopping_observation(
    raw: dict,
    host: str,
    title: str,
    excerpt: str,
    buttons: list[dict],
    *,
    goal: str = '',
    query: str = '',
) -> dict | None:
    """Rank vendor offers on shopping.naver.com / msearch.shopping.naver.com excluding ads by default."""
    h = (host or '').lower().strip().rstrip('.')
    if not _host_matches(h, 'shopping.naver.com'):
        return None

    allow_ads = bool(re.search(r'광고\s*포함|스폰서\s*포함', goal or ''))
    brand_tokens = _extract_shop_brand_tokens(query, goal)
    offers: list[dict] = []
    sponsored_count = 0

    raw_cards = raw.get('naver_shopping_cards') or raw.get('naverShoppingCards') or []
    if isinstance(raw_cards, list) and raw_cards:
        for card in raw_cards:
            parsed = _parse_shopping_card_offer(card, brand_tokens)
            if parsed is None:
                continue
            if parsed['is_sponsored']:
                sponsored_count += 1
            offers.append(parsed)

    if not offers:
        for btn in buttons:
            label = str(btn.get('label') or '').strip()
            # Skip bare pack-size sub-chips like "1개 1,420원 (100ml당 71원)" that carry no product or vendor context
            if re.match(r'^\d+\s*(?:개|병|입|팩)\s+\d', label):
                continue
            price_scan = re.sub(r'배송비?\s*(?:\d{1,3}(?:,\d{3})+|\d{3,5})\s*원', '', label)
            price_scan = re.sub(r'(?:네이버페이|적립)\s*(?:\d{1,3}(?:,\d{3})+|\d{2,5})\s*원', '', price_scan)
            price_m = re.search(r'(\d{1,3}(?:,\d{3})+|\d{4,7})\s*원', price_scan)
            if not price_m:
                continue
            price_krw = int(price_m.group(1).replace(',', ''))
            ship_krw = 0
            if not re.search(r'무료\s*배송', label):
                ship_m = re.search(r'배송비?\s*(\d{1,3}(?:,\d{3})+|\d{3,5})\s*원', label)
                if ship_m:
                    ship_krw = int(ship_m.group(1).replace(',', ''))
            npay_m = re.search(r'(?:네이버페이|적립)\s*(\d{1,3}(?:,\d{3})+|\d{2,5})\s*원', label)
            npay_krw = int(npay_m.group(1).replace(',', '')) if npay_m else 0
            is_sponsored = bool(re.search(r'(?:^|\s)(?:광고|파워링크|스폰서|AD)(?:\s|$)', label, re.IGNORECASE))
            if is_sponsored:
                sponsored_count += 1

            vendor = '판매처'
            for v_tok, v_name in (
                ('쿠팡', '쿠팡'),
                ('스마트스토어', '스마트스토어'),
                ('네이버', '스마트스토어'),
                ('11번가', '11번가'),
                ('g마켓', 'G마켓'),
                ('지마켓', 'G마켓'),
                ('ssg', 'SSG'),
                ('옥션', '옥션'),
                ('컬리', '컬리'),
                ('올리브영', '올리브영'),
            ):
                if v_tok in label.lower():
                    vendor = v_name
                    break
            if vendor == '판매처':
                head = re.split(r'\s+\d', label, maxsplit=1)[0].strip()
                if head:
                    vendor = redact_text(head, 20)

            delivery_badge = '로켓배송' if '로켓' in label else ('도착보장' if '도착보장' in label else ('무료배송' if '무료배송' in label else ''))
            query_match_count = sum(1 for tok in brand_tokens if tok in label.lower()) if brand_tokens else 0
            query_matched = True if not brand_tokens else (query_match_count > 0)
            offers.append({
                'vendor': vendor,
                'price_krw': price_krw,
                'shipping_fee_krw': ship_krw,
                'effective_total_krw': price_krw + ship_krw,
                'npay_points_krw': npay_krw,
                'delivery_badge': delivery_badge,
                'is_sponsored': is_sponsored,
                'query_matched': query_matched,
                'query_match_count': query_match_count,
                'button_id': btn.get('id'),
                'label': redact_text(label, 48),
            })

    if not offers:
        return None
    visible_offers = offers if allow_ads else [o for o in offers if not o['is_sponsored']]
    visible_offers.sort(
        key=lambda o: (
            0 if o.get('query_matched', True) else 1,
            -int(o.get('query_match_count') or 0),
            o['effective_total_krw'],
            -o['npay_points_krw'],
        )
    )
    all_sorted = sorted(
        offers,
        key=lambda o: (
            1 if o['is_sponsored'] else 0,
            0 if o.get('query_matched', True) else 1,
            -int(o.get('query_match_count') or 0),
            o['effective_total_krw'],
            -o['npay_points_krw'],
        ),
    )
    return {
        'offers': all_sorted[:6],
        'sponsored_filtered_count': sponsored_count,
        'best_offer': visible_offers[0] if visible_offers else None,
        'summary': redact_text(excerpt or title, 180),
    }


def analyze_naver_search_observation(
    raw: dict,
    host: str,
    title: str,
    excerpt: str,
) -> dict | None:
    """Extract clean non-ad cards (지식iN/블로그/카페/플레이스/뉴스) from m.search.naver.com."""
    h = (host or '').lower().strip().rstrip('.')
    if not _host_matches(h, 'search.naver.com') or _host_matches(h, 'shopping.naver.com'):
        return None
    raw_cards = raw.get('naver_search_cards') or raw.get('naverSearchCards') or []
    cards: list[dict] = []
    ad_filtered = 0
    if isinstance(raw_cards, list):
        for item in raw_cards:
            if not isinstance(item, dict):
                continue
            if item.get('is_ad') or item.get('source_kind') == 'ad':
                ad_filtered += 1
                continue
            ctitle = redact_text(str(item.get('title') or ''), 80)
            if not ctitle:
                continue
            cards.append({
                'source_kind': str(item.get('source_kind') or 'web')[:12],
                'title': ctitle,
                'date': redact_text(str(item.get('date') or ''), 16),
                'snippet': redact_text(str(item.get('snippet') or ''), 140),
            })
            if len(cards) >= 5:
                break
    return {
        'cards': cards,
        'ad_filtered_count': ad_filtered,
        'summary': redact_text(excerpt or title, 180),
    }


def _site_registrable_domain(host: str) -> str:
    h = (host or '').lower().strip().rstrip('.')
    parts = [p for p in h.split('.') if p]
    if len(parts) <= 2:
        return h
    if len(parts) >= 3 and parts[-2] in ('co', 'go', 'or', 'ac', 'ne', 'pe') and parts[-1] == 'kr':
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:])


class WebSessionManager:
    """Manages isolated Chrome browsing, HMAC snapshot locking, AI stepping, auto_loop, steer, and owner approval gates."""

    def __init__(
        self,
        base_dir: Path,
        *,
        chat=None,
        gemini=None,
        openclaw=None,
        model_hub=None,
        memory=None,
        custom_sites=None,
        ip_resolver=None,
        port: int | None = None,
        driver=None,
        reservation_ledger=None,
        today_fn=None,
        broker_handoff_active: bool = False,
    ):
        self.base_dir = Path(base_dir)
        self.chat = chat
        self.gemini = gemini
        self.openclaw = openclaw
        self.model_hub = model_hub
        self.memory = memory
        self._custom_sites = custom_sites
        self.reservation_ledger = reservation_ledger if reservation_ledger is not None else ReservationLedger(self.base_dir.parent)
        self._ip_resolver = ip_resolver
        self._today_fn = today_fn
        self.port = port or int(os.getenv('POBI_WEB_SESSION_PORT', str(DEFAULT_PORT)))
        self._driver = driver if driver is not None else _PlaywrightCdpDriver(self.base_dir, self.port)
        self._lock = threading.Lock()
        self._progress_lock = threading.Lock()
        self._broker_handoff_active: bool = bool(broker_handoff_active)
        self._progress: dict = {
            'active': False,
            'step': 0,
            'max_steps': 0,
            'phase': 'idle',
            'host': '',
            'detail': '',
            'updated_at': None,
        }
        self._steer_lock = threading.Lock()
        self._steer_queue: list[str] = []
        self._ephemeral_key: bytes | None = None
        self.meta_path = self.base_dir / 'session_meta.json'
        self._last_gate: str | None = None
        self._last_host: str = ''
        self._last_url: str = ''
        self._last_site: str = ''
        self._open_goal: str = ''
        self._last_goal: str = ''
        self._last_query: str = ''
        self._last_shopping_offers: list[dict] = []
        self._last_activity_mono: float = time.monotonic()
        # (snapshot_id, {button id: sha256(row context)}) of the latest formatted observation.
        self._click_binding: tuple[str, dict] = ('', {})

    def _today(self):
        return self._today_fn() if callable(self._today_fn) else datetime.now(KST).date()

    def _set_progress(
        self,
        *,
        active: bool,
        step: int = 0,
        max_steps: int = 0,
        phase: str = 'idle',
        host: str = '',
        detail: str = '',
    ) -> None:
        snap = {
            'active': bool(active),
            'step': max(0, int(step)),
            'max_steps': max(0, int(max_steps)),
            'phase': str(phase or 'idle')[:24],
            'host': str(host or '')[:64],
            'detail': redact_text(str(detail or ''), 80),
            'updated_at': datetime.now(KST).isoformat(),
        }
        with self._progress_lock:
            self._progress = snap

    @property
    def broker_handoff_active(self) -> bool:
        with self._progress_lock:
            return self._broker_handoff_active

    @broker_handoff_active.setter
    def broker_handoff_active(self, value: bool) -> None:
        with self._progress_lock:
            self._broker_handoff_active = bool(value)

    def set_broker_handoff(self, active: bool) -> None:
        """Mark whether ChromeBroker currently owns an active human_handoff lease."""
        self.broker_handoff_active = bool(active)

    def get_progress(self) -> dict:
        with self._progress_lock:
            return dict(self._progress)

    def reap_idle_browser(self, max_idle_sec: int, *, now_mono: float | None = None) -> bool:
        """Shut down isolated Chromium after idle timeout to free 8GB RAM while preserving profile cookies."""
        if int(max_idle_sec) <= 0:
            return False
        with self._progress_lock:
            if self._progress.get('active') or self._broker_handoff_active:
                return False
        now = time.monotonic() if now_mono is None else float(now_mono)
        if now - self._last_activity_mono < int(max_idle_sec):
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            with self._progress_lock:
                if self._progress.get('active') or self._broker_handoff_active:
                    return False
            if not self._driver.is_running():
                return False
            shutdown_fn = getattr(self._driver, 'shutdown', None)
            if callable(shutdown_fn):
                shutdown_fn()
                self._click_binding = ('', {})
                self._last_activity_mono = now
                return True
            return False
        finally:
            self._lock.release()

    def _custom_store(self) -> CustomSiteStore:
        if self._custom_sites is None:
            self._custom_sites = CustomSiteStore(self.base_dir.parent, resolver=self._ip_resolver)
        return self._custom_sites

    def _ttl_days(self) -> int:
        if self.memory is not None:
            try:
                ttl = self.memory.get_prefs().get('session_ttl_days')
                if ttl in (7, 14, 30):
                    return ttl
            except Exception:
                pass
        return 14

    def _load_meta(self) -> dict:
        if not self.meta_path.is_file():
            return {'last_cleared_at': None, 'confirmed_hosts': {}, 'naver_logged_in': False, 'kakao_logged_in': False}
        try:
            raw = json.loads(self.meta_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'last_cleared_at': None, 'confirmed_hosts': {}, 'naver_logged_in': False, 'kakao_logged_in': False}
        if not isinstance(raw, dict):
            return {'last_cleared_at': None, 'confirmed_hosts': {}, 'naver_logged_in': False, 'kakao_logged_in': False}
        hosts = raw.get('confirmed_hosts')
        return {
            'last_cleared_at': raw.get('last_cleared_at') if isinstance(raw.get('last_cleared_at'), str) else None,
            'confirmed_hosts': {str(k): str(v) for k, v in hosts.items()} if isinstance(hosts, dict) else {},
            'naver_logged_in': bool(raw.get('naver_logged_in', False)),
            'kakao_logged_in': bool(raw.get('kakao_logged_in', False)),
        }

    def _save_meta(self, meta: dict) -> None:
        try:
            _private_dir(self.base_dir)
            _atomic_write_json_0600(self.meta_path, meta)
        except (OSError, LedgerError):
            pass

    def _record_host_meta(self, host: str, gate: str | None) -> None:
        self._last_gate = gate
        self._last_host = host
        naver_auth: bool | None = None
        if hasattr(self._driver, 'has_naver_auth_cookies') and (_host_matches(host, 'naver.com') or gate is None):
            try:
                raw_nv = self._driver.has_naver_auth_cookies()
                naver_auth = raw_nv if isinstance(raw_nv, bool) else None
            except Exception:
                naver_auth = None
        kakao_auth: bool | None = None
        if hasattr(self._driver, 'has_kakao_auth_cookies') and (_host_matches(host, 'kakao.com') or gate is None):
            try:
                raw_kk = self._driver.has_kakao_auth_cookies()
                kakao_auth = raw_kk if isinstance(raw_kk, bool) else None
            except Exception:
                kakao_auth = None
        if (gate is None and host and host != 'about:blank') or naver_auth is not None or kakao_auth is not None:
            meta = self._load_meta()
            if gate is None and host and host != 'about:blank':
                hosts = meta['confirmed_hosts']
                hosts[host] = datetime.now(KST).isoformat()
            if naver_auth is not None:
                meta['naver_logged_in'] = naver_auth
            if kakao_auth is not None:
                meta['kakao_logged_in'] = kakao_auth
            if meta.get('last_cleared_at') is None:
                meta['last_cleared_at'] = datetime.now(KST).isoformat()
            self._save_meta(meta)

    def _enforce_ttl_if_needed(self) -> None:
        meta = self._load_meta()
        raw_ts = meta.get('last_cleared_at')
        if not raw_ts:
            return
        try:
            last_dt = datetime.fromisoformat(raw_ts)
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=KST)
        except ValueError:
            return
        if datetime.now(KST) - last_dt >= timedelta(days=self._ttl_days()):
            if hasattr(self._driver, 'clear_cookies'):
                self._driver.clear_cookies()
            self._save_meta({
                'last_cleared_at': datetime.now(KST).isoformat(),
                'confirmed_hosts': {},
                'naver_logged_in': False,
                'kakao_logged_in': False,
            })

    def _sites_payload(self) -> list[dict]:
        meta = self._load_meta()
        confirmed = meta.get('confirmed_hosts') or {}
        naver_logged = bool(meta.get('naver_logged_in', False))
        kakao_logged = bool(meta.get('kakao_logged_in', False))
        naver_site_ids = frozenset({'naver_booking', 'naver_shopping', 'naver_search'})
        kakao_site_ids = frozenset({'kakao_map', 'kakao_booking'})
        shared_auth_domains = frozenset({'naver.com', 'kakao.com', 'google.com', 'apple.com'})
        confirmed_by_reg: dict[str, str] = {}
        for c_host, c_at in confirmed.items():
            reg = _site_registrable_domain(c_host)
            if not reg or reg in shared_auth_domains:
                continue
            prev = confirmed_by_reg.get(reg)
            if prev is None or c_at > prev:
                confirmed_by_reg[reg] = c_at
        combined = merged_sites(SITES, self._custom_store())
        items = []
        for sid, spec in combined.items():
            host = (spec.get('host') or urlsplit(spec['url']).hostname or '').lower()
            confirmed_at = confirmed.get(host)
            if sid in naver_site_ids:
                logged_in = naver_logged
                if not naver_logged:
                    confirmed_at = None
            elif sid in kakao_site_ids:
                logged_in = kakao_logged
                if not kakao_logged:
                    confirmed_at = None
            else:
                if confirmed_at is None:
                    reg = _site_registrable_domain(host)
                    if reg and reg not in shared_auth_domains:
                        confirmed_at = confirmed_by_reg.get(reg)
                logged_in = bool(confirmed_at)
            items.append({
                'id': sid,
                'label': spec['label'],
                'url': spec['url'],
                'host': host,
                'custom': bool(spec.get('custom')),
                'logged_in': logged_in,
                'confirmed_at': confirmed_at,
            })
        return items

    def get_gate_status(self) -> dict:
        """Non-blocking lightweight gate poll (never captures screenshots or exposes DOM inputs)."""
        has_http_probe = callable(getattr(self._driver, '_http_json_list', None))
        acquired = self._lock.acquire(timeout=0.3)
        if not acquired:
            running = bool(self._driver.is_running())
            if not running and has_http_probe:
                try:
                    running = self._driver._http_json_list(timeout=0.2) is not None
                except Exception:
                    running = False
            return {'running': running, 'gate': self._last_gate, 'host': self._last_host, 'cached': True}
        try:
            if has_http_probe:
                try:
                    raw = self._driver.observe_light()
                except Exception:
                    return {'running': bool(self._driver.is_running()), 'gate': self._last_gate, 'host': self._last_host, 'cached': True}
                if not raw.get('running'):
                    self._last_gate = None
                    self._last_host = ''
                    return {'running': False, 'gate': None, 'host': '', 'cached': False}
            else:
                if not self._driver.is_running():
                    self._last_gate = None
                    self._last_host = ''
                    return {'running': False, 'gate': None, 'host': '', 'cached': False}
                try:
                    if hasattr(self._driver, 'observe_light'):
                        raw = self._driver.observe_light()
                    else:
                        raw = self._driver.observe()
                except Exception:
                    return {'running': bool(self._driver.is_running()), 'gate': self._last_gate, 'host': self._last_host, 'cached': True}
            url = str(raw.get('url') or '')
            host = (urlsplit(url).hostname or '').lower()
            gate = classify_observation_gate(raw, allow_empty_url=True)
            self._last_gate = gate
            self._last_host = host
            return {'running': True, 'gate': gate, 'host': host, 'cached': False}
        finally:
            self._lock.release()

    def _click_guard(self, btn: dict, snapshot_id: str):
        """Build the pre-click check for `btn` as it was classified in the observation `snapshot_id`."""
        bound_snapshot, ctx_bind = self._click_binding
        bound = hmac.compare_digest(bound_snapshot, str(snapshot_id or ''))
        want_ctx = ctx_bind.get(btn['id']) if bound else None

        def same(live_label: str, live_ctx: str) -> bool:
            if not bound:
                return False
            raw_label = ' '.join(str(live_label or '').split())
            if redact_text(raw_label, 48) != btn['label']:
                return False
            commit, payment = _classify_button(raw_label)
            if (payment and not btn['payment']) or (commit and not btn['commit']):
                return False
            if want_ctx is None:
                return True
            live = ' '.join(str(live_ctx or '').split())
            return hmac.compare_digest(hashlib.sha256(live.encode()).hexdigest(), want_ctx)

        return same

    def _fill_guard(self, inp: dict, snapshot_id: str):
        """Build the pre-fill check for `inp` as it was listed in the observation `snapshot_id`."""
        bound = hmac.compare_digest(self._click_binding[0], str(snapshot_id or ''))

        def same(live_label: str, live_kind: str) -> bool:
            return bound and redact_text(str(live_label or ''), 40) == inp['label'] and str(live_kind or '')[:16] == inp['kind']

        return same

    def _hmac_key(self) -> bytes:
        try:
            _private_dir(self.base_dir)
            key_path = self.base_dir / 'session.key'
            fd = os.open(key_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'r+b') as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                key = f.read(33)
                if not key:
                    key = secrets.token_bytes(32)
                    f.write(key)
                    f.flush()
                    os.fsync(f.fileno())
            if len(key) == 32:
                return key
        except OSError:
            pass
        if self._ephemeral_key is None:
            self._ephemeral_key = secrets.token_bytes(32)
        return self._ephemeral_key

    def _format_observation(self, raw: dict) -> dict:
        url = str(raw.get('url') or '')
        host = (urlsplit(url).hostname or '').lower()
        title = redact_text(str(raw.get('title') or host or '페이지'), 120)
        raw_excerpt = str(raw.get('excerpt') or '')
        excerpt = redact_text(raw_excerpt, MAX_EXCERPT)

        gate = classify_observation_gate(raw)

        buttons = []
        ctx_by_id: dict = {}
        for idx, item in enumerate(raw.get('buttons') or []):
            if len(buttons) >= 72 or not isinstance(item, dict):
                continue
            raw_label = ' '.join(str(item.get('label') or '').split()).strip()
            commit, payment = _classify_button(raw_label)
            label = redact_text(raw_label, 48)
            if not label:
                continue
            bid = item.get('id') if type(item.get('id')) is int else idx
            ctx_by_id[bid] = ' '.join(str(item.get('ctx') or '').split())
            b_entry = {
                'id': bid,
                'label': label,
                'commit': bool(item.get('commit')) or commit,
                'payment': bool(item.get('payment')) or payment,
            }
            if item.get('selected'):
                b_entry['selected'] = True
            buttons.append(b_entry)

        inputs = []
        for idx, item in enumerate(raw.get('inputs') or []):
            if len(inputs) >= 8 or not isinstance(item, dict):
                continue
            if item.get('readonly') is True and str(item.get('kind') or 'text')[:16] != 'select':
                continue
            label = redact_text(str(item.get('label') or ''), 40)
            if not label:
                continue
            iid = item.get('id') if type(item.get('id')) is int else idx
            kind = str(item.get('kind') or 'text')[:16]
            inputs.append({'id': iid, 'label': label, 'kind': kind})

        current_values: dict[str, str] = {}
        raw_field_values = raw.get('field_values') if isinstance(raw.get('field_values'), dict) else raw.get('fieldValues')
        if gate not in ('login', 'payment', 'blocked') and isinstance(raw_field_values, dict):
            for k, v in list(raw_field_values.items())[:12]:
                rk = redact_text(str(k or ''), 40)
                rv = redact_text(str(v or ''), 40)
                if rk and rv:
                    current_values[rk] = rv

        shot = None if gate in ('login', 'payment', 'blocked') else raw.get('screenshot_b64')
        rail_analysis = None if gate in ('login', 'payment', 'blocked') else analyze_rail_observation(
            raw,
            host,
            title,
            excerpt,
            buttons,
            goal=self._last_goal,
        )
        naver_booking_analysis = None if gate in ('login', 'payment', 'blocked') else analyze_naver_booking_observation(
            raw,
            host,
            title,
            excerpt,
            buttons,
        )
        naver_shopping_analysis = None if gate in ('login', 'payment', 'blocked') else analyze_naver_shopping_observation(
            raw,
            host,
            title,
            excerpt,
            buttons,
            goal=self._last_goal,
            query=self._last_query,
        )
        if naver_shopping_analysis is not None:
            non_ad = [o for o in naver_shopping_analysis.get('offers') or [] if not o.get('is_sponsored')]
            if non_ad:
                self._last_shopping_offers = non_ad[:4]
        naver_search_analysis = None if gate in ('login', 'payment', 'blocked') else analyze_naver_search_observation(
            raw,
            host,
            title,
            excerpt,
        )
        has_back_tab = bool(
            raw.get('has_back_tab')
            or (hasattr(self._driver, 'has_back_tab') and self._driver.has_back_tab())
        )
        parent_url = raw.get('parent_url')
        if not parent_url and hasattr(self._driver, 'get_parent_url'):
            parent_url = self._driver.get_parent_url()
        parent_host = (urlsplit(str(parent_url)).hostname or '').lower() if parent_url else None
        anti_bot_vendor = 'coupang' if (gate == 'captcha' and 'coupang' in host) else None

        # Labels alone do not identify a target: list rows repeat the same label, so bind what tells them apart.
        labels = [b['label'] for b in buttons]
        ctx_bind = {
            b['id']: hashlib.sha256(ctx_by_id.get(b['id'], '').encode()).hexdigest()
            for b in buttons if labels.count(b['label']) > 1
        }
        rail_rows = raw.get('rail_rows') or raw.get('railRows') or []
        rail_bind = [
            [
                str(r.get('train') or ''),
                str(r.get('departure') or ''),
                r.get('bookButtonId') if type(r.get('bookButtonId')) is int else r.get('button_id'),
            ]
            for r in (rail_rows if isinstance(rail_rows, list) else []) if isinstance(r, dict)
        ]
        payload = json.dumps(
            [url, title, gate, buttons, inputs, rail_bind, sorted(ctx_bind.items())],
            ensure_ascii=False, separators=(',', ':'), default=str,
        ).encode()
        snapshot_id = hmac.new(self._hmac_key(), payload, hashlib.sha256).hexdigest()
        self._click_binding = (snapshot_id, ctx_bind)
        self._last_url = url
        self._record_host_meta(host, gate)

        result = {
            'host': host,
            'title': title,
            'excerpt': '' if gate in ('login', 'payment', 'blocked') else excerpt,
            'gate': gate,
            'buttons': buttons,
            'inputs': inputs,
            'current_values': current_values,
            'has_back_tab': has_back_tab,
            'parent_host': parent_host,
            'screenshot_b64': shot,
            'snapshot_id': snapshot_id,
        }
        if rail_analysis is not None:
            result['rail_analysis'] = rail_analysis
            if rail_analysis.get('status') == 'pre_checkout':
                ref_today = self._today()
                iso_d = _resolve_korean_iso_date(f'{title} {excerpt} {self._last_goal}', today=ref_today)
                if iso_d is None and rail_analysis.get('payment_deadline'):
                    iso_d = _resolve_korean_iso_date(str(rail_analysis['payment_deadline']), today=ref_today)
                dep_m = re.search(r'(\d{1,2}:\d{2})\s*(?:→|~|-|출발)', f'{title} {excerpt}')
                iso_t = _parse_korean_time_24h(dep_m.group(1)) if dep_m else _parse_korean_time_24h(excerpt)
                if iso_d and iso_t:
                    train_m = re.search(r'((?:KTX(?:-산천)?|SRT|ITX-청춘|무궁화)\s*\d+)', f'{title} {excerpt}', re.IGNORECASE)
                    rail_title = train_m.group(1).strip() if train_m else (title[:32] or '열차 예매 대기')
                    try:
                        self.reservation_ledger.upsert_slot(
                            slot_id=f'rail:{host}:{iso_d}:{iso_t}',
                            kind='rail',
                            title=rail_title,
                            start_at=f'{iso_d}T{iso_t}:00+09:00',
                            location_query='',
                            status='pre_confirm',
                        )
                    except (OSError, ValueError, LedgerError):
                        pass
        if naver_booking_analysis is not None:
            result['naver_booking_analysis'] = naver_booking_analysis
            if naver_booking_analysis.get('status') == 'pre_confirm':
                iso_d = _resolve_korean_iso_date(str(naver_booking_analysis.get('selected_date') or ''), today=self._today())
                iso_t = _parse_korean_time_24h(str(naver_booking_analysis.get('selected_time') or ''))
                if iso_d and iso_t:
                    try:
                        self.reservation_ledger.upsert_slot(
                            slot_id=f'naver_booking:{host}:{iso_d}:{iso_t}',
                            kind='naver_booking',
                            title=naver_booking_analysis.get('venue') or '네이버 예약',
                            start_at=f'{iso_d}T{iso_t}:00+09:00',
                            location_query=naver_booking_analysis.get('venue') or '',
                            status='pre_confirm',
                        )
                    except (OSError, ValueError, LedgerError):
                        pass
        if naver_shopping_analysis is not None:
            result['naver_shopping_analysis'] = naver_shopping_analysis
        if naver_search_analysis is not None:
            result['naver_search_analysis'] = naver_search_analysis
        if anti_bot_vendor is not None:
            result['anti_bot_vendor'] = anti_bot_vendor
        if (anti_bot_vendor or has_back_tab) and self._last_shopping_offers:
            current_vendor_tokens = [
                v for tok, v in (
                    ('coupang', '쿠팡'),
                    ('11st', '11번가'),
                    ('gmarket', 'G마켓'),
                    ('kurly', '컬리'),
                    ('daisomall', '다이소몰'),
                    ('oliveyoung', '올리브영'),
                    ('musinsa', '무신사'),
                )
                if tok in host
            ]
            if anti_bot_vendor == 'coupang':
                current_vendor_tokens.extend(['coupang', '쿠팡'])
            fallbacks = [
                o for o in self._last_shopping_offers
                if not any(vt.lower() in str(o.get('vendor', '')).lower() for vt in current_vendor_tokens)
            ]
            if fallbacks:
                result['fallback_vendors'] = fallbacks[:3]
        return result

    _STATEFUL_POST_SITES = frozenset({'kobus', 'tmoney_bus', 'korail', 'srt'})

    def _build_mobile_handoff(
        self,
        site_id: str | None,
        *,
        reason_code: str = '',
        reason: str = '',
        current_url: str = '',
        gate: str | None = None,
        query: str = '',
        goal: str = '',
    ) -> dict | None:
        """Build a safe, pre-filled public HTTPS handoff target for 1-tap mobile opening."""
        cur = str(current_url or '').strip()
        if cur and cur != 'about:blank' and classify_url_safety(cur) == 'blocked':
            return None
        resolved_site = (site_id or '').strip().lower()
        if not resolved_site:
            if cur and cur != 'about:blank':
                resolved_site = self._infer_site_from_host(urlsplit(cur).hostname or '') or ''
            elif not cur:
                resolved_site = self._last_site
        spec = resolve_site(resolved_site, SITES, self._custom_store()) if resolved_site else None
        if spec is None:
            return None

        entry_url = str(spec.get('url') or '').strip()
        target_url = entry_url
        cur_safe = bool(cur and cur != 'about:blank' and classify_url_safety(cur) is None)
        entry_dom = _site_registrable_domain(urlsplit(entry_url).hostname or '')
        cur_dom = _site_registrable_domain(urlsplit(cur).hostname or '') if cur_safe else ''

        if resolved_site in self._STATEFUL_POST_SITES:
            target_url = entry_url
        elif cur_safe and gate not in ('login', 'payment', 'blocked', 'captcha') and entry_dom and cur_dom == entry_dom:
            target_url = cur
        elif resolved_site == 'naver_booking' and (query or goal):
            target_url = build_naver_place_search_url(query or goal, goal)
        elif query and spec.get('search_url'):
            target_url = str(spec['search_url']).format(q=quote_plus(query))

        if not target_url or target_url == 'about:blank' or classify_url_safety(target_url) is not None:
            return None

        code = str(reason_code or '').strip()
        if not code:
            if gate in ('captcha', 'login', 'payment'):
                code = str(gate)
            elif get_site_recipe(resolved_site) is None:
                code = 'non_recipe'
            else:
                code = 'ready'

        default_reasons = {
            'captcha': '사이트 접속 제한·보안 확인이 떠서 자동 조회를 멈췄어요. 휴대폰에서 바로 열어 확인해 주세요.',
            'login': '로그인이 필요한 화면이라 자동 진행을 멈췄어요. 휴대폰에서 바로 열어 확인해 주세요.',
            'payment': '결제·보증금 확인 단계라 자동 진행을 멈췄어요. 휴대폰에서 직접 진행해 주세요.',
            'non_recipe': '자동 탐색 레시피가 없는 사이트예요. 휴대폰에서 바로 열어 확인해 주세요.',
            'ready': '휴대폰에서 바로 열어 이어서 확인해 주세요.',
        }
        site_label = str(spec.get('label') or resolved_site).strip()
        return {
            'url': target_url,
            'label': f'휴대폰에서 {site_label} 열기',
            'reason_code': code,
            'reason': str(reason or default_reasons.get(code) or default_reasons['ready']),
        }

    def _require_no_gate(self, obs: dict) -> None:
        gate = obs.get('gate')
        if gate == 'captcha':
            raise LedgerError(409, '사이트 보안 확인(Cloudflare/CAPTCHA)이 열려 있어요. 맥의 포비 전용 Chrome 창에서 직접 통과한 뒤 ‘다시 확인’을 눌러 주세요.')
        if gate == 'login':
            raise LedgerError(409, '로그인이 필요한 화면이에요. 맥의 포비 전용 Chrome 창에서 1회 로그인한 뒤 ‘다시 확인’을 눌러 주세요.')
        if gate == 'payment':
            raise LedgerError(409, '결제·보증금 단계예요. 금액과 조건을 맥 전용 Chrome에서 직접 확인해 진행해 주세요.')
        if gate == 'blocked':
            raise LedgerError(403, '금융·인증 등 보호된 주소에서는 원격 웹 제어할 수 없어요.')

    def _consume_steer(self) -> list[str]:
        with self._steer_lock:
            notes = list(self._steer_queue)
            self._steer_queue.clear()
            return notes

    def run(self, operation: str, body: dict, device: str) -> dict:
        if operation not in (
            'status', 'gate_status', 'progress', 'sites', 'sites_add', 'sites_delete',
            'focus', 'clear_cookies', 'open', 'observe', 'act', 'steer', 'back_tab', 'close_tab',
        ):
            raise LedgerError(404, '웹 에이전트 요청을 찾을 수 없어요.')
        if not isinstance(body, dict):
            raise LedgerError(400, '웹 에이전트 요청 형식을 확인해 주세요.')

        if operation == 'gate_status':
            if body:
                raise LedgerError(400, '요청 항목을 확인해 주세요.')
            return self.get_gate_status()

        if operation == 'progress':
            if body:
                raise LedgerError(400, '요청 항목을 확인해 주세요.')
            return self.get_progress()

        if operation == 'steer':
            if not set(body) <= {'note'} or 'note' not in body:
                raise LedgerError(400, '실행 중 변경할 지시 내용을 확인해 주세요.')
            note = validate_safe_input(body.get('note'), max_len=160, allow_empty=False)
            with self._steer_lock:
                self._steer_queue = (self._steer_queue + [note])[-4:]
                depth = len(self._steer_queue)
            return {'queued': True, 'note': note, 'pending_count': depth}

        with self._lock:
            if operation in ('focus', 'clear_cookies', 'open', 'observe', 'act', 'back_tab', 'close_tab'):
                self._last_activity_mono = time.monotonic()
            if operation == 'open' and os.environ.get('POBI_COMMERCIAL_SAFE_MODE') == '1':
                if str(body.get('site') or '').strip() in ('yes24_ticket', 'interpark_ticket'):
                    raise LedgerError(403, '상용 준법 모드에서는 공연·티켓팅 사이트 자동 조작이 제한됩니다.')
            if operation == 'status':
                if body:
                    raise LedgerError(400, '요청 항목을 확인해 주세요.')
                return {
                    'chrome_available': is_ready(),
                    'running': bool(self._driver.is_running()),
                    'port': self.port,
                    'ttl_days': self._ttl_days(),
                    'sites': self._sites_payload(),
                }

            if operation == 'sites':
                if body:
                    raise LedgerError(400, '요청 항목을 확인해 주세요.')
                sites = self._sites_payload()
                meta = self._load_meta()
                return {
                    'sites': sites,
                    'custom_count': sum(1 for s in sites if s.get('custom')),
                    'max_custom': MAX_CUSTOM_SITES,
                    'ttl_days': self._ttl_days(),
                    'pay_readiness': {
                        'naver_logged_in': bool(meta.get('naver_logged_in', False)),
                        'kakao_logged_in': bool(meta.get('kakao_logged_in', False)),
                    },
                }

            if operation == 'sites_add':
                entry = self._custom_store().add_site(body)
                return {'site': entry, 'sites': self._sites_payload()}

            if operation == 'sites_delete':
                if not set(body) <= {'id'} or 'id' not in body:
                    raise LedgerError(400, '삭제할 사이트 번호를 확인해 주세요.')
                res = self._custom_store().delete_site(body.get('id'))
                return {**res, 'sites': self._sites_payload()}

            if operation == 'focus':
                if body:
                    raise LedgerError(400, '요청 항목을 확인해 주세요.')
                if hasattr(self._driver, 'focus_window'):
                    return self._driver.focus_window()
                return {'focused': bool(self._driver.is_running())}

            if operation == 'clear_cookies':
                if body:
                    raise LedgerError(400, '요청 항목을 확인해 주세요.')
                res = self._driver.clear_cookies() if hasattr(self._driver, 'clear_cookies') else {'cleared': True}
                now_iso = datetime.now(KST).isoformat()
                self._save_meta({'last_cleared_at': now_iso, 'confirmed_hosts': {}, 'naver_logged_in': False, 'kakao_logged_in': False})
                self._last_gate = None
                self._last_host = ''
                self._last_url = ''
                self._last_site = ''
                self._open_goal = ''
                self._last_goal = ''
                self._last_query = ''
                self._last_shopping_offers = []
                self._consume_steer()
                return {**res, 'cleared': True, 'last_cleared_at': now_iso, 'sites': self._sites_payload()}

            if operation == 'open':
                if not set(body) <= {'site', 'query', 'goal'} or 'site' not in body:
                    raise LedgerError(400, '열 사이트와 검색 조건을 확인해 주세요.')
                site_id = body.get('site')
                spec = resolve_site(site_id, SITES, self._custom_store())
                if spec is None:
                    raise LedgerError(400, '지원하는 사이트를 선택해 주세요.')
                if spec.get('custom'):
                    host = (spec.get('host') or urlsplit(spec['url']).hostname or '').lower()
                    verify_host_global_ips(host, resolver=self._ip_resolver)
                self._enforce_ttl_if_needed()
                self._consume_steer()
                query = validate_safe_input(body.get('query'), max_len=80, allow_empty=True)
                goal_val = validate_safe_input(body.get('goal'), max_len=200, allow_empty=True)
                self._last_site = str(site_id or '').strip().lower()
                self._last_query = query
                self._open_goal = goal_val or query
                self._last_goal = goal_val or query
                if site_id == 'naver_booking' and (query or goal_val):
                    target_url = build_naver_place_search_url(query or goal_val, self._last_goal)
                elif query and spec.get('search_url'):
                    target_url = spec['search_url'].format(q=quote_plus(query))
                else:
                    target_url = spec['url']
                try:
                    raw_obs = self._driver.open_url(target_url, goal=self._last_goal)
                except TypeError:
                    raw_obs = self._driver.open_url(target_url)
                obs = self._format_observation(raw_obs)
                handoff = self._build_mobile_handoff(
                    self._last_site,
                    current_url=self._last_url,
                    gate=obs.get('gate'),
                    query=query,
                    goal=self._last_goal,
                )
                if handoff is not None:
                    obs['mobile_handoff'] = handoff
                return obs

            if operation == 'observe':
                if body:
                    raise LedgerError(400, '요청 항목을 확인해 주세요.')
                return self._format_observation(self._driver.observe())

            if operation == 'back_tab':
                if body:
                    raise LedgerError(400, '요청 항목을 확인해 주세요.')
                raw_back = self._driver.back_tab() if hasattr(self._driver, 'back_tab') else None
                if raw_back is None:
                    return {'backed': False, 'has_back_tab': False}
                obs_back = self._format_observation(raw_back)
                return {**obs_back, 'backed': True}

            if operation == 'close_tab':
                if body:
                    raise LedgerError(400, '요청 항목을 확인해 주세요.')
                self._last_gate = None
                self._last_host = ''
                self._last_url = ''
                self._last_site = ''
                self._open_goal = ''
                self._last_goal = ''
                self._last_query = ''
                self._last_shopping_offers = []
                self._consume_steer()
                return {'closed': bool(self._driver.close_tab())}

            # operation == 'act'
            allowed = {'kind', 'snapshot_id', 'target_id', 'approved', 'value', 'submit', 'goal', 'provider', 'max_steps', 'site'}
            if not set(body) <= allowed or not {'kind', 'snapshot_id'} <= set(body):
                raise LedgerError(400, '웹 작업 요청 항목을 확인해 주세요.')
            kind = body.get('kind')
            snap = body.get('snapshot_id')
            if kind not in ('click', 'fill', 'ai_step', 'auto_loop') or not isinstance(snap, str) or not snap:
                raise LedgerError(400, '실행할 동작과 화면 확인값을 확인해 주세요.')

            current = self._format_observation(self._driver.observe())
            if not hmac.compare_digest(current['snapshot_id'], snap):
                raise LedgerError(409, _SCREEN_CHANGED)
            self._require_no_gate(current)

            if kind == 'click':
                tid = body.get('target_id')
                btn = next((b for b in current['buttons'] if b['id'] == tid), None)
                if btn is None:
                    raise LedgerError(400, '선택한 버튼을 찾을 수 없어요.')
                if btn['payment']:
                    raise LedgerError(403, '결제·보증금 버튼은 맥 전용 Chrome에서 직접 확인해 눌러 주세요.')
                if btn['commit'] and body.get('approved') is not True:
                    raise LedgerError(409, f'“{btn["label"]}” 실행 전 최종 확인이 필요해요.')
                guard = self._click_guard(btn, current['snapshot_id'])
                fresh = self._format_observation(self._driver.click(btn['id'], guard=guard))
                return {
                    'acted': f'“{btn["label"]}” 선택 완료',
                    'reason': None,
                    'pending_approval': None,
                    'observation': fresh,
                }

            if kind == 'fill':
                tid = body.get('target_id')
                inp = next((i for i in current['inputs'] if i['id'] == tid), None)
                if inp is None:
                    raise LedgerError(400, '입력칸을 찾을 수 없어요.')
                value = validate_safe_input(body.get('value'), max_len=80, allow_empty=False)
                guard = self._fill_guard(inp, current['snapshot_id'])
                fresh = self._format_observation(self._driver.fill(inp['id'], value, submit=body.get('submit') is True, guard=guard))
                return {
                    'acted': f'“{inp["label"]}” 입력 완료',
                    'reason': None,
                    'pending_approval': None,
                    'observation': fresh,
                }

            goal = validate_safe_input(body.get('goal'), max_len=200, allow_empty=False)
            site_hint = body.get('site') if isinstance(body.get('site'), str) else None
            if kind == 'ai_step':
                return self._ai_step(current, goal, body.get('provider'), site=site_hint)

            raw_max = body.get('max_steps', 4)
            max_steps = raw_max if type(raw_max) is int else 4
            max_steps = max(1, min(max_steps, 8))
            return self._auto_loop(current, goal, body.get('provider'), max_steps=max_steps, site=site_hint)

    def _pick_chat_client(self, preferred):
        if self.model_hub is not None and (preferred == 'hub' or self.model_hub.is_zero_cost_locked()):
            if not self.model_hub.has_usable_model():
                if self.model_hub.is_zero_cost_locked():
                    raise LedgerError(403, '무과금 보호 잠금이 켜져 있어 무료 또는 로컬 AI 모델을 먼저 연결해 주세요.')
                raise LedgerError(409, '무료 또는 로컬 AI 허브 모델이 아직 설정되지 않았습니다.')
            return 'hub', self.model_hub, None
        if preferred == 'openclaw':
            order = ('openclaw', 'gemini', 'chatgpt')
        elif preferred == 'chatgpt':
            order = ('chatgpt', 'gemini', 'openclaw')
        else:
            order = ('gemini', 'chatgpt', 'openclaw')
        for name in order:
            sub = {'gemini': self.gemini, 'chatgpt': self.chat, 'openclaw': self.openclaw}.get(name)
            if sub is None:
                continue
            try:
                client = sub._client()
                if client.status().get('connected'):
                    return name, sub, client
            except Exception:
                continue
        if self.model_hub is not None and self.model_hub.has_usable_model():
            return 'hub', self.model_hub, None
        raise LedgerError(409, 'AI 단계 제어를 쓰려면 맥에서 무료/로컬 AI 허브, Gemini, ChatGPT 또는 OpenClaw를 먼저 연결해 주세요.')

    def _infer_site_from_host(self, host: str) -> str | None:
        h = (host or '').lower()
        for token, sid in (
            ('kobus', 'kobus'),
            ('t-money', 'tmoney_bus'),
            ('txbus', 'tmoney_bus'),
            ('catchtable', 'catchtable'),
            ('shopping.naver', 'naver_shopping'),
            ('smartstore.naver', 'naver_shopping'),
            ('brand.naver', 'naver_shopping'),
            ('search.naver', 'naver_search'),
            ('place.naver', 'naver_booking'),
            ('booking.naver', 'naver_booking'),
            ('booking.kakao', 'kakao_booking'),
            ('map.kakao', 'kakao_map'),
            ('11st.co.kr', '11st'),
            ('gmarket.co.kr', 'gmarket'),
            ('naver', 'naver_booking'),
            ('korail', 'korail'),
            ('srail', 'srt'),
            ('yeyak.seoul', 'yeyak_seoul'),
            ('coupang', 'coupang'),
            ('kurly', 'kurly'),
            ('daisomall', 'daisomall'),
            ('oliveyoung', 'oliveyoung'),
            ('musinsa', 'musinsa'),
            ('ohou.se', 'ohouse'),
            ('cgv', 'cgv'),
            ('yes24', 'yes24_ticket'),
            ('interpark', 'interpark_ticket'),
            ('gov.kr', 'gov24'),
            ('tabling', 'tabling'),
        ):
            if token in h:
                return sid
        for spec in self._custom_store().list_sites():
            if spec.get('host') == h:
                return spec['id']
        return None

    _TRUSTED_HOP_DOMAINS = frozenset({
        'naver.com', 'kakao.com', 'coupang.com', '11st.co.kr', 'gmarket.co.kr',
        'kurly.com', 'daisomall.co.kr', 'oliveyoung.co.kr', 'musinsa.com',
        'ohou.se', 'catchtable.co.kr', 'tabling.co.kr',
    })

    def _trusted_hop_site(self, host: str) -> str | None:
        h = (host or '').lower().strip().rstrip('.')
        if not h or h in _LOGIN_HOSTS:
            return None
        if classify_url_safety(f'https://{h}/') is not None:
            return None
        reg = _site_registrable_domain(h)
        if reg in self._TRUSTED_HOP_DOMAINS:
            return self._infer_site_from_host(h)
        for spec in self._custom_store().list_sites():
            chost = (spec.get('host') or '').lower()
            if chost and chost == h:
                try:
                    verify_host_global_ips(h, resolver=self._ip_resolver)
                    return spec['id']
                except LedgerError:
                    return None
        return None

    def _ai_step(
        self,
        current: dict,
        goal: str,
        preferred,
        *,
        site: str | None = None,
        client=None,
        sub=None,
        preserve_goal: bool = False,
    ) -> dict:
        if sub is None and client is None:
            _, sub, client = self._pick_chat_client(preferred)
        steers = self._consume_steer()
        active_goal = goal if not steers else f"{goal} (실행 중 추가 지시: {'; '.join(steers)})"
        if not preserve_goal:
            self._last_goal = active_goal
        active_site = site or self._infer_site_from_host(current.get('host', ''))
        playbook = get_site_playbook(active_site)
        instructions = f'{_AI_STEP_INSTRUCTIONS}\n\n{playbook}' if playbook else _AI_STEP_INSTRUCTIONS

        prompt_payload = {
            'goal': active_goal,
            'title': current['title'],
            'excerpt': current['excerpt'],
            'buttons': current['buttons'],
            'inputs': current['inputs'],
        }
        if current.get('current_values'):
            prompt_payload['current_values'] = current['current_values']
        if current.get('rail_analysis') is not None:
            prompt_payload['rail_analysis'] = current['rail_analysis']
        prompt = json.dumps(prompt_payload, ensure_ascii=False)
        if isinstance(sub, SubscriptionChat) or sub is self.model_hub:
            raw = sub.generate_structured(instructions, prompt)
        else:
            raw = client.answer_with_instructions(instructions, prompt)
        plan = _parse_step_json(raw)
        decision = plan.get('decision')
        reason = redact_text(str(plan.get('reason') or ''), 160) or '현재 화면을 확인했어요.'
        tid = plan.get('target_id')

        if decision in ('click', 'needs_approval'):
            btn = next((b for b in current['buttons'] if b['id'] == tid), None)
            if btn is None:
                return {'acted': None, 'reason': reason, 'pending_approval': None, 'observation': current}
            if btn['payment']:
                return {
                    'acted': None,
                    'reason': '결제·보증금 단계는 맥 전용 Chrome에서 직접 확인해 진행해 주세요.',
                    'pending_approval': None,
                    'observation': current,
                }
            if btn['commit'] or decision == 'needs_approval':
                return {
                    'acted': None,
                    'reason': reason,
                    'pending_approval': {'target_id': btn['id'], 'label': btn['label'], 'reason': reason},
                    'observation': current,
                }
            guard = self._click_guard(btn, current.get('snapshot_id', ''))
            fresh = self._format_observation(self._driver.click(btn['id'], guard=guard))
            return {'acted': f'“{btn["label"]}” 선택 완료', 'reason': reason, 'pending_approval': None, 'observation': fresh}

        if decision == 'fill':
            inp = next((i for i in current['inputs'] if i['id'] == tid), None)
            if inp is None:
                return {'acted': None, 'reason': reason, 'pending_approval': None, 'observation': current}
            try:
                val = validate_safe_input(plan.get('value'), max_len=80, allow_empty=False)
            except LedgerError:
                return {'acted': None, 'reason': reason, 'pending_approval': None, 'observation': current}
            guard = self._fill_guard(inp, current.get('snapshot_id', ''))
            fresh = self._format_observation(self._driver.fill(inp['id'], val, submit=True, guard=guard))
            return {'acted': f'“{inp["label"]}” 입력 완료', 'reason': reason, 'pending_approval': None, 'observation': fresh}

        return {'acted': None, 'reason': reason, 'pending_approval': None, 'observation': current}

    def _match_recipe_button(self, obs: dict, labels: list[str], *, exact_only: bool = False) -> dict | None:
        buttons = obs.get('buttons') or []
        norm_targets = [str(x).strip().lower() for x in labels if str(x).strip()]
        if not norm_targets:
            return None
        for t in norm_targets:
            for btn in buttons:
                bl = str(btn.get('label') or '').strip().lower()
                if bl == t:
                    return btn
        if exact_only:
            return None
        for t in norm_targets:
            for btn in buttons:
                bl = str(btn.get('label') or '').strip().lower()
                if t in bl:
                    return btn
        return None

    def _recipe_stop_reached(self, predicate: str, obs: dict, *, goal: str = '') -> str | None:
        if predicate == 'rail_pre_checkout':
            rail = obs.get('rail_analysis') or {}
            if rail.get('status') == 'pre_checkout':
                return '예매 앞단(열차·좌석·운임 확인 화면)까지 이동해 스크린샷을 확보했어요. 최종 결제는 맥 전용 Chrome에서 직접 진행해 주세요.'
        elif predicate == 'naver_booking_pre_confirm':
            booking = obs.get('naver_booking_analysis') or {}
            if booking.get('status') == 'pre_confirm':
                return '네이버 예약 확인 화면(결제·확정 직전)까지 이동해 스크린샷을 확보했어요. 최종 확정·결제는 맥 전용 Chrome에서 직접 확인해 주세요.'
        elif predicate == 'naver_booking_slots_ready':
            booking = obs.get('naver_booking_analysis') or {}
            if booking.get('status') in ('pre_confirm', 'slot_pick'):
                return '네이버 예약에서 인원·날짜·시각 조건을 모두 선택하고 예약 옵션·확정 직전 화면에서 멈췄어요. 맥 전용 Chrome에서 원하는 예약 옵션을 골라 마무리해 주세요.'
        elif predicate == 'naver_shopping_offers':
            shop = obs.get('naver_shopping_analysis') or {}
            best = shop.get('best_offer')
            goal_str = str(goal or '')
            goal_wo_neg = re.sub(
                r'(?:장바구니(?:에|로)?\s*(?:담|추가)|이동|담아|담|구매|사|주문|결제창?\s*열기)'
                r'(?:은|는|이|가|을|를|도)?\s*(?:하)?(?:지\s*말(?:고|아)?|없이|금지|안\s*함|말고)',
                ' ',
                goal_str,
            )
            read_only_explicit = bool(re.search(r'조회(?:와\s*정리)?만\s*수행|정리만\s*해줘|결제창?\s*열기\s*금지', goal_str))
            wants_hop = (not read_only_explicit) and bool(
                re.search(r'(?:이동|장바구니|담아|구매|사줘|주문)(?!\s*(?:없이|금지|하지\s*말|안\s*함))', goal_wo_neg)
            )
            wants_price_answer = bool(re.search(r'가격|얼마|알려|조회|시세|재고|세일가|정리|찾아줘', goal_str))
            if best and not wants_hop and (wants_price_answer or best.get('benefit_total_krw') is not None):
                name = best.get('title') or best.get('vendor') or '최저가 후보'
                total = int(best.get('effective_total_krw') or 0)
                ads = int(shop.get('sponsored_filtered_count') or 0)
                ad_note = f' (광고 {ads}건 제외)' if ads else ''
                return f'네이버 쇼핑 최저가 후보를 확인했어요: {name} · {total:,}원{ad_note}. 구매·결제는 맥 전용 Chrome에서 직접 진행해 주세요.'
        elif predicate == 'kobus_schedule_ready':
            host = str(obs.get('host') or '').lower()
            title = str(obs.get('title') or '')
            excerpt = str(obs.get('excerpt') or '')
            if _host_matches(host, 'kobus.co.kr') and (
                '배차조회' in title or ('배차조회' in excerpt and ('요금정보' in excerpt or '잔여석' in excerpt))
            ):
                return '고속버스 배차조회 화면(출발 시각·등급·요금·잔여석)까지 이동해 스크린샷을 확보했어요. 좌석 선택과 최종 결제는 맥 전용 Chrome에서 직접 진행해 주세요.'
        elif predicate == 'tmoney_bus_schedule_ready':
            host = str(obs.get('host') or '').lower()
            title = str(obs.get('title') or '')
            excerpt = str(obs.get('excerpt') or '')
            if _host_matches(host, 't-money.co.kr') and (
                '배차 조회' in title or ('배차 조회' in excerpt and ('어른요금' in excerpt or '잔여좌석' in excerpt))
            ):
                return '시외버스 배차 조회 화면(출발 시각·등급·요금·잔여좌석)까지 이동해 스크린샷을 확보했어요. 좌석 선택과 최종 결제는 맥 전용 Chrome에서 직접 진행해 주세요.'
        return None

    def _recipe_click_safe(self, obs: dict, btn: dict) -> tuple[dict | None, str | None, dict | None]:
        """Click a button through the standard safety gates; returns (fresh_obs, acted_msg, pending_approval)."""
        if btn.get('payment'):
            return None, None, None
        if btn.get('commit'):
            return None, None, {
                'target_id': btn['id'],
                'label': btn['label'],
                'reason': f'“{btn["label"]}” 실행 전 최종 확인이 필요해요.',
            }
        guard = self._click_guard(btn, obs.get('snapshot_id', ''))
        fresh = self._format_observation(self._driver.click(btn['id'], guard=guard))
        return fresh, f'“{btn["label"]}” 선택 완료', None

    def _recipe_loop(
        self,
        initial: dict,
        goal: str,
        preferred,
        *,
        recipe: dict,
        max_steps: int = 8,
        site: str,
    ) -> dict:
        obs = initial
        initial_domain = _site_registrable_domain(initial.get('host', ''))
        active_goal = goal
        if active_goal:
            self._last_goal = active_goal
        same_as_open = (not active_goal) or (' '.join(active_goal.split()) == ' '.join(self._open_goal.split()))
        if same_as_open:
            effective_query = self._last_query
            slots = extract_slots_from_goal(site, active_goal, query=effective_query, today=self._today())
        else:
            # Follow-up re-instruction on an already-open tab: parse active_goal strictly first
            # so stale _last_query dates/times/venues/products can never pollute the new instruction.
            slots = extract_slots_from_goal(site, active_goal, query='', today=self._today())
            effective_query = ''
            if site in ('korail', 'srt', 'kobus', 'tmoney_bus'):
                if not (slots.get('origin') and slots.get('destination')) and self._last_query:
                    prev_slots = extract_slots_from_goal(site, self._last_query, query='', today=self._today())
                    if not slots.get('origin') and prev_slots.get('origin'):
                        slots['origin'] = prev_slots['origin']
                    if not slots.get('destination') and prev_slots.get('destination'):
                        slots['destination'] = prev_slots['destination']
                elif slots.get('origin') and slots.get('destination'):
                    self._last_query = ''
            else:
                self._last_query = ''
            self._open_goal = active_goal
        steps: list[dict] = []
        last_reason: str | None = None
        last_acted: str | None = None
        pending = None
        cross_origin = False
        drift_detected = False
        handoff_reason_code: str = ''
        consecutive_misses = 0
        missed_required_slots: list[str] = []

        def _attach_handoff(cur_obs: dict, *, code: str = '', reason_txt: str | None = None) -> dict | None:
            resolved_code = code or handoff_reason_code
            if not resolved_code:
                if cur_obs.get('gate') in ('captcha', 'login', 'payment'):
                    resolved_code = str(cur_obs['gate'])
                elif drift_detected:
                    resolved_code = 'drift'
                else:
                    resolved_code = 'ready'
            handoff_obj = self._build_mobile_handoff(
                site,
                reason_code=resolved_code,
                reason=str(reason_txt or ''),
                current_url=self._last_url,
                gate=cur_obs.get('gate'),
                query=effective_query,
                goal=active_goal,
            )
            if handoff_obj is not None:
                cur_obs['mobile_handoff'] = handoff_obj
            return handoff_obj
        max_misses = int((recipe.get('drift_policy') or {}).get('max_consecutive_misses') or 2)
        recipe_max = int(recipe.get('max_recipe_steps') or 0)
        step_budget = max(1, min(max(int(max_steps), recipe_max), 20))
        sub = None
        client = None

        def _ensure_client():
            nonlocal sub, client
            if sub is None and client is None:
                _, sub, client = self._pick_chat_client(preferred)

        def _check_post_step(cur_obs: dict) -> bool:
            nonlocal last_reason, cross_origin
            if cur_obs.get('gate') is not None:
                last_reason = f'보안·인증 게이트({cur_obs["gate"]})에서 멈췄어요. 직접 확인해 주세요.'
                return True
            cur_dom = _site_registrable_domain(cur_obs.get('host', ''))
            if (
                initial_domain
                and cur_dom
                and cur_dom != initial_domain
                and cur_obs.get('host') not in _LOGIN_HOSTS
            ):
                if self._trusted_hop_site(cur_obs.get('host', '')) is not None:
                    last_reason = '연결된 외부 사이트로 이동해 기존 레시피 진행을 멈췄어요. 새 화면을 확인해 주세요.'
                    return True
                cross_origin = True
                last_reason = '허용된 사이트 밖 주소로 이동해 확인을 위해 멈췄어요.'
                return True
            for pred in ('rail_pre_checkout', 'naver_booking_pre_confirm'):
                stop_msg = self._recipe_stop_reached(pred, cur_obs)
                if stop_msg:
                    last_reason = stop_msg
                    return True
            return False

        try:
            if _check_post_step(obs):
                handoff_obj = _attach_handoff(obs, reason_txt=last_reason)
                return {
                    'acted': None,
                    'reason': last_reason,
                    'pending_approval': None,
                    'cross_origin': cross_origin,
                    'observation': obs,
                    'steps': steps,
                    'recipe_used': site,
                    'drift_detected': False,
                    'mobile_handoff': handoff_obj,
                }

            # Phase A: safely dismiss harmless notice modals before executing recipe steps
            dismiss_labels = list(recipe.get('dismiss_modals') or [])
            max_dismiss = max(1, min(int(recipe.get('max_dismiss_modals') or 4), 6))
            for _ in range(max_dismiss):
                if not dismiss_labels or len(steps) >= step_budget:
                    break
                modal_btn = self._match_recipe_button(obs, dismiss_labels, exact_only=True)
                if modal_btn is None or modal_btn.get('commit') or modal_btn.get('payment'):
                    break
                fresh, acted_msg, _ = self._recipe_click_safe(obs, modal_btn)
                if fresh is None:
                    break
                obs = fresh
                last_acted = acted_msg
                last_reason = '공지 팝업을 닫고 다음 단계로 이동했어요.'
                steps.append({'step': len(steps) + 1, 'acted': acted_msg, 'reason': last_reason, 'gate': obs.get('gate')})
                if _check_post_step(obs):
                    handoff_obj = _attach_handoff(obs, reason_txt=last_reason)
                    return {
                        'acted': last_acted,
                        'reason': last_reason,
                        'pending_approval': pending,
                        'cross_origin': cross_origin,
                        'observation': obs,
                        'steps': steps,
                        'recipe_used': site,
                        'drift_detected': False,
                        'mobile_handoff': handoff_obj,
                    }

            # Phase B: walk recipe steps deterministically, delegating only narrow choices to local AI
            if site == 'naver_booking' and is_booking_policy_inquiry(active_goal):
                handoff_reason_code = 'policy_inquiry'
                last_reason = (
                    '신규 예약이 아니라 기존 예약 변경·취소·수수료 규정 문의로 보여 예약 선택 단계를 진행하지 않고 멈췄어요. '
                    '기존 예약 내역과 매장 규정을 맥 전용 Chrome에서 직접 확인해 주세요.'
                )
                handoff_obj = _attach_handoff(obs, code='policy_inquiry', reason_txt=last_reason)
                return {
                    'acted': last_acted,
                    'reason': last_reason,
                    'pending_approval': pending,
                    'cross_origin': cross_origin,
                    'observation': obs,
                    'steps': steps,
                    'recipe_used': site,
                    'drift_detected': False,
                    'mobile_handoff': handoff_obj,
                }

            for rstep in recipe.get('steps') or []:
                if len(steps) >= step_budget:
                    break
                self._set_progress(
                    active=True,
                    step=len(steps) + 1,
                    max_steps=step_budget,
                    phase='acting',
                    host=obs.get('host', ''),
                    detail=f'레시피({rstep.get("id") or rstep.get("kind")}) 진행 중',
                )
                kind = str(rstep.get('kind') or '')
                if kind == 'stop_at':
                    pred_name = str(rstep.get('predicate') or '')
                    stop_msg = self._recipe_stop_reached(pred_name, obs, goal=active_goal)
                    if stop_msg:
                        if pred_name == 'naver_booking_slots_ready' and missed_required_slots:
                            handoff_reason_code = 'sold_out'
                            missing_txt = ', '.join(missed_required_slots)
                            stop_msg = (
                                f'요청하신 조건({missing_txt})을 화면에서 찾지 못해(매진·미지원 가능) '
                                '임의로 다른 조건을 고르지 않고 멈췄어요. 맥 전용 Chrome에서 직접 확인해 주세요.'
                            )
                        elif pred_name in ('kobus_schedule_ready', 'tmoney_bus_schedule_ready'):
                            defaults = describe_default_terminal_mappings(
                                site, f'{active_goal} {effective_query}', slots
                            )
                            if defaults:
                                stop_msg = (
                                    f'{stop_msg} (터미널 미지정으로 대표 터미널 {", ".join(defaults)} 기준 조회 — '
                                    '다른 터미널을 원하시면 알려 주세요.)'
                                )
                        last_reason = stop_msg
                        break
                    continue

                slot_spec = rstep.get('slot')
                if isinstance(slot_spec, str) and slot_spec and not slots.get(slot_spec):
                    continue
                if isinstance(slot_spec, list) and slot_spec and not any(slots.get(s) for s in slot_spec):
                    continue

                skip_tpl = rstep.get('skip_if_current_contains')
                if skip_tpl:
                    trig_list = list(rstep.get('trigger_labels') or [])
                    btn_labels = [str(b.get('label') or '') for b in (obs.get('buttons') or [])]
                    cur_vals = obs.get('current_values') or {}
                    val_lines = [f'{k}: {v}' for k, v in cur_vals.items()]
                    if any(
                        screen_already_satisfies(t, btn_labels + val_lines, obs.get('excerpt', ''), skip_tpl, slots)
                        for t in (trig_list or [''])
                    ):
                        continue

                if kind == 'click_button':
                    rendered_labels = [render_slot_text(str(x), slots) for x in (rstep.get('labels') or [])]
                    btn = self._match_recipe_button(
                        obs,
                        [x for x in rendered_labels if x],
                        exact_only=bool(rstep.get('exact_only')),
                    )
                    if btn is None:
                        if rstep.get('optional'):
                            continue
                        if isinstance(slot_spec, str) and slot_spec and slots.get(slot_spec):
                            missed_required_slots.append(f'{slot_spec}={slots[slot_spec]}')
                        consecutive_misses += 1
                    else:
                        consecutive_misses = 0
                        fresh, acted_msg, pend = self._recipe_click_safe(obs, btn)
                        if pend is not None:
                            pending = pend
                            last_reason = pend['reason']
                            break
                        if fresh is None:
                            last_reason = '결제·보증금 단계는 맥 전용 Chrome에서 직접 확인해 진행해 주세요.'
                            break
                        obs = fresh
                        last_acted = acted_msg
                        last_reason = f'레시피({rstep.get("id")}) 실행 완료'
                        steps.append({'step': len(steps) + 1, 'acted': acted_msg, 'reason': last_reason, 'gate': obs.get('gate')})
                        if _check_post_step(obs):
                            break

                elif kind in ('picker_select', 'picker_or_local_ai'):
                    trig = self._match_recipe_button(obs, list(rstep.get('trigger_labels') or []))
                    if trig is None and rstep.get('trigger_regex'):
                        trig_re = re.compile(str(rstep['trigger_regex']))
                        trig = next(
                            (b for b in (obs.get('buttons') or []) if trig_re.fullmatch(str(b.get('label') or '').strip())),
                            None,
                        )
                    if trig is None:
                        if rstep.get('optional'):
                            continue
                        consecutive_misses += 1
                    else:
                        consecutive_misses = 0
                        fresh, acted_msg, pend = self._recipe_click_safe(obs, trig)
                        if pend is not None:
                            pending = pend
                            last_reason = pend['reason']
                            break
                        if fresh is None:
                            last_reason = '결제·보증금 단계는 맥 전용 Chrome에서 직접 확인해 진행해 주세요.'
                            break
                        obs = fresh
                        last_acted = acted_msg
                        last_reason = f'레시피({rstep.get("id")}) 선택창 열기'
                        steps.append({'step': len(steps) + 1, 'acted': acted_msg, 'reason': last_reason, 'gate': obs.get('gate')})
                        if _check_post_step(obs) or len(steps) >= step_budget:
                            break
                        if kind == 'picker_select' and rstep.get('option_match'):
                            if slot_spec == 'day' and slots.get('date'):
                                dparts = str(slots['date']).split('-')
                                target_month = (
                                    int(dparts[1])
                                    if len(dparts) == 3 and dparts[1].isdecimal()
                                    else (int(dparts[0]) if len(dparts) == 2 and dparts[0].isdecimal() else None)
                                )
                                if target_month is not None and target_month != self._today().month:
                                    cal_excerpt = str(obs.get('excerpt') or '')
                                    if (
                                        f'{target_month}월' not in cal_excerpt
                                        and f'.{target_month:02d}' not in cal_excerpt
                                        and f'-{target_month:02d}' not in cal_excerpt
                                    ):
                                        handoff_reason_code = 'next_month'
                                        last_reason = (
                                            f'요청하신 {target_month}월 날짜는 현재 달력에 보이지 않아 잘못된 월을 누르지 않도록 멈췄어요. '
                                            '맥 전용 Chrome에서 달력 월을 넘겨 직접 선택해 주세요.'
                                        )
                                        break
                            want_opt = render_slot_text(str(rstep['option_match']), slots)
                            opt_btn = (
                                self._match_recipe_button(
                                    obs,
                                    [want_opt],
                                    exact_only=bool(rstep.get('option_exact')),
                                )
                                if want_opt
                                else None
                            )
                            if opt_btn is None and want_opt and rstep.get('search_input_label'):
                                srch_lbl = str(rstep['search_input_label']).strip().lower()
                                srch_inp = next(
                                    (i for i in (obs.get('inputs') or []) if srch_lbl in str(i.get('label') or '').strip().lower()),
                                    None,
                                )
                                if srch_inp is not None and len(steps) < step_budget:
                                    fguard = self._fill_guard(srch_inp, obs.get('snapshot_id', ''))
                                    obs = self._format_observation(
                                        self._driver.fill(srch_inp['id'], want_opt, submit=False, guard=fguard)
                                    )
                                    last_acted = f'“{srch_inp["label"]}” 입력 완료'
                                    steps.append({'step': len(steps) + 1, 'acted': last_acted, 'reason': f'터미널 검색({want_opt})', 'gate': obs.get('gate')})
                                    if _check_post_step(obs) or len(steps) >= step_budget:
                                        break
                                    if rstep.get('search_button_label'):
                                        sbtn = self._match_recipe_button(obs, [str(rstep['search_button_label'])], exact_only=True)
                                        if sbtn is not None:
                                            sfresh, sacted, spend = self._recipe_click_safe(obs, sbtn)
                                            if spend is not None:
                                                pending = spend
                                                last_reason = spend['reason']
                                                break
                                            if sfresh is None:
                                                last_reason = '결제·보증금 단계는 맥 전용 Chrome에서 직접 확인해 진행해 주세요.'
                                                break
                                            obs = sfresh
                                            last_acted = sacted
                                            steps.append({'step': len(steps) + 1, 'acted': sacted, 'reason': f'터미널 조회({want_opt})', 'gate': obs.get('gate')})
                                            if _check_post_step(obs) or len(steps) >= step_budget:
                                                break
                                    opt_btn = self._match_recipe_button(
                                        obs,
                                        [want_opt],
                                        exact_only=bool(rstep.get('option_exact')),
                                    )
                            if opt_btn is None:
                                drift_detected = True
                                last_reason = '사이트 화면이 바뀌었어요. 안전을 위해 자동 진행을 멈췄으니 맥 전용 Chrome에서 확인해 주세요.'
                                break
                            else:
                                fresh2, acted2, pend2 = self._recipe_click_safe(obs, opt_btn)
                                if pend2 is not None:
                                    pending = pend2
                                    last_reason = pend2['reason']
                                    break
                                if fresh2 is None:
                                    last_reason = '결제·보증금 단계는 맥 전용 Chrome에서 직접 확인해 진행해 주세요.'
                                    break
                                obs = fresh2
                                last_acted = acted2
                                last_reason = f'“{want_opt}” 선택 완료'
                                steps.append({'step': len(steps) + 1, 'acted': acted2, 'reason': last_reason, 'gate': obs.get('gate')})
                                if _check_post_step(obs) or len(steps) >= step_budget:
                                    break
                                confirm_labels = list(rstep.get('confirm_labels') or [])
                                if confirm_labels:
                                    cfm_btn = self._match_recipe_button(obs, confirm_labels, exact_only=True)
                                    if cfm_btn is None:
                                        drift_detected = True
                                        last_reason = '사이트 화면이 바뀌었어요. 안전을 위해 자동 진행을 멈췄으니 맥 전용 Chrome에서 확인해 주세요.'
                                        break
                                    else:
                                        fresh3, acted3, pend3 = self._recipe_click_safe(obs, cfm_btn)
                                        if pend3 is not None:
                                            pending = pend3
                                            last_reason = pend3['reason']
                                            break
                                        if fresh3 is None:
                                            last_reason = '결제·보증금 단계는 맥 전용 Chrome에서 직접 확인해 진행해 주세요.'
                                            break
                                        obs = fresh3
                                        last_acted = acted3
                                        last_reason = f'“{want_opt}” 선택 확정'
                                        steps.append({'step': len(steps) + 1, 'acted': acted3, 'reason': last_reason, 'gate': obs.get('gate')})
                                        if _check_post_step(obs):
                                            break
                        elif kind == 'picker_or_local_ai':
                            _ensure_client()
                            has_date = bool(slots.get('date') or slots.get('day'))
                            has_time = bool(slots.get('time'))
                            if rstep.get('hint_time_only') and has_time and not has_date:
                                hint_tpl = str(rstep['hint_time_only'])
                            elif rstep.get('hint_date_only') and has_date and not has_time:
                                hint_tpl = str(rstep['hint_date_only'])
                            else:
                                hint_tpl = str(rstep.get('hint') or active_goal)
                            narrow_goal = render_slot_text(hint_tpl, slots)
                            ai_budget = max(1, min(int(rstep.get('max_ai_steps') or 1), 8))
                            confirm_raw = list(rstep.get('confirm_labels') or [])
                            done_confirm = [str(c).strip().lower() for c in confirm_raw if str(c).strip()]
                            sub_halted = False
                            sub_completed = False
                            for _ in range(ai_budget):
                                if len(steps) >= step_budget:
                                    break
                                res = self._ai_step(
                                    obs,
                                    narrow_goal,
                                    preferred,
                                    site=site,
                                    client=client,
                                    sub=sub,
                                    preserve_goal=True,
                                )
                                obs = res['observation']
                                last_reason = res.get('reason')
                                acted_now = res.get('acted')
                                if acted_now:
                                    last_acted = acted_now
                                steps.append({'step': len(steps) + 1, 'acted': acted_now, 'reason': last_reason, 'gate': obs.get('gate')})
                                if res.get('pending_approval') is not None:
                                    pending = res['pending_approval']
                                    sub_halted = True
                                    break
                                if _check_post_step(obs) or not acted_now:
                                    sub_halted = True
                                    break
                                if done_confirm and any(f'“{c}”' in str(acted_now).lower() for c in done_confirm):
                                    sub_completed = True
                                    break
                                confirm_still_visible = bool(
                                    confirm_raw and self._match_recipe_button(obs, confirm_raw, exact_only=True) is not None
                                )
                                if skip_tpl and not confirm_still_visible:
                                    cur_btn_labels = [str(b.get('label') or '') for b in (obs.get('buttons') or [])]
                                    cur_val_lines = [f'{k}: {v}' for k, v in (obs.get('current_values') or {}).items()]
                                    if any(
                                        screen_already_satisfies(t, cur_btn_labels + cur_val_lines, obs.get('excerpt', ''), skip_tpl, slots)
                                        for t in (list(rstep.get('trigger_labels') or []) or [''])
                                    ):
                                        sub_completed = True
                                        break
                            if sub_halted:
                                break
                            if done_confirm and not sub_completed:
                                drift_detected = True
                                last_reason = '선택창 확정을 마치지 못해 안전을 위해 자동 진행을 멈췄어요. 맥 전용 Chrome에서 확인해 주세요.'
                                break

                elif kind == 'ai_handoff':
                    remaining = max(1, step_budget - len(steps))
                    tail = self._auto_loop_ai(obs, active_goal, preferred, max_steps=remaining, site=site)
                    obs = tail['observation']
                    last_reason = tail.get('reason') or last_reason
                    if tail.get('acted'):
                        last_acted = tail['acted']
                    pending = tail.get('pending_approval')
                    cross_origin = bool(tail.get('cross_origin'))
                    base_step = len(steps)
                    for st in tail.get('steps') or []:
                        steps.append({**st, 'step': base_step + int(st.get('step') or 1)})
                    break

                elif kind == 'choose_candidate':
                    nb_status = (obs.get('naver_booking_analysis') or {}).get('status')
                    if site == 'naver_booking' and nb_status in ('slot_pick', 'pre_confirm'):
                        continue
                    if (
                        site == 'naver_booking'
                        and nb_status == 'place_list'
                        and is_generic_place_discovery_query(slots.get('venue') or '')
                    ):
                        handoff_reason_code = 'generic_list'
                        last_reason = (
                            f'특정 매장명이 아니라 음식·카테고리 검색(“{slots.get("venue") or ""}”)이라 '
                            '임의로 매장을 고르지 않고 후보 목록 화면에서 멈췄어요. 원하시는 매장을 골라 알려 주세요.'
                        )
                        break
                    if not (obs.get('buttons') or []):
                        consecutive_misses += 1
                    else:
                        _ensure_client()
                        narrow_goal = render_slot_text(str(rstep.get('hint') or active_goal), slots)
                        res = self._ai_step(
                            obs,
                            narrow_goal,
                            preferred,
                            site=site,
                            client=client,
                            sub=sub,
                            preserve_goal=True,
                        )
                        obs = res['observation']
                        last_reason = res.get('reason')
                        if res.get('acted'):
                            consecutive_misses = 0
                            last_acted = res['acted']
                        else:
                            consecutive_misses += 1
                        steps.append({'step': len(steps) + 1, 'acted': res.get('acted'), 'reason': last_reason, 'gate': obs.get('gate')})
                        if res.get('pending_approval') is not None:
                            pending = res['pending_approval']
                            break
                        if _check_post_step(obs) or not res.get('acted'):
                            break

                if consecutive_misses >= max_misses:
                    drift_detected = True
                    last_reason = '사이트 화면이 바뀌었어요. 안전을 위해 자동 진행을 멈췄으니 맥 전용 Chrome에서 확인해 주세요.'
                    break
        except Exception as exc:
            refusal = isinstance(exc, LedgerError)
            if refusal and not steps:
                raise
            last_reason = str(exc) if refusal else _STEP_FAILED
            try:
                obs = self._format_observation(self._driver.observe())
            except Exception:
                pass
            steps.append({'step': len(steps) + 1, 'acted': None, 'reason': last_reason, 'gate': obs.get('gate')})
        finally:
            self._set_progress(
                active=False,
                step=len(steps),
                max_steps=step_budget,
                phase='idle',
                host=obs.get('host', ''),
                detail=last_reason or '',
            )

        summary = last_acted or (
            f'{len(steps)}단계 확인 완료' if any(st.get('acted') for st in steps) and not drift_detected else None
        )
        handoff_obj = _attach_handoff(obs, reason_txt=last_reason)
        return {
            'acted': summary,
            'reason': last_reason,
            'pending_approval': pending,
            'cross_origin': cross_origin,
            'observation': obs,
            'steps': steps,
            'recipe_used': site,
            'drift_detected': drift_detected,
            'mobile_handoff': handoff_obj,
        }

    def _auto_loop(self, initial: dict, goal: str, preferred, *, max_steps: int = 4, site: str | None = None) -> dict:
        inferred_site = site or self._infer_site_from_host(initial.get('host', ''))
        recipe = get_site_recipe(inferred_site)
        if recipe is not None and inferred_site is not None:
            return self._recipe_loop(
                initial,
                goal,
                preferred,
                recipe=recipe,
                max_steps=max_steps,
                site=inferred_site,
            )
        return self._auto_loop_ai(initial, goal, preferred, max_steps=max_steps, site=site)

    def _auto_loop_ai(self, initial: dict, goal: str, preferred, *, max_steps: int = 4, site: str | None = None) -> dict:
        _, sub, client = self._pick_chat_client(preferred)
        obs = initial
        initial_domain = _site_registrable_domain(initial.get('host', ''))
        active_site = site
        active_goal = goal
        hops_used = 0
        steps: list[dict] = []
        last_reason = None
        last_acted = None
        pending = None
        cross_origin = False
        failed = False

        try:
            for idx in range(max_steps):
                self._set_progress(
                    active=True,
                    step=idx + 1,
                    max_steps=max_steps,
                    phase='observing',
                    host=obs.get('host', ''),
                    detail=obs.get('title') or '현재 화면을 읽고 있어요',
                )
                if obs.get('gate') is not None:
                    last_reason = f'보안·인증 게이트({obs["gate"]})에서 멈췄어요. 직접 확인해 주세요.'
                    break
                rail = obs.get('rail_analysis') or {}
                if rail.get('status') == 'pre_checkout':
                    last_reason = '예매 앞단(열차·좌석·운임 확인 화면)까지 이동해 스크린샷을 확보했어요. 최종 결제는 맥 전용 Chrome에서 직접 진행해 주세요.'
                    break
                booking = obs.get('naver_booking_analysis') or {}
                if booking.get('status') == 'pre_confirm':
                    last_reason = '네이버 예약 확인 화면(결제·확정 직전)까지 이동해 스크린샷을 확보했어요. 최종 확정·결제는 맥 전용 Chrome에서 직접 확인해 주세요.'
                    break

                self._set_progress(
                    active=True,
                    step=idx + 1,
                    max_steps=max_steps,
                    phase='acting',
                    host=obs.get('host', ''),
                    detail=f'{idx + 1}/{max_steps}단계 판단 중',
                )
                try:
                    res = self._ai_step(obs, active_goal, preferred, site=active_site, client=client, sub=sub)
                except Exception as exc:
                    refusal = isinstance(exc, LedgerError)
                    if refusal and not steps:
                        raise  # Nothing ran yet: keep the original status (409/429/...) for the caller.
                    # Earlier clicks already happened on the real page, and this one may have landed before the
                    # driver gave up. Report what ran and what the page shows now instead of losing it to a 500.
                    failed = True
                    if not refusal:
                        logging.warning('Web auto loop step %d failed (%s)', idx + 1, type(exc).__name__)
                    last_reason = str(exc) if refusal else _STEP_FAILED
                    try:
                        obs = self._format_observation(self._driver.observe())
                    except Exception:
                        pass
                    steps.append({'step': idx + 1, 'acted': None, 'reason': last_reason, 'gate': obs.get('gate')})
                    break
                active_goal = self._last_goal or active_goal
                obs = res['observation']
                last_reason = res.get('reason')
                if res.get('acted'):
                    last_acted = res['acted']
                steps.append({
                    'step': idx + 1,
                    'acted': res.get('acted'),
                    'reason': last_reason,
                    'gate': obs.get('gate'),
                })
                self._set_progress(
                    active=True,
                    step=idx + 1,
                    max_steps=max_steps,
                    phase='stepped',
                    host=obs.get('host', ''),
                    detail=res.get('acted') or last_reason or '',
                )

                current_domain = _site_registrable_domain(obs.get('host', ''))
                if (
                    initial_domain
                    and current_domain
                    and current_domain != initial_domain
                    and obs.get('host') not in _LOGIN_HOSTS
                    and obs.get('gate') is None
                ):
                    trusted_site = self._trusted_hop_site(obs.get('host', '')) if hops_used < 1 else None
                    if trusted_site is not None:
                        hops_used += 1
                        active_site = trusted_site
                        initial_domain = current_domain
                    else:
                        cross_origin = True
                        last_reason = '허용된 사이트 밖 주소로 이동해 확인을 위해 멈췄어요.'
                        break

                if res.get('pending_approval') is not None:
                    pending = res['pending_approval']
                    break
                rail_after = obs.get('rail_analysis') or {}
                if rail_after.get('status') == 'pre_checkout':
                    last_reason = '예매 앞단(열차·좌석·운임 확인 화면)까지 이동해 스크린샷을 확보했어요. 최종 결제는 맥 전용 Chrome에서 직접 진행해 주세요.'
                    break
                booking_after = obs.get('naver_booking_analysis') or {}
                if booking_after.get('status') == 'pre_confirm':
                    last_reason = '네이버 예약 확인 화면(결제·확정 직전)까지 이동해 스크린샷을 확보했어요. 최종 확정·결제는 맥 전용 Chrome에서 직접 확인해 주세요.'
                    break
                if rail_after.get('sold_out_reason') and not res.get('acted'):
                    last_reason = rail_after['sold_out_reason']
                    break
                if obs.get('gate') is not None or not res.get('acted'):
                    break
        finally:
            self._set_progress(
                active=False,
                step=len(steps),
                max_steps=max_steps,
                phase='idle',
                host=obs.get('host', ''),
                detail=last_reason or '',
            )

        summary = last_acted or (
            f'{len(steps)}단계 확인 완료' if any(st.get('acted') for st in steps) and not failed else None
        )
        handoff_obj = self._build_mobile_handoff(
            active_site,
            reason=str(last_reason or ''),
            current_url=self._last_url,
            gate=obs.get('gate'),
            query=self._last_query,
            goal=active_goal,
        )
        if handoff_obj is not None:
            obs['mobile_handoff'] = handoff_obj
        return {
            'acted': summary,
            'reason': last_reason,
            'pending_approval': pending,
            'cross_origin': cross_origin,
            'observation': obs,
            'steps': steps,
            'mobile_handoff': handoff_obj,
        }


def _parse_step_json(raw_text: str) -> dict:
    if not isinstance(raw_text, str):
        return {'decision': 'needs_user', 'reason': 'AI 응답을 읽지 못했어요.'}
    text = raw_text.strip()
    if text.startswith('```'):
        lines = text.splitlines()
        if lines and lines[0].startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip() == '```':
            lines = lines[:-1]
        text = '\n'.join(lines).strip()
    for candidate in (text,):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            start, end = candidate.find('{'), candidate.rfind('}')
            if 0 <= start < end:
                try:
                    obj = json.loads(candidate[start : end + 1])
                    if isinstance(obj, dict):
                        return obj
                except ValueError:
                    pass
    return {'decision': 'needs_user', 'reason': redact_text(text, 160) or '화면에서 다음 동작을 직접 확인해 주세요.'}
