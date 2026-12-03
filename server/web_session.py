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
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
import threading
from urllib.parse import quote_plus, urlsplit

from agent_memory import KST, _atomic_write_json_0600, get_site_playbook
from custom_sites import CustomSiteStore, MAX_CUSTOM_SITES, merged_sites, resolve_site, verify_host_global_ips
from free_chat import contains_sensitive_text
from ledger import LedgerError
from reservation_ledger import ReservationLedger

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
    r'예약|신청|접수|제출|주문|확정|예매|취소|대기\s*등록|웨이팅\s*등록|\b(?:reserve|book|submit)\b',
    re.IGNORECASE,
)
_CAPTCHA_TEXT = re.compile(
    r'cloudflare|attention required|verify you are human|cf-turnstile|g-recaptcha|h-captcha|'
    r'access\s+denied.*reference\s*#\s*18\.|reference\s*#\s*18\.[0-9a-f.]+|you do not have permission to access|'
    r'보안\s*문자|사람인지\s*확인|로봇이\s*아닙니다|'
    r'자동화된\s*요청(?:으로)?\s*감지|자동화\s*요청.*차단|code\s*:\s*-4003',
    re.IGNORECASE,
)
_LOGIN_TEXT = re.compile(
    r'본인\s*인증|휴대폰\s*인증|간편\s*로그인|카카오\s*로그인|네이버\s*로그인|one-time\s*code',
    re.IGNORECASE,
)
_PAYMENT_TEXT = re.compile(
    r'보증금\s*결제|카드\s*결제|결제\s*수단|카드\s*번호|유효기간|cvc|cvv',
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
            or host.endswith(('.local', '.localhost'))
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
    if host in _LOGIN_HOSTS or '/login' in u.path.lower() or '/signin' in u.path.lower():
        return 'login'
    if any(tok in host for tok in _PAYMENT_TOKENS) or '/checkout' in u.path.lower() or '/pay' in u.path.lower():
        return 'payment'
    return None


def redact_text(value: str, limit: int = MAX_EXCERPT) -> str:
    if not isinstance(value, str):
        return ''
    text = ' '.join(value.split()).strip()
    for pat in _REDACT_PATTERNS:
        text = pat.sub('[REDACTED]', text)
    return text[:limit]


def _classify_button(label: str) -> tuple[bool, bool]:
    payment = bool(_PAYMENT_BUTTON.search(label))
    commit = bool(payment or _COMMIT_BUTTON.search(label))
    return commit, payment


_INSPECT_DOM_JS = r"""() => {
  const visible = e => e && e.checkVisibility && e.checkVisibility({checkOpacity:true, checkVisibilityCSS:true}) && !!e.getClientRects().length;
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const body = norm(document.body ? document.body.innerText : '');
  const hasCaptcha = !!document.querySelector('.g-recaptcha,.h-captcha,.cf-turnstile,[data-sitekey],iframe[src*="challenges.cloudflare.com"]');
  const hasPassword = !![...document.querySelectorAll('input[type=password]')].some(visible);
  const hasOtp = !![...document.querySelectorAll('input[autocomplete="one-time-code"]')].some(visible);
  const hasCc = !![...document.querySelectorAll('input[autocomplete^="cc-"]')].some(visible);

  document.querySelectorAll('[data-pobi-wid]').forEach(el => el.removeAttribute('data-pobi-wid'));

  const skipBoilerplate = /^(본문\s*바로가기|주메뉴\s*바로가기|이용약관|개인정보처리방침|여객운송약관.*|이메일무단수집거부|저작권정책|지원\s*브라우저\s*안내|관련\s*사이트|인쇄|팝업열기|Language)$/i;
  const actionRe = /열차\s*조회|더보기|예매|예약|선택|일반실|특실|매진임박|입석|결제|발권|취소|신청|장바구니|적용|확인|[\d,]+원/;
  const rawBtns = [];
  const btnNodes = [...document.querySelectorAll('button, a[href], input[type=submit], input[type=button], [role=button]')];
  for (let order = 0; order < btnNodes.length; order++) {
    const el = btnNodes[order];
    if (!visible(el) || el.matches(':disabled,[aria-disabled=true]')) continue;
    const label = norm(el.tagName === 'INPUT' ? el.value : (el.innerText || el.getAttribute('aria-label') || ''));
    if (!label || label.length > 48 || skipBoilerplate.test(label)) continue;
    const inMain = !!el.closest('main, table, .tckList, .sub_content, [role="dialog"]');
    const inChrome = !inMain && !!el.closest('header, nav, footer, .gnb, #header, #footer');
    const score = (actionRe.test(label) ? 2 : 0) + (inMain ? 2 : 0) - (inChrome ? 2 : 0);
    rawBtns.push({el, label, score, order});
  }
  rawBtns.sort((a, b) => (b.score - a.score) || (a.order - b.order));
  const buttons = [];
  for (const item of rawBtns) {
    if (buttons.length >= 36) break;
    const id = buttons.length;
    item.el.setAttribute('data-pobi-wid', 'btn-' + id);
    buttons.push({id, label: item.label});
  }

  const inputs = [];
  const inNodes = [...document.querySelectorAll('input, textarea, select')];
  for (const el of inNodes) {
    if (inputs.length >= 8) break;
    if (!visible(el) || el.matches(':disabled')) continue;
    const tp = (el.type || '').toLowerCase();
    if (['password', 'file', 'hidden', 'submit', 'button', 'reset', 'checkbox', 'radio'].includes(tp)) continue;
    if ((el.autocomplete || '').toLowerCase().startsWith('cc-')) continue;
    const lbl = norm(([...(el.labels || [])].map(l => l.innerText).join(' ')) || el.placeholder || el.getAttribute('aria-label') || el.name || tp || '입력');
    if (!lbl) continue;
    const id = inputs.length;
    el.setAttribute('data-pobi-wid', 'in-' + id);
    inputs.push({id, label: lbl.slice(0, 40), kind: el.tagName === 'SELECT' ? 'select' : (tp || 'text')});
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
          buttons.push({id: newId, label: bookLabel});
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
    railRows,
    railHold,
    naverSearchCards,
  };
}"""


def _private_dir(path: Path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise LedgerError(503, '맥의 포비 전용 Chrome 프로필 권한을 확인해 주세요.')


class _PlaywrightCdpDriver:
    """Controls the owner's isolated Chrome profile via loopback CDP (no default Chrome profile access)."""

    def __init__(self, base_dir: Path, port: int):
        self.base_dir = base_dir
        self.port = port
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
                proc = subprocess.Popen(
                    [
                        str(chrome),
                        f"--user-data-dir={self.base_dir / 'profile'}",
                        '--remote-debugging-address=127.0.0.1',
                        f'--remote-debugging-port={self.port}',
                        '--enable-automation',
                        '--no-first-run',
                        '--no-default-browser-check',
                        'about:blank',
                    ],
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
                        raise LedgerError(503, '맥에서 포비 전용 Chrome을 시작하지 못했어요.')
                    time.sleep(0.15)

    def shutdown(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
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
                    try:
                        os.killpg(int(raw_pid), signal.SIGTERM)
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
                page.bring_to_front()
            else:
                page = ctx.new_page()
                page.goto(url, wait_until='domcontentloaded', timeout=15000)
                page.wait_for_timeout(600)
                self._cap_open_pages(ctx, {page})
            self._active_url = page.url
            return self._read_page(page)

    def observe(self) -> dict:
        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is None or page.url == 'about:blank':
                raise LedgerError(409, '열려 있는 포비 웹 탭이 없어요. 먼저 사이트를 열어 주세요.')
            page.bring_to_front()
            self._active_url = page.url
            return self._read_page(page)

    def click(self, target_id: int) -> dict:
        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is None:
                raise LedgerError(409, '열려 있는 포비 웹 탭이 없어요.')
            loc = page.locator(f'[data-pobi-wid="btn-{target_id}"]')
            if loc.count() != 1:
                raise LedgerError(409, '선택한 버튼을 찾을 수 없어요. 다시 확인해 주세요.')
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
                popup.bring_to_front()
                self._cap_open_pages(ctx, {page, popup})
                page = popup
            else:
                self._settle_redirect_if_needed(page)
            self._active_url = page.url
            return self._read_page(page)

    def back_tab(self) -> dict | None:
        if not self.is_running() or not self._parent_url:
            self._parent_url = None
            return None
        target_parent = self._parent_url
        with self._context() as ctx:
            current = self._pick_page(ctx)
            pages = [p for p in ctx.pages if not p.is_closed()]
            parent = next((p for p in reversed(pages) if p.url == target_parent), None)
            if current is not None and current is not parent:
                try:
                    current.close()
                except Exception:
                    pass
            if parent is None or parent.is_closed():
                pages = [p for p in ctx.pages if not p.is_closed() and p.url != 'about:blank']
                parent = pages[-1] if pages else ctx.new_page()
                if parent.url != target_parent:
                    parent.goto(target_parent, wait_until='domcontentloaded', timeout=15000)
                    parent.wait_for_timeout(400)
            self._parent_url = None
            parent.bring_to_front()
            self._active_url = parent.url
            return self._read_page(parent)

    def has_naver_auth_cookies(self) -> bool:
        if not self.is_running():
            return False
        try:
            with self._context() as ctx:
                cookies = ctx.cookies('https://www.naver.com')
                return any(c.get('name') in ('NID_AUT', 'NID_SES') and c.get('value') for c in cookies)
        except Exception:
            return False

    def fill(self, target_id: int, value: str, *, submit: bool = False) -> dict:
        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is None:
                raise LedgerError(409, '열려 있는 포비 웹 탭이 없어요.')
            loc = page.locator(f'[data-pobi-wid="in-{target_id}"]')
            if loc.count() != 1:
                raise LedgerError(409, '입력칸을 찾을 수 없어요. 다시 확인해 주세요.')
            loc.fill(value, timeout=5000)
            if submit:
                loc.press('Enter', timeout=3000)
            page.wait_for_timeout(700)
            self._active_url = page.url
            return self._read_page(page)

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

    def observe_light(self) -> dict:
        if not self.is_running():
            return {'running': False, 'url': '', 'gate': None, 'buttons': [], 'inputs': [], 'screenshot_b64': None}
        with self._context() as ctx:
            page = self._pick_page(ctx)
            if page is None or page.url == 'about:blank':
                return {'running': True, 'url': '', 'gate': None, 'buttons': [], 'inputs': [], 'screenshot_b64': None}
            data = self._read_page(page, include_screenshot=False)
            data['running'] = True
            return data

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
                if pid.isdecimal():
                    subprocess.run(
                        [
                            'osascript',
                            '-e',
                            f'tell application "System Events" to set frontmost of (first process whose unix id is {pid}) to true',
                        ],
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

    def _read_page(self, page, *, include_screenshot: bool = True) -> dict:
        try:
            raw = page.evaluate(_INSPECT_DOM_JS)
        except Exception:
            page.wait_for_timeout(350)
            raw = page.evaluate(_INSPECT_DOM_JS)
        url = str(raw.get('url') or page.url or '')
        url_gate = classify_url_safety(url)
        if url_gate == 'blocked' or raw.get('hasCaptcha') or _CAPTCHA_TEXT.search(raw.get('excerpt', '')):
            gate = 'blocked' if url_gate == 'blocked' else 'captcha'
        elif url_gate == 'payment' or raw.get('hasCc') or _PAYMENT_TEXT.search(raw.get('excerpt', '')):
            gate = 'payment'
        elif url_gate == 'login' or raw.get('hasPassword') or raw.get('hasOtp') or _LOGIN_TEXT.search(raw.get('excerpt', '')):
            gate = 'login'
        else:
            gate = None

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
            'buttons': raw.get('buttons') or [],
            'inputs': raw.get('inputs') or [],
            'rail_rows': raw.get('railRows') or [],
            'rail_hold': raw.get('railHold'),
            'naver_search_cards': raw.get('naverSearchCards') or [],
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


def _goal_clock(goal: str) -> str | None:
    if not goal:
        return None
    m = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', goal)
    if m:
        return f'{int(m.group(1)):02d}:{m.group(2)}'
    m_kr = re.search(r'(오전|오후|저녁)?\s*(\d{1,2})\s*시(?:\s*(\d{1,2})\s*분)?', goal)
    if not m_kr:
        return None
    h = int(m_kr.group(2))
    mm = int(m_kr.group(3) or '0')
    if m_kr.group(1) in ('오후', '저녁') and h < 12:
        h += 12
    if 0 <= h <= 23 and 0 <= mm <= 59:
        return f'{h:02d}:{mm:02d}'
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
        elif any(tok in std for tok in ('예약', '가능', '선택', '매진임박')) and '예약대기' not in std and '매진' not in std:
            tier = 'full_seat'
        elif any(tok in fst for tok in ('예약', '가능', '선택', '매진임박')) and '매진' not in fst:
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

    alternatives = sorted(
        [r for r in norm_rows if r['bookable']],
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
    (re.compile(r'식당|맛집|카페|레스토랑|브런치|이자카야|파스타|한식'), 'restaurant'),
)


def build_naver_place_search_url(query: str, goal: str = '') -> str:
    combined = f'{query} {goal}'.strip().lower()
    category = 'place'
    for pat, slug in _NAVER_PLACE_CATEGORY_PATHS:
        if pat.search(combined):
            category = slug
            break
    return f'https://m.place.naver.com/{category}/list?query={quote_plus(query)}'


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
    time_m = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', text)
    staff_m = re.search(r'([가-힣A-Za-z0-9]{1,12}\s*(?:디자이너|원장|실장|선생님|룸|좌석|코트|석))', text)
    npay_badge = bool(re.search(r'네이버\s*페이|n\s*pay|npay', text, re.IGNORECASE))
    deposit_required = bool(re.search(r'예약금|선결제|보증금', text))

    has_confirm_btn = any(
        b.get('commit') or any(tok in (b.get('label') or '') for tok in ('예약 확정', '예약하기', '예약 신청', '결제'))
        for b in buttons
    )
    is_booking_host = 'booking.naver.com' in h or '/booking' in url_lower
    is_pre_confirm = is_booking_host and (
        bool(re.search(r'예약\s*확인|예약자\s*확인|예약\s*확정|결제\s*전\s*확인', text))
        or (bool(date_m or time_m) and has_confirm_btn)
    )
    if is_pre_confirm:
        status = 'pre_confirm'
    elif is_booking_host or bool(re.search(r'날짜\s*선택|시간\s*선택|예약\s*옵션|인원\s*선택', text)):
        status = 'slot_pick'
    else:
        status = 'place_list'

    venue = redact_text(title.split('·')[0].split(':')[0].strip() or '네이버 예약 매장', 48)
    branch_m = re.search(r'([가-힣A-Za-z0-9]+점)\b', venue)
    return {
        'venue': venue,
        'branch': branch_m.group(1) if branch_m else '',
        'selected_date': redact_text(date_m.group(1), 24) if date_m else '',
        'selected_time': f'{int(time_m.group(1)):02d}:{time_m.group(2)}' if time_m else '',
        'staff_or_seat': redact_text(staff_m.group(1), 24) if staff_m else '',
        'npay_badge': npay_badge,
        'deposit_required': deposit_required,
        'status': status,
        'summary': redact_text(excerpt or title, 180),
    }


def analyze_naver_shopping_observation(
    raw: dict,
    host: str,
    title: str,
    excerpt: str,
    buttons: list[dict],
    *,
    goal: str = '',
) -> dict | None:
    """Rank vendor offers on shopping.naver.com / msearch.shopping.naver.com excluding ads by default."""
    h = (host or '').lower().strip().rstrip('.')
    if not _host_matches(h, 'shopping.naver.com'):
        return None

    allow_ads = bool(re.search(r'광고\s*포함|스폰서\s*포함', goal or ''))
    offers: list[dict] = []
    sponsored_count = 0
    for btn in buttons:
        label = str(btn.get('label') or '').strip()
        price_m = re.search(r'(\d{1,3}(?:,\d{3})+|\d{4,7})\s*원', label)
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
        offers.append({
            'vendor': vendor,
            'price_krw': price_krw,
            'shipping_fee_krw': ship_krw,
            'effective_total_krw': price_krw + ship_krw,
            'npay_points_krw': npay_krw,
            'delivery_badge': delivery_badge,
            'is_sponsored': is_sponsored,
            'button_id': btn.get('id'),
            'label': redact_text(label, 48),
        })

    if not offers:
        return None
    visible_offers = offers if allow_ads else [o for o in offers if not o['is_sponsored']]
    visible_offers.sort(key=lambda o: (o['effective_total_krw'], -o['npay_points_krw']))
    all_sorted = sorted(offers, key=lambda o: (1 if o['is_sponsored'] else 0, o['effective_total_krw']))
    return {
        'offers': all_sorted[:6],
        'sponsored_filtered_count': sponsored_count,
        'best_offer': visible_offers[0] if visible_offers else all_sorted[0],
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
        memory=None,
        custom_sites=None,
        ip_resolver=None,
        port: int | None = None,
        driver=None,
        reservation_ledger=None,
    ):
        self.base_dir = Path(base_dir)
        self.chat = chat
        self.gemini = gemini
        self.openclaw = openclaw
        self.memory = memory
        self._custom_sites = custom_sites
        self.reservation_ledger = reservation_ledger if reservation_ledger is not None else ReservationLedger(self.base_dir.parent)
        self._ip_resolver = ip_resolver
        self.port = port or int(os.getenv('POBI_WEB_SESSION_PORT', str(DEFAULT_PORT)))
        self._driver = driver if driver is not None else _PlaywrightCdpDriver(self.base_dir, self.port)
        self._lock = threading.Lock()
        self._progress_lock = threading.Lock()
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
        self._last_goal: str = ''
        self._last_shopping_offers: list[dict] = []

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

    def get_progress(self) -> dict:
        with self._progress_lock:
            return dict(self._progress)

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
            return {'last_cleared_at': None, 'confirmed_hosts': {}, 'naver_logged_in': False}
        try:
            raw = json.loads(self.meta_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'last_cleared_at': None, 'confirmed_hosts': {}, 'naver_logged_in': False}
        if not isinstance(raw, dict):
            return {'last_cleared_at': None, 'confirmed_hosts': {}, 'naver_logged_in': False}
        hosts = raw.get('confirmed_hosts')
        return {
            'last_cleared_at': raw.get('last_cleared_at') if isinstance(raw.get('last_cleared_at'), str) else None,
            'confirmed_hosts': {str(k): str(v) for k, v in hosts.items()} if isinstance(hosts, dict) else {},
            'naver_logged_in': bool(raw.get('naver_logged_in', False)),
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
                naver_auth = bool(self._driver.has_naver_auth_cookies())
            except Exception:
                naver_auth = None
        if (gate is None and host and host != 'about:blank') or naver_auth is not None:
            meta = self._load_meta()
            if gate is None and host and host != 'about:blank':
                hosts = meta['confirmed_hosts']
                hosts[host] = datetime.now(KST).isoformat()
            if naver_auth is not None:
                meta['naver_logged_in'] = naver_auth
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
            self._save_meta({'last_cleared_at': datetime.now(KST).isoformat(), 'confirmed_hosts': {}, 'naver_logged_in': False})

    def _sites_payload(self) -> list[dict]:
        meta = self._load_meta()
        confirmed = meta.get('confirmed_hosts') or {}
        naver_logged = bool(meta.get('naver_logged_in', False))
        naver_site_ids = frozenset({'naver_booking', 'naver_shopping', 'naver_search'})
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
        acquired = self._lock.acquire(timeout=0.3)
        if not acquired:
            return {'running': bool(self._driver.is_running()), 'gate': self._last_gate, 'host': self._last_host, 'cached': True}
        try:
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
            raw_gate = raw.get('gate')
            url_gate = classify_url_safety(url) if url else None
            excerpt = str(raw.get('excerpt') or '')
            gate = raw_gate if raw_gate in ('captcha', 'login', 'payment', 'blocked') else url_gate
            if url_gate == 'blocked':
                gate = 'blocked'
            elif raw_gate == 'captcha' or _CAPTCHA_TEXT.search(excerpt):
                gate = 'captcha'
            elif gate is None and _PAYMENT_TEXT.search(excerpt):
                gate = 'payment'
            self._last_gate = gate
            self._last_host = host
            return {'running': True, 'gate': gate, 'host': host, 'cached': False}
        finally:
            self._lock.release()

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
        excerpt = redact_text(str(raw.get('excerpt') or ''), MAX_EXCERPT)

        url_gate = classify_url_safety(url)
        raw_gate = raw.get('gate')
        gate = raw_gate if raw_gate in ('captcha', 'login', 'payment', 'blocked') else url_gate
        if url_gate == 'blocked':
            gate = 'blocked'
        elif raw_gate == 'captcha' or _CAPTCHA_TEXT.search(excerpt):
            gate = 'captcha'
        elif gate is None and _PAYMENT_TEXT.search(excerpt):
            gate = 'payment'

        buttons = []
        for idx, item in enumerate(raw.get('buttons') or []):
            if len(buttons) >= 36 or not isinstance(item, dict):
                continue
            label = redact_text(str(item.get('label') or ''), 48)
            if not label:
                continue
            bid = item.get('id') if type(item.get('id')) is int else idx
            commit, payment = _classify_button(label)
            buttons.append({
                'id': bid,
                'label': label,
                'commit': bool(item.get('commit')) or commit,
                'payment': bool(item.get('payment')) or payment,
            })

        inputs = []
        for idx, item in enumerate(raw.get('inputs') or []):
            if len(inputs) >= 8 or not isinstance(item, dict):
                continue
            label = redact_text(str(item.get('label') or ''), 40)
            if not label:
                continue
            iid = item.get('id') if type(item.get('id')) is int else idx
            kind = str(item.get('kind') or 'text')[:16]
            inputs.append({'id': iid, 'label': label, 'kind': kind})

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

        payload = json.dumps([url, title, gate, buttons, inputs], ensure_ascii=False, separators=(',', ':')).encode()
        snapshot_id = hmac.new(self._hmac_key(), payload, hashlib.sha256).hexdigest()
        self._record_host_meta(host, gate)

        result = {
            'host': host,
            'title': title,
            'excerpt': '' if gate in ('login', 'payment', 'blocked') else excerpt,
            'gate': gate,
            'buttons': buttons,
            'inputs': inputs,
            'has_back_tab': has_back_tab,
            'parent_host': parent_host,
            'screenshot_b64': shot,
            'snapshot_id': snapshot_id,
        }
        if rail_analysis is not None:
            result['rail_analysis'] = rail_analysis
        if naver_booking_analysis is not None:
            result['naver_booking_analysis'] = naver_booking_analysis
            if naver_booking_analysis.get('status') == 'pre_confirm':
                sel_d = str(naver_booking_analysis.get('selected_date') or '').strip()
                sel_t = str(naver_booking_analysis.get('selected_time') or '').strip()
                tm = re.fullmatch(r'(\d{1,2}):(\d{2})', sel_t)
                iso_d = None
                dm = re.fullmatch(r'(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})', sel_d)
                dm_kr = re.fullmatch(r'(\d{1,2})\s*월\s*(\d{1,2})\s*일', sel_d)
                if dm:
                    iso_d = f'{int(dm.group(1)):04d}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}'
                elif dm_kr:
                    now_kst = datetime.now(KST)
                    m_val, d_val = int(dm_kr.group(1)), int(dm_kr.group(2))
                    yr = now_kst.year
                    try:
                        cand = datetime(yr, m_val, d_val, tzinfo=KST)
                        if (now_kst - cand).days > 60:
                            cand = datetime(yr + 1, m_val, d_val, tzinfo=KST)
                        iso_d = cand.date().isoformat()
                    except ValueError:
                        iso_d = None
                if iso_d and tm:
                    iso_t = f'{int(tm.group(1)):02d}:{int(tm.group(2)):02d}'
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
            fallbacks = [
                o for o in self._last_shopping_offers
                if 'coupang' not in str(o.get('vendor', '')).lower() and '쿠팡' not in str(o.get('vendor', ''))
            ]
            if fallbacks:
                result['fallback_vendors'] = fallbacks[:3]
        return result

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
                return {
                    'sites': sites,
                    'custom_count': sum(1 for s in sites if s.get('custom')),
                    'max_custom': MAX_CUSTOM_SITES,
                    'ttl_days': self._ttl_days(),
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
                self._save_meta({'last_cleared_at': now_iso, 'confirmed_hosts': {}, 'naver_logged_in': False})
                self._last_gate = None
                self._last_host = ''
                self._last_shopping_offers = []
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
                query = validate_safe_input(body.get('query'), max_len=80, allow_empty=True)
                goal_val = validate_safe_input(body.get('goal'), max_len=200, allow_empty=True)
                self._last_goal = goal_val or query
                if site_id == 'naver_booking' and query:
                    target_url = build_naver_place_search_url(query, self._last_goal)
                elif query and spec.get('search_url'):
                    target_url = spec['search_url'].format(q=quote_plus(query))
                else:
                    target_url = spec['url']
                try:
                    raw_obs = self._driver.open_url(target_url, goal=self._last_goal)
                except TypeError:
                    raw_obs = self._driver.open_url(target_url)
                return self._format_observation(raw_obs)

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
                self._last_shopping_offers = []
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
                raise LedgerError(409, '화면 내용이 바뀌었어요. ‘다시 확인’을 눌러 최신 화면을 불러와 주세요.')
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
                fresh = self._format_observation(self._driver.click(btn['id']))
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
                fresh = self._format_observation(self._driver.fill(inp['id'], value, submit=body.get('submit') is True))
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
            max_steps = max(1, min(max_steps, 6))
            return self._auto_loop(current, goal, body.get('provider'), max_steps=max_steps, site=site_hint)

    def _pick_chat_client(self, preferred):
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
        raise LedgerError(409, 'AI 단계 제어를 쓰려면 맥에서 Gemini, ChatGPT 또는 OpenClaw를 먼저 연결해 주세요.')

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
        'naver.com', 'coupang.com', '11st.co.kr', 'gmarket.co.kr',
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

    def _ai_step(self, current: dict, goal: str, preferred, *, site: str | None = None, client=None) -> dict:
        if client is None:
            _, _, client = self._pick_chat_client(preferred)
        self._last_goal = goal
        steers = self._consume_steer()
        active_goal = goal if not steers else f"{goal} (실행 중 추가 지시: {'; '.join(steers)})"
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
        if current.get('rail_analysis') is not None:
            prompt_payload['rail_analysis'] = current['rail_analysis']
        prompt = json.dumps(prompt_payload, ensure_ascii=False)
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
            fresh = self._format_observation(self._driver.click(btn['id']))
            return {'acted': f'“{btn["label"]}” 선택 완료', 'reason': reason, 'pending_approval': None, 'observation': fresh}

        if decision == 'fill':
            inp = next((i for i in current['inputs'] if i['id'] == tid), None)
            if inp is None:
                return {'acted': None, 'reason': reason, 'pending_approval': None, 'observation': current}
            try:
                val = validate_safe_input(plan.get('value'), max_len=80, allow_empty=False)
            except LedgerError:
                return {'acted': None, 'reason': reason, 'pending_approval': None, 'observation': current}
            fresh = self._format_observation(self._driver.fill(inp['id'], val, submit=True))
            return {'acted': f'“{inp["label"]}” 입력 완료', 'reason': reason, 'pending_approval': None, 'observation': fresh}

        return {'acted': None, 'reason': reason, 'pending_approval': None, 'observation': current}

    def _auto_loop(self, initial: dict, goal: str, preferred, *, max_steps: int = 4, site: str | None = None) -> dict:
        _, _, client = self._pick_chat_client(preferred)
        obs = initial
        initial_domain = _site_registrable_domain(initial.get('host', ''))
        active_site = site
        hops_used = 0
        steps: list[dict] = []
        last_reason = None
        last_acted = None
        pending = None
        cross_origin = False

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
                res = self._ai_step(obs, goal, preferred, site=active_site, client=client)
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

        summary = last_acted or (f'{len(steps)}단계 확인 완료' if steps else None)
        return {
            'acted': summary,
            'reason': last_reason,
            'pending_approval': pending,
            'cross_origin': cross_origin,
            'observation': obs,
            'steps': steps,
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
