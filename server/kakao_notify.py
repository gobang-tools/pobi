"""Zero-typing KakaoTalk 'Send to Me' onboarding wizard & local Mac alert dispatcher (0600 state)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hmac
import html
import http.client
import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode
from urllib.request import Request, urlopen
import webbrowser

from agent_memory import _atomic_write_json_0600
from free_chat import contains_sensitive_text
from ledger import LedgerError
from tls_context import client_tls_context

KST = timezone(timedelta(hours=9))
KAKAO_AUTH_URL = 'https://kauth.kakao.com/oauth/authorize'
KAKAO_TOKEN_URL = 'https://kauth.kakao.com/oauth/token'
KAKAO_MEMO_URL = 'https://kapi.kakao.com/v2/api/talk/memo/default/send'
KAKAO_CONSOLE_URLS = {
    'apps': 'https://developers.kakao.com/console/app',
    'login_docs': 'https://developers.kakao.com/docs/latest/ko/kakaologin/common',
}
MAX_RECENT_ALERTS = 10
_STATE_TTL_SEC = 600


def _mask_key(key: str) -> str:
    raw = str(key or '').strip()
    if not raw:
        return ''
    if len(raw) <= 8:
        return '••••'
    return f'{raw[:4]}••••{raw[-4:]}'


def _sanitize_alert_text(text: str, *, max_len: int) -> str:
    cleaned = ' '.join(str(text or '').split()).strip()
    if contains_sensitive_text(cleaned):
        return '개인정보 보호를 위해 상세 내용은 앱 안에서 확인해 주세요.'
    if len(cleaned) <= max_len:
        return cleaned
    return f'{cleaned[: max_len - 1]}…'


def diagnose_kakao_error(code: str, desc: str = '') -> dict:
    """Translate raw Kakao OAuth/API error codes into plain Korean fix guides."""
    c = str(code or '').strip()
    d = str(desc or '').strip()
    upper = f'{c} {d}'.upper()

    if 'KOE006' in upper or 'REDIRECT' in upper:
        return {
            'code': 'KOE006',
            'step': 2,
            'title': '2단계 주소 붙여넣기가 빠졌어요',
            'guide': (
                '카카오 앱 화면의 [카카오 로그인] → [Redirect URI] 칸에 '
                '복사해 둔 주소(http://127.0.0.1:.../oauth/kakao)가 아직 들어가지 않았어요. '
                '아래 [주소 다시 복사] 후 붙여넣고 저장한 뒤 다시 시도해 주세요.'
            ),
            'action_label': '주소 다시 복사',
        }
    if 'KOE205' in upper or 'CONSENT' in upper or 'SCOPE' in upper or 'TALK_MESSAGE' in upper:
        return {
            'code': 'KOE205',
            'step': 2,
            'title': '‘카카오톡 메시지 전송’ 체크만 켜주세요',
            'guide': (
                '카카오 앱 화면의 [카카오 로그인] → [동의항목]에서 '
                '‘카카오톡 메시지 전송(talk_message)’을 [선택 동의] 또는 [이용 중 동의]로 켜주셔야 카톡 알림을 보낼 수 있어요.'
            ),
            'action_label': '동의항목 설정 열기',
        }
    if 'KOE101' in upper or 'CLIENT_ID' in upper:
        return {
            'code': 'KOE101',
            'step': 3,
            'title': 'REST API 키를 다시 확인해 주세요',
            'guide': (
                '복사한 키가 ‘네이티브 앱 키’나 ‘JavaScript 키’일 수 있어요. '
                '카카오 앱 [요약 정보]에서 ‘REST API 키’ 오른쪽 [복사] 버튼을 눌러 다시 연결해 주세요.'
            ),
            'action_label': '키 설정 화면 열기',
        }
    if 'KOE004' in upper or 'LOGIN' in upper and 'ENABLE' in upper:
        return {
            'code': 'KOE004',
            'step': 2,
            'title': '‘카카오 로그인 활성화’ 스위치가 꺼져 있어요',
            'guide': (
                '카카오 앱 [카카오 로그인] 화면 맨 위의 [활성화 설정] 스위치를 ON으로 켠 뒤 다시 시도해 주세요.'
            ),
            'action_label': '로그인 설정 열기',
        }
    if 'KOE303' in upper:
        return {
            'code': 'KOE303',
            'step': 2,
            'title': '방금 등록한 주소가 아직 저장되지 않았어요',
            'guide': (
                'Redirect URI 입력 칸 아래의 [저장] 버튼을 한 번 누른 뒤 다시 시도해 주세요.'
            ),
            'action_label': '주소 다시 복사',
        }
    if 'ACCESS_DENIED' in upper:
        return {
            'code': 'access_denied',
            'step': 3,
            'title': '카카오톡 동의 화면에서 취소되었어요',
            'guide': (
                '다시 연결하기를 눌러 ‘카카오톡 메시지 전송’ 항목에 체크한 뒤 [동의하고 계속하기]를 눌러 주세요.'
            ),
            'action_label': '다시 로그인 시도',
        }
    return {
        'code': c or 'KAKAO_ERROR',
        'step': 2,
        'title': '카카오 연결 확인이 필요해요',
        'guide': (
            f'카카오 응답({c or "오류"})이 확인되었어요. 2단계 활성화 ON, Redirect URI 저장, '
            '동의항목(talk_message)을 확인한 뒤 다시 연결해 주세요.'
        ),
        'action_label': '설정 화면 열기',
    }


def _default_post_form(url: str, data: dict[str, str], headers: dict[str, str] | None = None) -> tuple[int, dict]:
    encoded = urlencode(data).encode('utf-8')
    req_headers = {
        'Content-Type': 'application/x-www-form-urlencoded;charset=utf-8',
        **(headers or {}),
    }
    req = Request(url, data=encoded, headers=req_headers, method='POST')
    try:
        with urlopen(req, timeout=10, context=client_tls_context()) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
            parsed = json.loads(raw) if raw else {}
            return resp.status, parsed if isinstance(parsed, dict) else {}
    except HTTPError as exc:
        try:
            raw = exc.read().decode('utf-8', errors='replace') if exc.fp else ''
        finally:
            try:
                exc.close()
            except Exception:
                pass
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {'error': f'HTTP_{exc.code}'}
        return exc.code, payload if isinstance(payload, dict) else {'error': f'HTTP_{exc.code}'}
    except (URLError, http.client.HTTPException, ValueError, TimeoutError, OSError):
        return 503, {'error': 'network_unavailable'}


def _default_open_browser(url: str) -> bool:
    if sys.platform == 'darwin' and Path('/usr/bin/open').is_file():
        try:
            res = subprocess.run(['/usr/bin/open', url], check=False, timeout=5)
            return res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return bool(webbrowser.open(url))


def _default_read_clipboard() -> str:
    pbpaste = shutil.which('pbpaste') or ('/usr/bin/pbpaste' if Path('/usr/bin/pbpaste').is_file() else None)
    if sys.platform == 'darwin' and pbpaste:
        try:
            res = subprocess.run(
                [pbpaste],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                return res.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    raise LedgerError(400, '맥 클립보드에서 키를 읽지 못했어요. 아래 칸에 직접 붙여넣어 주세요.')


def _default_mac_notify(title: str, body: str) -> bool:
    if sys.platform != 'darwin' or not Path('/usr/bin/osascript').is_file():
        return False
    script = (
        'on run argv\n'
        '  display notification (item 2 of argv) with title (item 1 of argv)\n'
        'end run'
    )
    try:
        proc = subprocess.run(
            ['/usr/bin/osascript', '-e', script, _sanitize_alert_text(title, max_len=48), _sanitize_alert_text(body, max_len=120)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=4,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _html_page(title: str, heading: str, body: str, *, ok: bool) -> str:
    accent = '#1565c0' if ok else '#b45309'
    badge = '#e8f1ff' if ok else '#fef3c7'
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>'
        '<style>body{font-family:-apple-system,BlinkMacSystemFont,sans-serif;background:#f7f8fa;color:#111827;'
        'display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:20px;}'
        '.card{max-width:460px;background:#fff;border-radius:18px;padding:24px;border:1px solid #e5e7eb;'
        'box-shadow:0 8px 24px rgba(15,23,42,.08);}'
        f'.pill{{display:inline-block;padding:5px 10px;border-radius:999px;font-size:12px;font-weight:700;background:{badge};color:{accent};}}'
        'h1{font-size:20px;margin:12px 0 8px;}p{font-size:14px;line-height:1.55;color:#374151;margin:0;}</style></head>'
        f'<body><div class="card"><span class="pill">{"연결 성공" if ok else "확인 필요"}</span>'
        f'<h1>{html.escape(heading)}</h1><p>{html.escape(body)}</p></div></body></html>'
    )


class NotificationHub:
    """Manages zero-typing KakaoTalk 'Send to Me' OAuth setup and local Mac/Kakao alert dispatch."""

    def __init__(
        self,
        root: Path,
        *,
        local_port: int = 18874,
        http_post=None,
        browser_opener=None,
        clipboard_reader=None,
        mac_notifier=None,
        allow_mac_clipboard: bool = True,
        allow_host_browser_open: bool = True,
    ):
        self.root = Path(root)
        self.path = self.root / 'kakao_notify.json'
        self.local_port = int(local_port)
        self._post_form = http_post or _default_post_form
        self._open_browser = browser_opener or _default_open_browser
        self._read_clipboard = clipboard_reader or _default_read_clipboard
        self._mac_notify = mac_notifier or _default_mac_notify
        self._allow_mac_clipboard = bool(allow_mac_clipboard)
        self._allow_host_browser_open = bool(allow_host_browser_open)
        self._lock = threading.Lock()
        self._pending_state: str | None = None
        self._pending_expires: float = 0.0
        self._pending_rest_key: str | None = None
        self._auth_gen: int = 0

    @property
    def redirect_uri(self) -> str:
        return f'http://127.0.0.1:{self.local_port}/oauth/kakao'

    def _load_locked(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_locked(self, data: dict) -> None:
        _atomic_write_json_0600(self.path, data)

    def _beginner_steps(self) -> list[dict]:
        return [
            {
                'step': 1,
                'seconds': 15,
                'title': '내 카카오 앱 하나 만들기',
                'guide': '맥에 열린 화면에서 [애플리케이션 추가하기]를 누르고, 이름에 ‘포비’, 회사명에 ‘개인’을 적고 저장하세요.',
                'action': 'open_console',
            },
            {
                'step': 2,
                'seconds': 20,
                'title': '알림 받을 문 열어주기',
                'guide': '왼쪽 [카카오 로그인]에서 활성화 ON → 아래 주소를 [Redirect URI]에 붙여넣고 저장한 뒤, [동의항목]에서 ‘카카오톡 메시지 전송’을 켜주세요.',
                'action': 'copy_redirect',
                'redirect_uri': self.redirect_uri,
            },
            {
                'step': 3,
                'seconds': 10,
                'title': '복사한 키로 원터치 연결',
                'guide': '[앱 키]에서 ‘REST API 키’ 오른쪽 [복사] 버튼을 누른 뒤, 아래 [복사한 키로 연결하기]만 누르면 끝나요.',
                'action': 'start_auth',
            },
        ]

    def _public_status_locked(self, data: dict) -> dict:
        connected = bool(data.get('access_token'))
        alerts = data.get('recent_alerts') if isinstance(data.get('recent_alerts'), list) else []
        return {
            'channel': 'kakao' if connected else 'local',
            'kakao_connected': connected,
            'rest_key_masked': _mask_key(data.get('rest_api_key', '')),
            'redirect_uri': self.redirect_uri,
            'connected_at': data.get('connected_at'),
            'last_test_at': data.get('last_test_at'),
            'last_error': data.get('last_error'),
            'steps': self._beginner_steps(),
            'recent_alerts': [dict(a) for a in alerts[-MAX_RECENT_ALERTS:] if isinstance(a, dict)],
        }

    def status(self) -> dict:
        with self._lock:
            return self._public_status_locked(self._load_locked())

    def open_console(self, body: dict) -> dict:
        if not isinstance(body, dict) or set(body) - {'target'}:
            raise LedgerError(400, '열려는 설정 화면을 확인해 주세요.')
        target = str(body.get('target') or 'apps').strip()
        url = KAKAO_CONSOLE_URLS.get(target)
        if url is None:
            raise LedgerError(400, '지원하지 않는 카카오 설정 경로예요.')
        opened = bool(self._open_browser(url)) if self._allow_host_browser_open else False
        return {'opened': opened, 'url': url, 'redirect_uri': self.redirect_uri}

    def start_auth(self, body: dict) -> dict:
        if not isinstance(body, dict) or set(body) - {'rest_api_key', 'use_mac_clipboard'}:
            raise LedgerError(400, '카카오 연결 요청 항목을 확인해 주세요.')

        if body.get('use_mac_clipboard') is True and not self._allow_mac_clipboard:
            raise LedgerError(403, '개인 프로필에서는 맥 클립보드를 읽을 수 없어요. 키를 직접 입력해 주세요.')

        raw_key = body.get('rest_api_key')
        if raw_key is not None and not isinstance(raw_key, str):
            raise LedgerError(
                400,
                'REST API 키 형식이 맞지 않아요. 카카오 앱 [요약 정보]에서 REST API 키를 다시 복사해 주세요.',
            )
        if isinstance(raw_key, str) and raw_key.strip():
            candidate = raw_key.strip()
        elif body.get('use_mac_clipboard') is True:
            candidate = str(self._read_clipboard() or '').strip()
        else:
            with self._lock:
                candidate = str(self._pending_rest_key or self._load_locked().get('rest_api_key') or '').strip()

        if (
            not candidate
            or not candidate.isascii()
            or not candidate.isprintable()
            or any(ch.isspace() for ch in candidate)
            or not (16 <= len(candidate) <= 64)
        ):
            raise LedgerError(
                400,
                'REST API 키 형식이 맞지 않아요. 카카오 앱 [요약 정보]에서 REST API 키를 다시 복사해 주세요.',
            )

        state = secrets.token_urlsafe(24)
        with self._lock:
            data = self._load_locked()
            # Preserve an active connection's working key until callback completes so a typo cannot break token refresh.
            if not data.get('access_token'):
                data['rest_api_key'] = candidate
            data['last_error'] = None
            self._save_locked(data)
            self._pending_state = state
            self._pending_expires = time.monotonic() + _STATE_TTL_SEC
            self._pending_rest_key = candidate
            self._auth_gen += 1

        query = urlencode({
            'client_id': candidate,
            'redirect_uri': self.redirect_uri,
            'response_type': 'code',
            'scope': 'talk_message',
            'state': state,
        })
        auth_url = f'{KAKAO_AUTH_URL}?{query}'
        if not self._allow_host_browser_open:
            return {
                'started': True,
                'opened': False,
                'auth_url': auth_url,
                'redirect_uri': self.redirect_uri,
                'rest_key_masked': _mask_key(candidate),
            }
        opened = bool(self._open_browser(auth_url))
        return {
            'started': True,
            'opened': opened,
            'redirect_uri': self.redirect_uri,
            'rest_key_masked': _mask_key(candidate),
        }

    def handle_oauth_callback(self, raw_query: str) -> tuple[int, str]:
        qs = parse_qs(raw_query or '', keep_blank_values=False)
        err = (qs.get('error') or [None])[0]
        err_desc = (qs.get('error_description') or [''])[0]
        code = (qs.get('code') or [None])[0]
        state = (qs.get('state') or [''])[0]

        with self._lock:
            expected_state = self._pending_state
            exp = self._pending_expires
            auth_gen = self._auth_gen
            data = self._load_locked()

            if expected_state is None or time.monotonic() > exp or not hmac.compare_digest(state, expected_state):
                return 400, _html_page(
                    '포비 · 요청 만료',
                    '로그인 연결 시간이 지났어요',
                    '보안을 위해 연결 요청이 만료되었거나 일치하지 않습니다. 앱에서 [카톡 연결 시작]을 다시 눌러 주세요.',
                    ok=False,
                )

            self._pending_state = None
            self._pending_expires = 0.0
            pending_key = self._pending_rest_key
            self._pending_rest_key = None

            if err:
                diag = diagnose_kakao_error(str(err), str(err_desc))
                data['last_error'] = diag
                self._save_locked(data)
                return 200, _html_page('포비 · 카카오 설정 안내', diag['title'], diag['guide'], ok=False)

            if not code:
                diag = diagnose_kakao_error('MISSING_CODE')
                data['last_error'] = diag
                self._save_locked(data)
                return 400, _html_page('포비 · 확인 필요', diag['title'], diag['guide'], ok=False)

            rest_key = str(pending_key or data.get('rest_api_key') or '').strip()
            if not rest_key:
                return 400, _html_page('포비 · 키 없음', 'REST API 키가 없어요', '앱에서 REST API 키를 먼저 입력해 주세요.', ok=False)

        status_code, payload = self._post_form(
            KAKAO_TOKEN_URL,
            {
                'grant_type': 'authorization_code',
                'client_id': rest_key,
                'redirect_uri': self.redirect_uri,
                'code': str(code),
            },
        )
        if status_code != 200 or not payload.get('access_token'):
            err_code = str(payload.get('error_code') or payload.get('error') or f'HTTP_{status_code}')
            diag = diagnose_kakao_error(err_code, str(payload.get('error_description') or ''))
            with self._lock:
                if self._auth_gen == auth_gen:
                    cur = self._load_locked()
                    cur['last_error'] = diag
                    self._save_locked(cur)
            return 200, _html_page('포비 · 카카오 설정 안내', diag['title'], diag['guide'], ok=False)

        now_ts = time.time()
        try:
            expires_in = int(payload.get('expires_in') or 21600)
        except (TypeError, ValueError):
            expires_in = 21600
        with self._lock:
            if self._auth_gen != auth_gen:
                return 409, _html_page(
                    '포비 · 연결 취소됨',
                    '새 연결 또는 해제 요청으로 이전 로그인을 반영하지 않았어요',
                    '앱에서 최신 연결 상태를 확인해 주세요.',
                    ok=False,
                )
            cur = self._load_locked()
            cur['rest_api_key'] = rest_key
            cur['access_token'] = str(payload['access_token'])
            if payload.get('refresh_token'):
                cur['refresh_token'] = str(payload['refresh_token'])
            cur['expires_at'] = now_ts + expires_in
            cur['connected_at'] = datetime.now(KST).isoformat()
            cur['last_error'] = None
            self._save_locked(cur)

        welcome_ok = self.send_kakao_memo(
            '🎉 포비 카톡 알림 연결 완료',
            '이제 기차 취소표 포착, 예약 결제기한, 아침 브리핑이 내 카톡으로 바로 도착해요!',
        )
        if not welcome_ok:
            return 200, _html_page(
                '포비 · 카톡 연결 확인',
                '로그인 연결은 되었지만 첫 카톡 메시지 발송을 확인하지 못했어요',
                '동의항목(talk_message)을 확인한 뒤 앱에서 [딩동! 테스트 카톡 보내기]를 한 번 눌러 보세요.',
                ok=False,
            )
        return 200, _html_page(
            '포비 · 카톡 연결 완료',
            '카카오톡 연결이 끝났어요!',
            '지금 카카오톡 ‘나와의 채팅’에 환영 메시지가 도착했어요. 이제 휴대폰 앱으로 돌아가 주세요.',
            ok=True,
        )

    def _ensure_valid_token(self) -> str | None:
        with self._lock:
            data = self._load_locked()
            token = str(data.get('access_token') or '').strip()
            if not token:
                return None
            try:
                expires_at = float(data.get('expires_at') or 0.0)
            except (TypeError, ValueError):
                expires_at = 0.0
            now = time.time()
            if now + 300 < expires_at:
                return token
            refresh_token = str(data.get('refresh_token') or '').strip()
            rest_key = str(data.get('rest_api_key') or '').strip()
            auth_gen = self._auth_gen
            if not refresh_token or not rest_key:
                return token if now < expires_at else None

        status_code, payload = self._post_form(
            KAKAO_TOKEN_URL,
            {
                'grant_type': 'refresh_token',
                'client_id': rest_key,
                'refresh_token': refresh_token,
            },
        )
        if status_code == 200 and payload.get('access_token'):
            new_token = str(payload['access_token'])
            try:
                expires_in = int(payload.get('expires_in') or 21600)
            except (TypeError, ValueError):
                expires_in = 21600
            with self._lock:
                if self._auth_gen != auth_gen:
                    return None
                cur = self._load_locked()
                cur['access_token'] = new_token
                if payload.get('refresh_token'):
                    cur['refresh_token'] = str(payload['refresh_token'])
                cur['expires_at'] = time.time() + expires_in
                cur['last_error'] = None
                self._save_locked(cur)
            return new_token
        err_code = str(payload.get('error_code') or payload.get('error') or f'HTTP_{status_code}')
        diag = diagnose_kakao_error(err_code, str(payload.get('error_description') or ''))
        with self._lock:
            if self._auth_gen == auth_gen:
                cur = self._load_locked()
                cur['last_error'] = diag
                if status_code in (400, 401):
                    cur.pop('access_token', None)
                    cur.pop('refresh_token', None)
                    cur.pop('expires_at', None)
                self._save_locked(cur)
        return token if status_code not in (400, 401) and time.time() < expires_at else None

    def send_kakao_memo(self, title: str, body_text: str, button_title: str = '포비에서 확인') -> bool:
        token = self._ensure_valid_token()
        if not token:
            return False
        with self._lock:
            auth_gen = self._auth_gen

        msg = f'[{_sanitize_alert_text(title, max_len=42)}] {_sanitize_alert_text(body_text, max_len=140)}'
        template = json.dumps({
            'object_type': 'text',
            'text': msg[:200],
            'link': {
                'web_url': f'http://127.0.0.1:{self.local_port}',
                'mobile_web_url': f'http://127.0.0.1:{self.local_port}',
            },
            'button_title': _sanitize_alert_text(button_title, max_len=20) or '확인',
        }, ensure_ascii=False)
        code, payload = self._post_form(
            KAKAO_MEMO_URL,
            {'template_object': template},
            headers={'Authorization': f'Bearer {token}'},
        )
        if code == 200 and payload.get('result_code', 0) == 0:
            return True
        err_code = str(payload.get('code') or payload.get('error_code') or f'HTTP_{code}')
        with self._lock:
            if self._auth_gen == auth_gen:
                cur = self._load_locked()
                cur['last_error'] = diagnose_kakao_error(err_code, str(payload.get('msg') or ''))
                self._save_locked(cur)
        return False

    def send_local_mac_alert(self, title: str, body_text: str) -> bool:
        if not self._allow_host_browser_open and self._mac_notify is _default_mac_notify:
            return False
        return bool(self._mac_notify(_sanitize_alert_text(title, max_len=48), _sanitize_alert_text(body_text, max_len=120)))

    def notify_event(self, title: str, body_text: str, *, preferred_channel: str = 'auto') -> dict:
        safe_title = _sanitize_alert_text(title, max_len=48)
        safe_body = _sanitize_alert_text(body_text, max_len=140)
        kakao_sent = False
        if preferred_channel in ('auto', 'kakao'):
            kakao_sent = self.send_kakao_memo(safe_title, safe_body)
        local_sent = self.send_local_mac_alert(safe_title, safe_body)
        with self._lock:
            data = self._load_locked()
            alerts = data.get('recent_alerts') if isinstance(data.get('recent_alerts'), list) else []
            alerts.append({
                'ts': datetime.now(KST).isoformat(),
                'title': safe_title,
                'body': safe_body,
                'kakao_sent': kakao_sent,
                'local_sent': local_sent,
            })
            data['recent_alerts'] = alerts[-MAX_RECENT_ALERTS:]
            self._save_locked(data)
        return {'kakao_sent': kakao_sent, 'local_sent': local_sent}

    def test_alert(self) -> dict:
        with self._lock:
            connected = bool(self._load_locked().get('access_token'))
            auth_gen = self._auth_gen
        res = self.notify_event(
            '포비 알림 테스트',
            '딩동! 기차 취소표나 예약 확정 요청이 오면 바로 이렇게 알려드릴게요.',
            preferred_channel='kakao' if connected else 'local',
        )
        with self._lock:
            data = self._load_locked()
            if self._auth_gen == auth_gen:
                data['last_test_at'] = datetime.now(KST).isoformat()
                self._save_locked(data)
            status = self._public_status_locked(data)
        return {**res, 'status': status}

    def disconnect(self) -> dict:
        with self._lock:
            self._pending_state = None
            self._pending_expires = 0.0
            self._auth_gen += 1
            self._save_locked({})
            return self._public_status_locked({})

    def run(self, operation: str, body: dict, device: str = 'owner') -> dict:
        if operation == 'status':
            return self.status()
        if operation == 'open-console':
            return self.open_console(body)
        if operation == 'start-auth':
            return self.start_auth(body)
        if operation == 'test':
            if body:
                raise LedgerError(400, '테스트 요청 항목을 확인해 주세요.')
            return self.test_alert()
        if operation == 'disconnect':
            if body:
                raise LedgerError(400, '연결 해제 요청 항목을 확인해 주세요.')
            return self.disconnect()
        raise LedgerError(404, '알림 설정 요청을 찾을 수 없어요.')
