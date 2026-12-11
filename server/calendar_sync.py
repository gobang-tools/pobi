"""Google Calendar PKCE OAuth + zero-console .ics feed parser & ReservationLedger conflict sync."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import html
import ipaddress
import json
from pathlib import Path
import re
import secrets
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from agent_memory import KST, _atomic_write_json_0600, _clean_safe_str
from custom_sites import verify_host_global_ips
from free_chat import contains_sensitive_text
from ledger import LedgerError
from model_hub import _mask_key
from reservation_ledger import parse_kst_iso
from tls_context import client_tls_context

GOOGLE_AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN_URL = 'https://oauth2.googleapis.com/token'
GOOGLE_CAL_LIST_URL = 'https://www.googleapis.com/calendar/v3/calendars/primary/events'
_STATE_TTL_SEC = 600


def parse_ics_events(ics_text: str, *, now: datetime | None = None, horizon_days: int = 14) -> list[dict]:
    """Parse standard VEVENT blocks into safe schedule slot dicts without external libraries."""
    if not isinstance(ics_text, str) or 'BEGIN:VEVENT' not in ics_text:
        return []
    # Unfold RFC 5545 folded lines (CRLF/LF followed by space or tab).
    unfolded = re.sub(r'\r?\n[ \t]', '', ics_text)
    ref = (now or datetime.now(KST)).astimezone(KST)
    win_low = ref - timedelta(hours=2)
    win_high = ref + timedelta(days=horizon_days)

    events: list[dict] = []
    blocks = unfolded.split('BEGIN:VEVENT')[1:]
    for idx, block in enumerate(blocks[:200]):
        end_pos = block.find('END:VEVENT')
        body = block[:end_pos] if end_pos >= 0 else block
        uid = f'ics_{idx}'
        summary = '캘린더 일정'
        location = ''
        start_dt: datetime | None = None
        end_dt: datetime | None = None

        for raw_line in body.splitlines():
            line = raw_line.strip()
            if ':' not in line:
                continue
            prop, val = line.split(':', 1)
            prop_name = prop.split(';', 1)[0].upper()
            val = val.replace('\\,', ',').replace('\\n', ' ').strip()
            if prop_name == 'UID' and val:
                uid = re.sub(r'[^A-Za-z0-9_.-]', '_', val)[:48]
            elif prop_name == 'SUMMARY' and val:
                summary = val[:64]
            elif prop_name == 'LOCATION' and val:
                location = val[:48]
            elif prop_name == 'DTSTART':
                start_dt = _parse_ics_dt(prop, val)
            elif prop_name == 'DTEND':
                end_dt = _parse_ics_dt(prop, val)

        if start_dt is None or not (win_low <= start_dt <= win_high):
            continue
        if contains_sensitive_text(summary):
            summary = '비공개 캘린더 일정'
        if contains_sensitive_text(location):
            location = ''
        events.append({
            'id': f'ics:{uid}',
            'kind': 'ics',
            'title': summary,
            'start_at': start_dt.isoformat(),
            'end_at': end_dt.isoformat() if end_dt is not None else None,
            'location_query': location,
            'status': 'confirmed',
        })
    return events


def _parse_ics_dt(prop: str, val: str) -> datetime | None:
    clean = val.strip()
    if re.fullmatch(r'\d{8}', clean):
        try:
            dt = datetime.strptime(clean, '%Y%m%d')
            return dt.replace(hour=9, minute=0, tzinfo=KST)
        except ValueError:
            return None
    if re.fullmatch(r'\d{8}T\d{6}Z', clean):
        try:
            dt = datetime.strptime(clean, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            return dt.astimezone(KST)
        except ValueError:
            return None
    if re.fullmatch(r'\d{8}T\d{6}', clean):
        try:
            dt = datetime.strptime(clean, '%Y%m%dT%H%M%S')
            return dt.replace(tzinfo=KST)
        except ValueError:
            return None
    return None


class CalendarSyncManager:
    """Syncs .ics feeds and Google Calendar PKCE OAuth events into ReservationLedger for ±2h conflict checks."""

    def __init__(
        self,
        root: Path,
        *,
        ledger=None,
        local_port: int = 18874,
        http_fn=None,
        resolver=None,
    ):
        self.root = Path(root)
        self.path = self.root / 'calendar_sync.json'
        self.ledger = ledger
        self.local_port = int(local_port)
        self._http_fn = http_fn
        self._resolver = resolver
        self._lock = threading.Lock()
        self._pending_oauth: dict[str, dict] = {}

    def _load_locked(self) -> dict:
        if not self.path.is_file():
            return {'ics_url': '', 'google_client_id': '', 'google_tokens': {}, 'last_sync_at': None, 'last_count': 0}
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_locked(self, data: dict) -> None:
        _atomic_write_json_0600(self.path, data)

    def _default_fetch_text(self, url: str) -> str:
        with urlopen(Request(url, method='GET'), timeout=10, context=client_tls_context()) as resp:
            return resp.read(524288).decode('utf-8', errors='replace')

    def _http_call(self, method: str, url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, str]:
        if self._http_fn is not None:
            raw = self._http_fn(method, url, data=data, headers=headers or {})
            if isinstance(raw, tuple) and len(raw) == 2:
                return int(raw[0]), str(raw[1])
            return 200, str(raw)
        req = Request(url, data=data, headers=headers or {}, method=method)
        try:
            with urlopen(req, timeout=10, context=client_tls_context()) as resp:
                return resp.status, resp.read(262144).decode('utf-8', errors='replace')
        except HTTPError as exc:
            try:
                body = exc.read(8192).decode('utf-8', errors='replace') if exc.fp else ''
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            return exc.code, body

    def _refresh_google_token_if_needed(self, *, force: bool = False) -> str | None:
        with self._lock:
            st = self._load_locked()
        toks = st.get('google_tokens') if isinstance(st.get('google_tokens'), dict) else {}
        access = str(toks.get('access_token') or '').strip()
        refresh = str(toks.get('refresh_token') or '').strip()
        exp_raw = str(toks.get('expires_at') or '').strip()

        if access and not force:
            if not exp_raw:
                return access
            parsed_exp = parse_kst_iso(exp_raw)
            if parsed_exp is not None and parsed_exp > datetime.now(KST) + timedelta(seconds=60):
                return access

        cid = str(st.get('google_client_id') or '').strip()
        if not refresh or not cid:
            return access or None

        params = {
            'client_id': cid,
            'refresh_token': refresh,
            'grant_type': 'refresh_token',
        }
        csec = str(st.get('google_client_secret') or '').strip()
        if csec:
            params['client_secret'] = csec
        status, raw = self._http_call(
            'POST',
            GOOGLE_TOKEN_URL,
            data=urlencode(params).encode('utf-8'),
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
        )
        if status != 200:
            return access or None
        try:
            fresh = json.loads(raw)
        except ValueError:
            return access or None
        if not isinstance(fresh, dict) or not fresh.get('access_token'):
            return access or None

        expires_in = fresh.get('expires_in', 3600)
        try:
            ttl = max(60, int(expires_in))
        except (TypeError, ValueError):
            ttl = 3600
        with self._lock:
            cur = self._load_locked()
            cur_toks = dict(cur.get('google_tokens') or {})
            cur_toks.update(fresh)
            cur_toks['refresh_token'] = str(fresh.get('refresh_token') or refresh)
            cur_toks['expires_at'] = (datetime.now(KST) + timedelta(seconds=ttl)).isoformat()
            cur['google_tokens'] = cur_toks
            self._save_locked(cur)
            return str(cur_toks['access_token'])

    def status(self) -> dict:
        with self._lock:
            st = self._load_locked()
        ics_url = str(st.get('ics_url') or '')
        toks = st.get('google_tokens') if isinstance(st.get('google_tokens'), dict) else {}
        return {
            'ics_configured': bool(ics_url),
            'masked_ics_url': _mask_key(ics_url),
            'google_oauth_configured': bool(st.get('google_client_id')),
            'google_connected': bool(toks.get('access_token')),
            'redirect_uri': f'http://127.0.0.1:{self.local_port}/oauth/google',
            'last_sync_at': st.get('last_sync_at'),
            'last_count': int(st.get('last_count') or 0),
        }

    def configure_ics(self, body: dict) -> dict:
        if not isinstance(body, dict) or not set(body) <= {'ics_url', 'ics_text'}:
            raise LedgerError(400, '.ics 주소(ics_url) 또는 내용(ics_text)을 확인해 주세요.')
        synced_events: list[dict] = []
        if isinstance(body.get('ics_url'), str) and body['ics_url'].strip():
            url = body['ics_url'].strip()
            parts = urlsplit(url)
            if parts.scheme.lower() != 'https' or not parts.hostname:
                raise LedgerError(400, '보안상 https:// 캘린더 주소만 연결할 수 있어요.')
            verify_host_global_ips(parts.hostname, resolver=self._resolver)
            with self._lock:
                st = self._load_locked()
                st['ics_url'] = url
                self._save_locked(st)
            raw_ics = (self._http_fn('GET', url) if self._http_fn else self._default_fetch_text(url))
            synced_events = parse_ics_events(raw_ics)
        elif isinstance(body.get('ics_text'), str) and body['ics_text'].strip():
            synced_events = parse_ics_events(body['ics_text'])
        else:
            raise LedgerError(400, '.ics 주소나 일정을 입력해 주세요.')

        applied = self._merge_slots(synced_events)
        with self._lock:
            st = self._load_locked()
            st['last_sync_at'] = datetime.now(KST).isoformat()
            st['last_count'] = applied
            self._save_locked(st)
        return {'synced': applied, 'status': self.status()}

    def _merge_slots(self, slots: list[dict]) -> int:
        if self.ledger is None:
            return 0
        count = 0
        for ev in slots[:25]:
            try:
                self.ledger.upsert_slot(
                    slot_id=ev['id'],
                    kind=ev['kind'],
                    title=ev['title'],
                    start_at=ev['start_at'],
                    end_at=ev.get('end_at'),
                    location_query=ev.get('location_query') or '',
                    status='confirmed',
                )
                count += 1
            except LedgerError:
                continue
        return count

    def sync_now(self) -> dict:
        with self._lock:
            st = self._load_locked()
        slots: list[dict] = []
        ics_url = str(st.get('ics_url') or '').strip()
        if ics_url:
            raw_ics = (self._http_fn('GET', ics_url) if self._http_fn else self._default_fetch_text(ics_url))
            if isinstance(raw_ics, tuple):
                raw_ics = raw_ics[1]
            slots.extend(parse_ics_events(str(raw_ics)))
        tok = self._refresh_google_token_if_needed()
        if tok:
            now_iso = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
            url = f'{GOOGLE_CAL_LIST_URL}?singleEvents=true&maxResults=20&timeMin={now_iso}'
            try:
                status, raw = self._http_call('GET', url, headers={'Authorization': f'Bearer {tok}'})
                if status == 401:
                    refreshed = self._refresh_google_token_if_needed(force=True)
                    if refreshed:
                        status, raw = self._http_call('GET', url, headers={'Authorization': f'Bearer {refreshed}'})
                payload = json.loads(raw) if status == 200 else {}
                for item in (payload.get('items') or [])[:20]:
                    if not isinstance(item, dict):
                        continue
                    s_raw = (item.get('start') or {}).get('dateTime') or (item.get('start') or {}).get('date')
                    if not s_raw:
                        continue
                    title = str(item.get('summary') or '구글 캘린더 일정')[:64]
                    if contains_sensitive_text(title):
                        title = '비공개 구글 일정'
                    slots.append({
                        'id': f"gcal:{str(item.get('id') or '')[:48]}",
                        'kind': 'gcal',
                        'title': title,
                        'start_at': f'{s_raw}T09:00:00+09:00' if len(s_raw) == 10 else s_raw,
                        'location_query': '' if contains_sensitive_text(str(item.get('location') or '')) else str(item.get('location') or '')[:48],
                        'status': 'confirmed',
                    })
            except Exception:
                pass
        applied = self._merge_slots(slots)
        with self._lock:
            st = self._load_locked()
            st['last_sync_at'] = datetime.now(KST).isoformat()
            st['last_count'] = applied
            self._save_locked(st)
        return {'synced': applied, 'status': self.status()}

    def start_google_oauth(self, body: dict) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get('client_id'), str) or not body['client_id'].strip():
            raise LedgerError(400, 'Google OAuth client_id를 입력해 주세요.')
        cid = body['client_id'].strip()[:160]
        csec = str(body.get('client_secret') or '').strip()[:160]
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
        state = secrets.token_urlsafe(24)
        redirect_uri = f'http://127.0.0.1:{self.local_port}/oauth/google'
        with self._lock:
            st = self._load_locked()
            st['google_client_id'] = cid
            if csec:
                st['google_client_secret'] = csec
            self._save_locked(st)
            self._pending_oauth[state] = {
                'verifier': verifier,
                'client_id': cid,
                'client_secret': csec or str(st.get('google_client_secret') or ''),
                'redirect_uri': redirect_uri,
                'expires_at': datetime.now(KST) + timedelta(seconds=_STATE_TTL_SEC),
            }
        auth_url = f'{GOOGLE_AUTH_URL}?' + urlencode({
            'client_id': cid,
            'redirect_uri': redirect_uri,
            'response_type': 'code',
            'scope': 'https://www.googleapis.com/auth/calendar.readonly https://www.googleapis.com/auth/calendar.events',
            'code_challenge': challenge,
            'code_challenge_method': 'S256',
            'access_type': 'offline',
            'prompt': 'consent',
            'state': state,
        })
        return {'auth_url': auth_url, 'redirect_uri': redirect_uri, 'state': state}

    def handle_oauth_callback(self, query_str: str) -> tuple[int, str]:
        qs = parse_qs(query_str or '')
        err = (qs.get('error') or [''])[0]
        if err:
            return 400, f'<html><body><h3>Google 캘린더 연결 취소 ({html.escape(err)})</h3></body></html>'
        code = (qs.get('code') or [''])[0]
        state = (qs.get('state') or [''])[0]
        if not code or not state:
            return 400, '<html><body><h3>잘못된 OAuth 요청입니다.</h3></body></html>'
        with self._lock:
            entry = self._pending_oauth.pop(state, None)
        if not entry or datetime.now(KST) > entry['expires_at']:
            return 400, '<html><body><h3>인증 세션이 만료되었습니다. 다시 시도해 주세요.</h3></body></html>'

        params = {
            'client_id': entry['client_id'],
            'code': code,
            'code_verifier': entry['verifier'],
            'redirect_uri': entry['redirect_uri'],
            'grant_type': 'authorization_code',
        }
        if entry.get('client_secret'):
            params['client_secret'] = entry['client_secret']
        try:
            status, raw = self._http_call(
                'POST',
                GOOGLE_TOKEN_URL,
                data=urlencode(params).encode('utf-8'),
                headers={'Content-Type': 'application/x-www-form-urlencoded'},
            )
            if status != 200:
                return 502, '<html><body><h3>토큰 발급에 실패했습니다.</h3></body></html>'
            tokens = json.loads(raw)
        except Exception:
            return 502, '<html><body><h3>토큰 발급에 실패했습니다.</h3></body></html>'

        with self._lock:
            st = self._load_locked()
            prev = st.get('google_tokens') if isinstance(st.get('google_tokens'), dict) else {}
            merged = dict(tokens) if isinstance(tokens, dict) else {}
            if prev.get('refresh_token') and not merged.get('refresh_token'):
                merged['refresh_token'] = prev['refresh_token']
            try:
                ttl = max(60, int(merged.get('expires_in', 3600)))
            except (TypeError, ValueError):
                ttl = 3600
            merged['expires_at'] = (datetime.now(KST) + timedelta(seconds=ttl)).isoformat()
            st['google_tokens'] = merged
            self._save_locked(st)
        return 200, '<html><body><h3>Google 캘린더가 연결되었습니다. 앱으로 돌아가 주세요.</h3></body></html>'

    def create_event(self, body: dict) -> dict:
        if not isinstance(body, dict) or body.get('approved') is not True:
            raise LedgerError(403, '새 캘린더 일정 등록은 사용자 승인(approved: true)이 필요해요.')
        title = _clean_safe_str(body.get('title') or '', max_len=64, field='일정 제목')
        start_raw = str(body.get('start_at') or '').strip()
        parsed_start = parse_kst_iso(start_raw)
        if parsed_start is None:
            raise LedgerError(400, '일정 시작 시각 형식을 확인해 주세요.')
        end_raw = str(body.get('end_at') or '').strip()
        parsed_end = parse_kst_iso(end_raw) if end_raw else (parsed_start + timedelta(hours=1))
        if parsed_end is None:
            parsed_end = parsed_start + timedelta(hours=1)
        raw_loc = str(body.get('location_query') or '')
        clean_loc = '' if contains_sensitive_text(raw_loc) else _clean_safe_str(raw_loc, max_len=60, field='장소') if raw_loc.strip() else ''

        if self.ledger is None:
            raise LedgerError(503, '일정 원장이 준비되지 않았어요.')

        slot_id = f'gcal_local:{secrets.token_hex(6)}'
        remote_synced = False
        tok = self._refresh_google_token_if_needed()
        if tok:
            ev_payload = {
                'summary': title,
                'start': {'dateTime': parsed_start.isoformat()},
                'end': {'dateTime': parsed_end.isoformat()},
            }
            if clean_loc:
                ev_payload['location'] = clean_loc
            ev_bytes = json.dumps(ev_payload, ensure_ascii=False).encode('utf-8')
            status, raw = self._http_call(
                'POST',
                GOOGLE_CAL_LIST_URL,
                data=ev_bytes,
                headers={'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'},
            )
            if status == 401:
                refreshed = self._refresh_google_token_if_needed(force=True)
                if refreshed:
                    status, raw = self._http_call(
                        'POST',
                        GOOGLE_CAL_LIST_URL,
                        data=ev_bytes,
                        headers={'Authorization': f'Bearer {refreshed}', 'Content-Type': 'application/json'},
                    )
            if 200 <= status < 300:
                try:
                    created = json.loads(raw)
                    remote_id = str(created.get('id') or '').strip()
                    if remote_id:
                        slot_id = f'gcal:{remote_id[:48]}'
                    remote_synced = True
                except ValueError:
                    remote_synced = True
            elif status >= 400:
                raise LedgerError(502, f'Google 캘린더 일정 등록에 실패했어요 (HTTP {status}).')

        entry = self.ledger.upsert_slot(
            slot_id=slot_id,
            kind='gcal',
            title=title,
            start_at=parsed_start.isoformat(),
            end_at=parsed_end.isoformat(),
            location_query=clean_loc,
            status='confirmed',
        )
        return {'created': True, 'remote_synced': remote_synced, 'slot': entry}
