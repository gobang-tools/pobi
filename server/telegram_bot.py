"""Official Telegram Bot API adapter (outbound HTTPS long-polling, locked to single numeric owner_user_id)."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import threading
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from agent_memory import _atomic_write_json_0600
from free_chat import contains_sensitive_text
from ledger import LedgerError
from model_hub import _mask_key, read_openclaw_dotenv
from tls_context import client_tls_context

MAX_REPLY_CHARS = 3500


def _default_tg_call(token: str, method: str, payload: dict | None = None, *, timeout: float = 25.0) -> dict:
    url = f'https://api.telegram.org/bot{token}/{method}'
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    headers = {'Accept': 'application/json'}
    if data is not None:
        headers['Content-Type'] = 'application/json; charset=utf-8'
    req = Request(url, data=data, headers=headers, method='POST' if data is not None else 'GET')
    try:
        with urlopen(req, timeout=timeout, context=client_tls_context()) as resp:
            raw = resp.read(262144).decode('utf-8', errors='replace')
            parsed = json.loads(raw) if raw else {}
            return parsed if isinstance(parsed, dict) else {}
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        logging.warning('Telegram API call %s skipped (%s)', method, type(exc).__name__)
        return {'ok': False, 'error': type(exc).__name__}


def _default_tg_download(token: str, file_path: str) -> bytes:
    url = f'https://api.telegram.org/file/bot{token}/{file_path.lstrip("/")}'
    with urlopen(Request(url, method='GET'), timeout=15, context=client_tls_context()) as resp:
        return resp.read(8 * 1024 * 1024)


class TelegramOwnerBot:
    """Owner-only outbound Telegram adapter (0 inbound open ports; Fail-Closed on non-owner or group chats)."""

    def __init__(
        self,
        root: Path,
        *,
        model_hub=None,
        briefings=None,
        watches=None,
        dotenv_path: Path | None = None,
        api_fn=None,
        download_fn=None,
    ):
        self.root = Path(root)
        self.config_path = self.root / 'telegram_config.json'
        self.model_hub = model_hub
        self.briefings = briefings
        self.watches = watches
        self._dotenv_path = dotenv_path
        self._api_fn = _default_tg_call if api_fn is None else api_fn
        self._download_fn = _default_tg_download if download_fn is None else download_fn
        self._lock = threading.Lock()
        self._offset = 0
        self._dropped_unauthorized = 0
        self._handled_owner = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _load_config_locked(self) -> dict:
        raw = {}
        if self.config_path.is_file():
            try:
                loaded = json.loads(self.config_path.read_text(encoding='utf-8'))
                if isinstance(loaded, dict):
                    raw = loaded
            except (OSError, ValueError):
                raw = {}
        env = read_openclaw_dotenv(self._dotenv_path)
        import os
        token = str(raw.get('bot_token') or os.environ.get('TELEGRAM_BOT_TOKEN') or env.get('TELEGRAM_BOT_TOKEN') or '').strip()
        owner_raw = str(raw.get('owner_user_id') or os.environ.get('TELEGRAM_OWNER_ID') or env.get('TELEGRAM_OWNER_ID') or '').strip()
        owner_id = int(owner_raw) if owner_raw.isascii() and owner_raw.isdecimal() else None
        enabled = bool(raw.get('enabled', bool(token and owner_id)))
        return {
            'enabled': enabled,
            'bot_token': token,
            'owner_user_id': owner_id,
        }

    def status(self) -> dict:
        with self._lock:
            cfg = self._load_config_locked()
            return {
                'enabled': cfg['enabled'],
                'configured': bool(cfg['bot_token'] and cfg['owner_user_id']),
                'masked_token': _mask_key(cfg['bot_token']),
                'owner_user_id': cfg['owner_user_id'],
                'running': bool(self._thread is not None and self._thread.is_alive()),
                'handled_owner': self._handled_owner,
                'dropped_unauthorized': self._dropped_unauthorized,
            }

    def configure(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise LedgerError(400, '텔레그램 설정 형식을 확인해 주세요.')
        if set(body) - {'enabled', 'bot_token', 'owner_user_id'}:
            raise LedgerError(400, '지원하지 않는 텔레그램 설정 항목이 있어요.')
        with self._lock:
            cur = self._load_config_locked()
            if 'bot_token' in body and isinstance(body['bot_token'], str):
                tok = body['bot_token'].strip()
                cur['bot_token'] = tok[:200]
            if 'owner_user_id' in body and body['owner_user_id'] is not None:
                raw_id = str(body['owner_user_id']).strip()
                if not raw_id.isascii() or not raw_id.isdecimal():
                    raise LedgerError(400, '텔레그램 소유자 숫자 ID(owner_user_id)는 숫자로 입력해 주세요.')
                cur['owner_user_id'] = int(raw_id)
            if 'enabled' in body:
                if type(body['enabled']) is not bool:
                    raise LedgerError(400, '활성화 여부는 true/false여야 해요.')
                cur['enabled'] = body['enabled']
            _atomic_write_json_0600(self.config_path, cur)
        return self.status()

    def process_update(self, update: dict) -> dict:
        """Process a single Telegram Update object with strict owner numeric ID + private chat enforcement."""
        with self._lock:
            cfg = self._load_config_locked()
        token = cfg['bot_token']
        owner_id = cfg['owner_user_id']
        if not cfg['enabled'] or not token or not owner_id:
            return {'handled': False, 'reason': 'not_configured'}
        if not isinstance(update, dict):
            return {'handled': False, 'reason': 'invalid_update'}

        uid = update.get('update_id')
        if type(uid) is int and uid >= self._offset:
            self._offset = uid + 1

        msg = update.get('message')
        if not isinstance(msg, dict):
            return {'handled': False, 'reason': 'no_message'}
        chat = msg.get('chat') or {}
        sender = msg.get('from') or {}
        chat_type = str(chat.get('type') or '')
        sender_id = sender.get('id')
        chat_id = chat.get('id')

        if chat_type != 'private' or type(sender_id) is not int or sender_id != owner_id or type(chat_id) is not int:
            with self._lock:
                self._dropped_unauthorized += 1
            return {'handled': False, 'reason': 'unauthorized_or_group_dropped'}

        text = str(msg.get('text') or '').strip()
        voice = msg.get('voice')
        transcript_prefix = ''
        if not text and isinstance(voice, dict) and voice.get('file_id'):
            if self.model_hub is None:
                self._send_text(token, chat_id, '음성 전사를 처리할 모델 허브가 아직 준비되지 않았어요.')
                return {'handled': True, 'reply': 'no_hub'}
            finfo = self._api_fn(token, 'getFile', {'file_id': str(voice['file_id'])})
            fpath = ((finfo.get('result') or {}).get('file_path')) if finfo.get('ok') else None
            if not fpath:
                self._send_text(token, chat_id, '텔레그램 음성 파일을 가져오지 못했어요.')
                return {'handled': True, 'reply': 'voice_fetch_failed'}
            try:
                audio_bytes = self._download_fn(token, str(fpath))
                text = self.model_hub.transcribe_audio(audio_bytes)
                transcript_prefix = f'[음성 인식] {text}\n\n'
            except LedgerError as exc:
                self._send_text(token, chat_id, str(exc))
                return {'handled': True, 'reply': str(exc)}

        if not text:
            return {'handled': False, 'reason': 'empty_text'}

        if contains_sensitive_text(text):
            reply = '금융·비밀번호·개인정보가 포함된 내용은 안전상 텔레그램으로 처리하지 않고 차단했어요.'
            self._send_text(token, chat_id, reply)
            return {'handled': True, 'reply': reply}

        reply = self._route_owner_command(text)
        full_reply = f'{transcript_prefix}{reply}'.strip()[:MAX_REPLY_CHARS]
        self._send_text(token, chat_id, full_reply)
        with self._lock:
            self._handled_owner += 1
        return {'handled': True, 'reply': full_reply}

    def _route_owner_command(self, text: str) -> str:
        cmd = text.split()[0].lower()
        if cmd == '/start' or cmd == '/help':
            return (
                '안녕하세요, 포비 텔레그램 봇이에요.\n'
                '• /status : 연결된 모델과 상태 확인\n'
                '• /briefing : 오늘 아침 일정·충돌 브리핑\n'
                '• /watches : 빈자리·루틴 감시 목록\n'
                '그 밖의 일반 질문이나 일정 요청은 바로 문장으로 보내주세요.'
            )
        if cmd == '/status':
            st = self.model_hub.status() if self.model_hub else {}
            lock_txt = 'ON(무과금 보호)' if st.get('zero_cost_lock') else 'OFF'
            return f"모델 허브: {st.get('active_mode', 'chain')} · 무과금 잠금={lock_txt}"
        if cmd == '/briefing':
            if self.briefings is None:
                return '브리핑 모듈이 아직 연결되지 않았어요.'
            dig = self.briefings.build_today()
            return '\n'.join(dig.get('lines') or ['오늘 브리핑 항목이 없어요.'])
        if cmd == '/watches':
            if self.watches is None:
                return '감시 목록 모듈이 연결되지 않았어요.'
            rows = self.watches.list_watches()
            if not rows:
                return '등록된 감시 작업이 아직 없어요.'
            return '\n'.join(f"• [{r.get('state')}] {r.get('site')} · {r.get('goal') or r.get('query') or r.get('id')}" for r in rows[:8])

        if self.model_hub is None:
            return 'AI 모델 허브가 아직 준비되지 않았어요.'
        try:
            res = self.model_hub.answer_agent({'prompt': text, 'confirm_external': True})
            return str(res.get('answer') or '응답을 받지 못했어요.')
        except LedgerError as exc:
            return str(exc)

    def _send_text(self, token: str, chat_id: int, text: str) -> None:
        self._api_fn(token, 'sendMessage', {'chat_id': chat_id, 'text': text[:MAX_REPLY_CHARS]})

    def start(self) -> bool:
        st = self.status()
        if not st['enabled'] or not st['configured']:
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name='telegram-owner-bot')
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                cfg = self._load_config_locked()
            if not cfg['enabled'] or not cfg['bot_token'] or not cfg['owner_user_id']:
                self._stop.wait(5.0)
                continue
            resp = self._api_fn(
                cfg['bot_token'],
                'getUpdates',
                {'offset': self._offset, 'timeout': 20, 'allowed_updates': ['message']},
                timeout=25.0,
            )
            if resp.get('ok') and isinstance(resp.get('result'), list):
                for upd in resp['result']:
                    if self._stop.is_set():
                        break
                    self.process_update(upd)
            else:
                self._stop.wait(3.0)
