"""Owner-only mobile task service. Public operations are bounded at the ledger."""
import argparse
from collections import deque
from contextlib import ExitStack, contextmanager
import errno
import fcntl
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import signal
import ssl
import sys
import threading
import time
from urllib.parse import urlsplit


import product_web
from reader_http import reader_listener, normalize_reader_origin
from reader_store import ReaderStore
from repurchase import Repurchase
from grocery import Grocery
from event_applications import Applications
from creative_mail import CreativeMail
from dacon_submission import DaconSubmissions
from dining_provider import HeyYumiProvider
from dining_reservations import DiningReservations
from free_chat import validate_free_request
from readiness import collect_readiness
from subscription_chat import SubscriptionChat, plan_errors
from web_session import WebSessionManager
from agent_memory import AgentMemory
from briefing import BriefingManager
from chat_sources import lookup_trains, public_request
from custom_sites import CustomSiteStore
from approval_crypto import load_key
from executors import android_home_proof, execute
from ledger import Ledger, LedgerError
from watch_jobs import WatchManager
from kakao_notify import NotificationHub
from mini_apps import MiniAppManager
from reservation_ledger import ReservationLedger
from calendar_sync import CalendarSyncManager
from delegation_engine import DelegationManager
from eval_runner import run_all_evals
from scenario_3000_eval import run_or_query_eval_3000
from launchd_ops import inspect_host_ops, install_launchd_agent
from mcp_bridge import McpBridge
from model_hub import ModelHub
from receipt_parser import apply_parsed_receipt, parse_receipt_payload
from setup_advisor import build_conversational_setup_guide
from telegram_bot import TelegramOwnerBot


ROOT = Path.home() / 'Library' / 'Application Support' / 'PobiMobile'
LOCAL_PORT = 18874
GEMINI_CONNECT_AT_MAC = ('Google 로그인 창은 맥 화면에 떠요. 맥 앞에서 터미널로 포비 폴더의 '
    '`.venv/bin/python server/service.py gemini-connect`를 실행해 로그인을 마친 뒤, 휴대폰에서 연결 상태를 다시 확인해 주세요.')
MAX_BODY = 4096
TASK_PATH = re.compile(r'/v1/tasks/([a-f0-9-]{32,36})(?:/(cancel|resume|approve|reject|challenge|home-check|report-shop))?')
DEVICE_PATH = re.compile(r'/v1/devices/([a-f0-9-]{32,36})/revoke')
def _is_host_only_path(path: str) -> bool:
    """Mac-host features that a restricted (non-full-access) profile must not reach."""
    if path in (
        '/v1/dacon',
        '/v1/creative',
        '/v1/chat/openclaw',
        '/v1/ops',
        '/v1/hooks',
        '/v1/tasks',
        '/v1/product-searches',
        '/v1/shop-comparisons',
        '/v1/events',
        '/v1/telegram',
        '/v1/assistant',
        '/v1/pair',
        '/v1/devices',
        '/v1/chat/connect',
        '/v1/chat/gemini/connect',
    ):
        return True
    return path.startswith((
        '/v1/dacon/',
        '/v1/creative/',
        '/v1/chat/openclaw/',
        '/v1/ops/',
        '/v1/hooks/',
        '/v1/tasks/',
        '/v1/product-searches/',
        '/v1/shop-comparisons/',
        '/v1/events/',
        '/v1/telegram/',
        '/v1/devices/',
    ))


class PairLimit:
    """Bound the unauthenticated pairing endpoint without retaining IP addresses."""
    def __init__(self):
        self.attempts = deque()
        self.lock = threading.Lock()

    def allow(self):
        with self.lock:
            now = time.monotonic()
            while self.attempts and now - self.attempts[0] >= 60:
                self.attempts.popleft()
            if len(self.attempts) >= 15:
                return False
            self.attempts.append(now)
            return True


def fields(body, allowed, required=()):
    if set(body) - set(allowed) or not set(required) <= set(body):
        raise LedgerError(400, '요청 항목을 확인해 주세요.')


class Handler(BaseHTTPRequestHandler):
    server_version = 'Pobi'
    sys_version = ''

    def log_message(self, fmt, *args):
        # Requests may contain owner-controlled data. Do not write raw HTTP logs.
        return

    def address_string(self):
        if isinstance(self.client_address, tuple) and self.client_address:
            return str(self.client_address[0])
        return 'unix'

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def _single_header(self, name: str) -> str | None:
        values = self.headers.get_all(name, [])
        if len(values) != 1:
            return None
        val = str(values[0]).strip()
        return val if val else None

    def _handle_hooks_route(self, method: str, path: str, *, require_local: bool = False) -> dict:
        if not self.server.full_access:
            raise LedgerError(403, '이 기능은 대표 관리자(owner) 프로필에서만 사용할 수 있어요.')
        auth = self.headers.get('Authorization', '')
        if (
            (require_local and self.server.remote)
            or len(self.headers.get_all('Authorization', [])) != 1
            or not self.server.mcp_bridge.verify_hooks_bearer(auth)
        ):
            raise LedgerError(403, '인바운드 훅 인증 토큰 또는 네트워크 경로를 확인해 주세요.')
        if method != 'POST':
            raise LedgerError(405, '인바운드 훅은 POST 요청만 지원합니다.')
        hook_op = path.removeprefix('/v1/hooks/')
        if hook_op == 'notify':
            return self.server.mcp_bridge.handle_inbound_notify(self.body(limit=4096))
        if hook_op == 'ask':
            return self.server.mcp_bridge.handle_inbound_ask(self.body(limit=8192))
        raise LedgerError(404, '인바운드 훅 경로를 찾을 수 없어요.')

    def reply(self, status, result):
        data = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def reply_html(self, status, html_text):
        data = html_text.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def body(self, limit=MAX_BODY):
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            raise LedgerError(400, '요청 길이를 확인해 주세요.')
        length = self.headers.get('Content-Length', '')
        if not length.isdecimal() or len(length) > max(5, len(str(limit))) or int(length) > limit:
            raise LedgerError(413, '요청이 너무 큽니다.')
        if self.headers.get_content_type() != 'application/json':
            raise LedgerError(415, 'JSON 요청만 지원합니다.')
        try:
            obj = json.loads(self.rfile.read(int(length)))
        except (ValueError, UnicodeError, RecursionError):
            raise LedgerError(400, 'JSON 요청을 읽을 수 없습니다.') from None
        if not isinstance(obj, dict):
            raise LedgerError(400, '요청 형식이 올바르지 않습니다.')
        return obj

    def _authenticate_route(self, method: str, path: str):
        """Return (principal, early_response). Subclasses may swap in another trust model."""
        if path == '/health' and method == 'GET':
            return None, {'service': 'pobi-mobile', 'version': 1}
        db = self.server.ledger
        if path == '/v1/pair' and method == 'POST':
            if not self.server.full_access:
                raise LedgerError(403, '이 기능은 대표 관리자(owner) 프로필에서만 사용할 수 있어요.')
            if not self.server.limiter.allow():
                raise LedgerError(429, '잠시 후 다시 등록해 주세요.')
            data = self.body()
            fields(data, ['code','label','approval_public_key'], ['code','label'])
            key = data.get('approval_public_key')
            if key is not None:
                try:
                    load_key(key)
                except ValueError:
                    raise LedgerError(400, '기기 공개키가 올바르지 않습니다.') from None
            return None, db.pair(data['code'], data['label'], key)
        auth = self.headers.get('Authorization', '')
        if len(self.headers.get_all('Authorization', [])) != 1 or not auth.startswith('Bearer '):
            raise LedgerError(401, '기기를 먼저 등록해 주세요.')
        if path.startswith('/v1/hooks/'):
            return None, self._handle_hooks_route(method, path, require_local=True)
        principal = db.authenticate(auth[7:])
        if not principal:
            raise LedgerError(401, '등록 정보를 확인해 주세요.')
        if principal['role'] == 'discord' and self.server.remote:
            raise LedgerError(403, 'Discord 연결은 맥에서만 사용할 수 있습니다.')
        return principal, None

    def route(self):
        method, path = self.command, self.path
        if self.headers.get('Origin') is not None or urlsplit(path).query:
            raise LedgerError(403, '지원하지 않는 접속 경로입니다.')
        principal, early = self._authenticate_route(method, path)
        if early is not None:
            return early
        db = self.server.ledger
        if not self.server.full_access and _is_host_only_path(path):
            raise LedgerError(403, '이 기능은 대표 관리자(owner) 프로필에서만 사용할 수 있어요.')
        section, _, operation = path.removeprefix('/v1/').partition('/')
        if path.startswith('/v1/dining/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 식당 예약을 열어 주세요.')
            if operation not in ('search', 'inquire', 'status', 'prepare', 'submit', 'history'):
                raise LedgerError(404, '식당 예약 작업을 찾을 수 없어요.')
            if method != 'POST':
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            return self.server.dining.run(operation, self.body(limit=4096), principal['id'])
        if path.startswith('/v1/') and section in ('dacon', 'creative'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 열어 주세요.')
            reads, writes, handler = (
                (('files', 'history'), ('prepare', 'submit'), self.server.dacon)
                if section == 'dacon' else (('list',), ('compose', 'record'), self.server.creative)
            )
            if operation not in (*reads, *writes):
                raise LedgerError(404, '공모전 작업을 찾을 수 없어요.')
            if method != ('GET' if operation in reads else 'POST'):
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            payload = {} if operation in reads else self.body(limit=16384)
            return handler.run(operation, payload, principal['id'])
        if path.startswith('/v1/web-session/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 웹 에이전트를 열어 주세요.')
            get_ops = ('status', 'gate_status', 'progress', 'sites')
            post_ops = ('open', 'observe', 'act', 'steer', 'back_tab', 'close_tab', 'sites_add', 'sites_delete', 'focus', 'clear_cookies')
            if operation not in (*get_ops, *post_ops):
                raise LedgerError(404, '웹 에이전트 요청을 찾을 수 없어요.')
            if method != ('GET' if operation in get_ops else 'POST'):
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            payload = {} if operation in get_ops else self.body(limit=8192)
            return self.server.web_session.run(operation, payload, principal['id'])
        if path == '/v1/notifications' or path.startswith('/v1/notifications/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 알림 설정을 관리해 주세요.')
            if path == '/v1/notifications':
                if method != 'GET':
                    raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
                return self.server.notifications.run('status', {}, principal['id'])
            op = path.removeprefix('/v1/notifications/')
            if op not in ('open-console', 'start-auth', 'test', 'disconnect'):
                raise LedgerError(404, '알림 설정 요청을 찾을 수 없어요.')
            if method != 'POST':
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            return self.server.notifications.run(op, self.body(limit=4096), principal['id'])
        if path == '/v1/mini-apps' or path.startswith('/v1/mini-apps/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 미니앱 보관함을 열어 주세요.')
            if path == '/v1/mini-apps':
                if method != 'GET':
                    raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
                return self.server.mini_apps.run('list', {}, principal['id'])
            op = path.removeprefix('/v1/mini-apps/')
            if op not in ('generate', 'state', 'delete', 'export-template', 'import-template', 'promote-shared'):
                raise LedgerError(404, '미니앱 요청을 찾을 수 없어요.')
            if method != 'POST':
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            return self.server.mini_apps.run(op, self.body(limit=32768), principal['id'])
        if path.startswith('/v1/briefing/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 브리핑을 확인해 주세요.')
            if operation == 'today' and method == 'GET':
                return self.server.briefings.build_today()
            if operation == 'dismiss' and method == 'POST':
                self.body()
                return self.server.briefings.dismiss()
            if operation == 'config' and method == 'POST':
                return self.server.briefings.configure(self.body(limit=2048))
            raise LedgerError(404 if operation not in ('today', 'dismiss', 'config') else 405, '브리핑 요청을 확인할 수 없어요.')
        if path.startswith('/v1/memory/'):
            if principal['role'] == 'discord' and operation == 'prefs' and method == 'GET':
                return {
                    'prefs': self.server.memory.get_prefs(),
                    'next_bus': self.server.memory.next_favorite_bus(),
                }
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 단골 기억을 확인해 주세요.')
            if operation == 'prefs' and method == 'GET':
                return {
                    'prefs': self.server.memory.get_prefs(),
                    'next_bus': self.server.memory.next_favorite_bus(),
                }
            if operation == 'prefs' and method == 'POST':
                updated = self.server.memory.update_prefs(self.body(limit=8192))
                return {'prefs': updated, 'next_bus': self.server.memory.next_favorite_bus()}
            if operation == 'recent' and method == 'GET':
                return {'facts': self.server.memory.recent_facts(limit=10)}
            if operation == 'flush' and method == 'POST':
                data = self.body(limit=4096)
                fields(data, ('prompt', 'answer', 'action'), ('prompt', 'answer'))
                entry = self.server.memory.flush_turn(data['prompt'], data['answer'], data.get('action'))
                return {'flushed': entry is not None, 'entry': entry}
            if operation == 'search' and method == 'POST':
                data = self.body(limit=2048)
                fields(data, ('q', 'limit'), ('q',))
                lim = data.get('limit', 10)
                if type(lim) is not int or not (1 <= lim <= 30):
                    lim = 10
                return {'results': self.server.memory.search_archive(data['q'], limit=lim)}
            if operation == 'dream' and method == 'POST':
                self.body()
                return self.server.memory.dream_consolidate()
            raise LedgerError(404 if operation not in ('prefs', 'recent', 'flush', 'search', 'dream') else 405, '기억 요청을 확인할 수 없어요.')
        if path.startswith('/v1/watches/'):
            if principal['role'] == 'discord' and operation in ('list', 'create', 'check_now'):
                pass
            elif principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 감시 작업을 관리해 주세요.')
            if operation == 'list' and method == 'GET':
                return self.server.watches.run('list', {}, principal['id'])
            if operation in ('create', 'check_now', 'toggle', 'delete') and method == 'POST':
                return self.server.watches.run(operation, self.body(limit=4096), principal['id'])
            raise LedgerError(404 if operation not in ('list', 'create', 'check_now', 'toggle', 'delete') else 405, '감시 요청을 확인할 수 없어요.')
        if path.startswith('/v1/events/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 앱에서 예약과 응모를 확인해 주세요.')
            action = path.removeprefix('/v1/events/')
            expected = {'list': (), 'discover': (), 'prepare': ('id',), 'cancel': ('id',),
                        'authorize': ('id', 'approved', 'fingerprint', 'due_at')}
            if action not in expected:
                raise LedgerError(404, '행사 요청을 찾을 수 없어요.')
            if method != ('GET' if action == 'list' else 'POST'):
                raise LedgerError(405, '지원하지 않는 행사 요청 방식입니다.')
            body = {} if action == 'list' else self.body()
            fields(body, expected[action], expected[action])
            return self.server.applications.run(action, body, principal['id'])
        if path.startswith('/v1/grocery/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 폰에서 우리 집 장보기를 열어 주세요.')
            action = path.removeprefix('/v1/grocery/')
            cursor = re.fullmatch(r'list/([1-9][0-9]{0,18})', action)
            if cursor:
                action = 'list'
            if action not in ('list', 'create', 'quote', 'actual'):
                raise LedgerError(404, '장보기 요청을 찾을 수 없어요.')
            if method != ('GET' if action == 'list' else 'POST'):
                raise LedgerError(405, '지원하지 않는 장보기 요청 방식입니다.')
            body = {} if action == 'list' else self.body(32768 if action == 'create' else MAX_BODY)
            if cursor:
                body['before'] = int(cursor[1])
            grocery_db = self.server.grocery_db_path or db.path.with_name('household-grocery.sqlite')
            return Grocery(grocery_db).run(action, body)
        if path.startswith('/v1/repurchase/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 포비 앱에서 재구매를 열어 주세요.')
            match = re.fullmatch(r'/v1/repurchase/(owner|sample)/(overview|compare|configure|clear|drafts|display-preview|save-draft|reader-link|reader-close)', path)
            if not match:
                raise LedgerError(404, '재구매 요청을 찾을 수 없어요.')
            mode, action = match.groups()
            reading = action in ('overview', 'drafts')
            if method != ('GET' if reading else 'POST'):
                raise LedgerError(405, '지원하지 않는 요청 방식입니다.')
            body = {} if reading else self.body()
            if action in ('save-draft', 'reader-link', 'reader-close'):
                fields(body, ['id'], ['id'])
            elif action == 'display-preview':
                fields(body, ['title','day','first','second'], ['title','day','first','second'])
            elif action == 'compare':
                fields(body, ['key', 'request_id'], ['key'])
            elif action == 'configure':
                fields(body, ['key','action','name','quantity','budget','preferred_store'], ['key','action'])
            elif action == 'clear':
                fields(body, ['store'], ['store'])
            return self.server.repurchase.run(mode, action, body)
        if path.startswith('/v1/chat/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 포비 앱에서 채팅을 열어 주세요.')
            if path.startswith('/v1/chat/hub/'):
                action = path.removeprefix('/v1/chat/hub/')
                if action == 'plan' and method == 'GET':
                    return self.server.model_hub.status(probe_local=True)
                if action == 'free' and method == 'POST':
                    return self.server.model_hub.answer_free(self.body(limit=32768))
                if action == 'agent' and method == 'POST':
                    items = collect_readiness(
                        db.path.parent,
                        chat=self.server.chat,
                        gemini=self.server.gemini,
                        openclaw=self.server.openclaw,
                        include_host_only=self.server.full_access,
                    )
                    return self.server.model_hub.answer_agent(self.body(limit=32768), readiness_items=items)
                if action == 'answer' and method == 'POST':
                    data = self.body()
                    fields(data, ('topic', 'intent', 'journey', 'selection'), ('topic', 'intent'))
                    res = self.server.model_hub.answer_agent(
                        {'prompt': f"{data['topic']} {data['intent']}".strip(), 'confirm_external': True}
                    )
                    return {'answer': res['answer']}
                raise LedgerError(404, 'AI 허브 채팅 요청을 찾을 수 없어요.')
            if path.startswith('/v1/chat/openclaw/'):
                provider_name = 'openclaw'
                action = path.removeprefix('/v1/chat/openclaw/')
                chat = self.server.openclaw
            else:
                gemini = path.startswith('/v1/chat/gemini/')
                provider_name = 'gemini' if gemini else 'chatgpt'
                action = path.removeprefix('/v1/chat/gemini/' if gemini else '/v1/chat/')
                chat = self.server.gemini if gemini else self.server.chat
            if action in ('answer', 'free', 'agent') and method == 'POST':
                self.server.model_hub.assert_legacy_route_allowed(provider_name)
            with plan_errors(provider_name):
                if action == 'plan' and method == 'GET':
                    return chat.status()
                if action == 'answer' and method == 'POST':
                    data = self.body()
                    fields(data, ('topic', 'intent', 'journey', 'selection'), ('topic', 'intent'))
                    if (
                        not self.server.full_access
                        and not getattr(chat, 'enforces_env_key_policy', False)
                        and data.get('topic') == 'rail'
                        and 'journey' in data
                    ):
                        public_request(data, allow_env_keys=False)
                    return {'answer': chat.answer(data)}
                if action == 'free' and method == 'POST':
                    data = self.body(limit=32768)
                    fields(data, ('prompt', 'history', 'confirm_external'), ('prompt', 'confirm_external'))
                    validate_free_request(data)
                    return {'answer': chat.answer_free(data)}
                if action == 'agent' and method == 'POST':
                    data = self.body(limit=32768)
                    fields(data, ('prompt', 'history', 'confirm_external'), ('prompt', 'confirm_external'))
                    items = collect_readiness(
                        db.path.parent,
                        chat=self.server.chat,
                        gemini=self.server.gemini,
                        openclaw=self.server.openclaw,
                        include_host_only=self.server.full_access,
                    )
                    return chat.answer_agent(
                        data,
                        readiness_items=items,
                        memory=self.server.memory,
                        custom_sites=self.server.custom_sites,
                    )
                if action == 'welcome' and provider_name == 'chatgpt' and method == 'POST':
                    fields(self.body(), ())
                    return chat.acknowledge_welcome()
                if action in ('connect', 'disconnect') and method == 'POST':
                    fields(self.body(), ())
                    if action == 'connect' and provider_name == 'gemini' and self.server.remote:
                        # Google login opens a window on the Mac screen; from a phone nobody can finish it.
                        raise LedgerError(409, GEMINI_CONNECT_AT_MAC)
                    return chat.connect() if action == 'connect' else chat.disconnect()
            raise LedgerError(404, '채팅 요청을 찾을 수 없습니다.')
        if path in ('/v1/product-searches', '/v1/product-searches/web') and method == 'POST':
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 앱에서 상품을 검색하세요.')
            web_only = path.endswith('/web')
            required = ['query'] if web_only else ['request_key', 'query']
            data = self.body()
            fields(data, required, required)
            try:
                query = product_web.validate_product_query(data['query'])
            except ValueError as exc:
                raise LedgerError(400, str(exc)) from None
            if web_only:
                return product_web.search_web(query)
            pair = db.create_shop_comparison(principal, data['request_key'], query=query)
            self.server.wake.set()
            return pair
        if path == '/v1/shop-comparisons' and method == 'POST':
            data = self.body()
            fields(data, ['request_key'], ['request_key'])
            comparison = db.create_shop_comparison(principal, data['request_key'])
            self.server.wake.set()
            return comparison
        if path == '/v1/tasks':
            if method == 'GET':
                return {'tasks': db.list_tasks(principal)}
            if method == 'POST':
                data = self.body()
                fields(data, ['request_key','kind','place'], ['request_key','kind'])
                task = db.create(principal, data['request_key'], data['kind'], data.get('place',''))
                self.server.wake.set()
                return task
        item = TASK_PATH.fullmatch(path)
        if item:
            task_id, action = item.groups()
            if not action and method == 'GET':
                return db.get(principal, task_id)
            if not action and method == 'DELETE':
                if principal['role'] != 'mobile':
                    raise LedgerError(403, '등록된 앱에서 처리해 주세요.')
                db.delete(principal, task_id)
                return {'deleted': True}
            if action and method == 'POST':
                data = self.body()
                if action == 'report-shop':
                    fields(data, ['version', 'items'], ['version', 'items'])
                    return db.report_shop(principal, task_id, data['version'], data['items'])
                if action == 'home-check':
                    fields(data, ['version'], ['version'])
                    if principal['role'] != 'mobile':
                        raise LedgerError(403, '등록된 앱에서 확인하세요.')
                    version = data['version']
                    def current():
                        task = db.get(principal, task_id)
                        return (type(version) is int and task['version'] == version and
                                task.get('handoff') == 'android_home_on_target')
                    if not current():
                        raise LedgerError(409, '작업 상태가 바뀌었어요. 새로고침해 주세요.')
                    proof = android_home_proof(task_id, version, current)
                    if not proof:
                        raise LedgerError(409, '지정한 안드로이드에서 포비를 열고 다시 확인하세요.')
                    return {'proof': proof}
                if action == 'challenge':
                    fields(data, ['version'], ['version'])
                    return db.issue_challenge(principal, task_id, data['version'])
                fields(data, ['version','challenge','signature'] if action == 'approve' else ['version'])
                task = db.action(principal, task_id, action, **data)
                self.server.wake.set()
                return task
        if principal['role'] == 'mobile':
            if path == '/v1/rail/trains' and method == 'POST':
                data = self.body()
                trains = lookup_trains(data) if self.server.full_access else lookup_trains(data, allow_env_keys=False)
                return {**data, 'trains': trains}
            if path == '/v1/assistant' and method == 'GET':
                channel = self.server.discord_dm
                return {'url': 'https://discord.com/channels/@me/'+channel if channel else None}
            if method == 'GET' and path == '/v1/devices':
                return {'devices': [d for d in db.devices(principal) if d['role']=='mobile']}
            device = DEVICE_PATH.fullmatch(path)
            if method == 'POST' and device:
                fields(self.body(), [])
                db.revoke(device[1], principal)
                return {'revoked': True}
        if path == '/v1/models' or path.startswith('/v1/models/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 AI 모델 허브를 관리해 주세요.')
            if path == '/v1/models':
                if method != 'GET':
                    raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
                return self.server.model_hub.status(probe_local=True)
            if method != 'POST':
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            op = path.removeprefix('/v1/models/')
            if op == 'config':
                return self.server.model_hub.update_config(self.body(limit=8192))
            if op == 'custom':
                return self.server.model_hub.upsert_custom(self.body(limit=8192))
            if op == 'delete':
                data = self.body(limit=2048)
                fields(data, ('id',), ('id',))
                return self.server.model_hub.delete_custom(data['id'])
            if op == 'test':
                data = self.body(limit=2048)
                fields(data, ('id',), ('id',))
                return self.server.model_hub.test_provider(data['id'])
            raise LedgerError(404, 'AI 모델 허브 요청을 찾을 수 없어요.')
        if path == '/v1/mcp' or path.startswith('/v1/mcp/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 MCP 도구를 관리해 주세요.')
            if path == '/v1/mcp':
                if method != 'GET':
                    raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
                return self.server.mcp_bridge.status(local_port=self.server.local_port)
            if method != 'POST':
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            op = path.removeprefix('/v1/mcp/')
            if op == 'prepare':
                data = self.body(limit=4096)
                fields(data, ('prompt',), ('prompt',))
                return self.server.mcp_bridge.ai_prepare_registration(data['prompt'])
            if op == 'register':
                return self.server.mcp_bridge.register_remote(self.body(limit=8192))
            if op == 'delete':
                data = self.body(limit=2048)
                fields(data, ('id',), ('id',))
                return self.server.mcp_bridge.delete_remote(data['id'])
            if op == 'discover':
                data = self.body(limit=2048)
                fields(data, ('id',), ('id',))
                return self.server.mcp_bridge.discover_tools(data['id'])
            if op == 'stdio-toggle':
                data = self.body(limit=2048)
                fields(data, ('id', 'enabled'), ('id', 'enabled'))
                return self.server.mcp_bridge.toggle_stdio(data['id'], bool(data['enabled']))
            if op == 'approve':
                data = self.body(limit=2048)
                fields(data, ('call_id', 'approved', 'scope'), ('call_id', 'approved'))
                return self.server.mcp_bridge.approve_pending_call(
                    data['call_id'],
                    approved=bool(data['approved']),
                    scope=str(data.get('scope') or 'once'),
                    decided_by=principal['id'],
                )
            if op == 'rule-revoke':
                data = self.body(limit=2048)
                fields(data, ('id',), ('id',))
                return self.server.mcp_bridge.revoke_allow_rule(data['id'], decided_by=principal['id'])
            raise LedgerError(404, 'MCP 요청을 찾을 수 없어요.')
        if path == '/v1/calendar' or path.startswith('/v1/calendar/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 캘린더를 관리해 주세요.')
            if path == '/v1/calendar':
                if method != 'GET':
                    raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
                return self.server.calendar_sync.status()
            if method != 'POST':
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            op = path.removeprefix('/v1/calendar/')
            if op == 'ics':
                return self.server.calendar_sync.configure_ics(self.body(limit=65536))
            if op == 'sync':
                self.body()
                return self.server.calendar_sync.sync_now()
            if op == 'oauth-start':
                return self.server.calendar_sync.start_google_oauth(self.body(limit=4096))
            if op == 'create-event':
                return self.server.calendar_sync.create_event(self.body(limit=4096))
            raise LedgerError(404, '캘린더 요청을 찾을 수 없어요.')
        if path.startswith('/v1/receipts/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 영수증을 정리해 주세요.')
            if method != 'POST':
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            op = path.removeprefix('/v1/receipts/')
            if op == 'parse':
                return parse_receipt_payload(self.body(limit=6_000_000))
            if op == 'apply':
                return apply_parsed_receipt(
                    self.body(limit=32768),
                    mini_apps=self.server.mini_apps,
                    ledger=self.server.reservation_ledger,
                )
            raise LedgerError(404, '영수증 요청을 찾을 수 없어요.')
        if path == '/v1/telegram' or path.startswith('/v1/telegram/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 텔레그램을 설정해 주세요.')
            if path == '/v1/telegram':
                if method != 'GET':
                    raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
                return self.server.telegram_bot.status()
            if path == '/v1/telegram/config' and method == 'POST':
                st = self.server.telegram_bot.configure(self.body(limit=4096))
                if st['enabled'] and st['configured']:
                    self.server.telegram_bot.start()
                else:
                    self.server.telegram_bot.stop()
                return st
            raise LedgerError(404, '텔레그램 요청을 찾을 수 없어요.')
        if path == '/v1/delegations' or path.startswith('/v1/delegations/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 위임 작업을 관리해 주세요.')
            if path == '/v1/delegations':
                if method != 'GET':
                    raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
                return self.server.delegations.status()
            if method != 'POST':
                raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
            op = path.removeprefix('/v1/delegations/')
            if op == 'create':
                return self.server.delegations.create_batch(self.body(limit=16384))
            if op == 'run-due':
                self.body()
                return {'dispatched': self.server.delegations.dispatch_due()}
            if op == 'run-now':
                data = self.body(limit=2048)
                fields(data, ('batch_id',), ('batch_id',))
                return self.server.delegations.run_batch_now(data['batch_id'])
            if op == 'approve':
                data = self.body(limit=2048)
                fields(data, ('batch_id', 'task_id', 'approved'), ('batch_id', 'task_id', 'approved'))
                return self.server.delegations.approve_task(data['batch_id'], data['task_id'], bool(data['approved']))
            if op == 'cancel':
                data = self.body(limit=2048)
                fields(data, ('batch_id',), ('batch_id',))
                return self.server.delegations.cancel_batch(data['batch_id'])
            if op == 'style':
                data = self.body(limit=2048)
                fields(data, ('work_style',), ('work_style',))
                return self.server.delegations.set_work_style(data['work_style'])
            raise LedgerError(404, '위임 요청을 찾을 수 없어요.')
        if path.startswith('/v1/ops/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 시스템 운영 상태를 확인해 주세요.')
            op = path.removeprefix('/v1/ops/')
            if op == 'status' and method == 'GET':
                return {
                    **inspect_host_ops(data_dir=db.path.parent, cert_path=getattr(self.server, 'tls_cert_path', None)),
                    'hooks': self.server.mcp_bridge.get_hooks_status(local_port=self.server.local_port),
                    'browser_idle_timeout_sec': self.server.model_hub.get_idle_timeout_sec(),
                }
            if op == 'advisor' and method == 'POST':
                data = self.body(limit=4096)
                fields(data, ('prompt',), ('prompt',))
                return build_conversational_setup_guide(data['prompt'])
            if op == 'eval' and method == 'POST':
                self.body()
                return run_all_evals()
            if op == 'eval_3000' and method == 'POST':
                data = self.body(limit=4096)
                fields(data, ('run', 'offset', 'limit', 'query', 'category', 'provider'), ())
                raw_offset = data.get('offset', 0)
                raw_limit = data.get('limit', 50)
                if type(raw_offset) is not int or type(raw_limit) is not int:
                    raise LedgerError(400, '페이지 번호와 개수는 정수여야 해요.')
                return run_or_query_eval_3000(
                    db.path.parent,
                    run=data.get('run', True) is True,
                    offset=raw_offset,
                    limit=raw_limit,
                    query=str(data.get('query') or ''),
                    category=str(data.get('category') or ''),
                    provider=str(data.get('provider') or ''),
                )
            raise LedgerError(404, '운영 점검 요청을 찾을 수 없어요.')
        if path == '/v1/readiness' and method == 'GET':
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 앱에서 준비 상태를 확인해 주세요.')
            return {
                'items': collect_readiness(
                    db.path.parent,
                    chat=self.server.chat,
                    gemini=self.server.gemini,
                    openclaw=self.server.openclaw,
                    include_host_only=self.server.full_access,
                )
            }
        raise LedgerError(404, '요청을 찾을 수 없습니다.')

    def dispatch(self):
        try:
            parts = urlsplit(self.path)
            self._preflight()
            client_ip = self.client_address[0] if isinstance(self.client_address, tuple) and self.client_address else ''
            oauth_allowed = self._oauth_allowed(client_ip)
            if (
                self.command == 'GET'
                and oauth_allowed
                and parts.path == '/oauth/kakao'
                and self.headers.get('Origin') is None
            ):
                self._authorize_oauth()
                status, html_text = self.server.notifications.handle_oauth_callback(parts.query)
                self.reply_html(status, html_text)
                return
            if (
                self.command == 'GET'
                and oauth_allowed
                and parts.path == '/oauth/google'
                and self.headers.get('Origin') is None
            ):
                self._authorize_oauth()
                status, html_text = self.server.calendar_sync.handle_oauth_callback(parts.query)
                self.reply_html(status, html_text)
                return
            self.reply(HTTPStatus.OK, self.route())
        except LedgerError as exc:
            err_body = dict(exc.payload) if isinstance(getattr(exc, 'payload', None), dict) else {'error': str(exc)}
            err_body.setdefault('error', str(exc))
            self.reply(exc.status, err_body)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as exc:
            logging.error('Request failed (%s)', type(exc).__name__)
            self.reply(500, {'error':'처리 결과를 확인할 수 없습니다. 다시 조회해 주세요.'})

    do_GET = do_POST = do_DELETE = dispatch

    def _preflight(self) -> None:
        """Check every request must pass before routing. The standalone server has none."""
        return None

    def _oauth_allowed(self, client_ip: str) -> bool:
        return not self.server.remote and client_ip == '127.0.0.1'

    def _authorize_oauth(self) -> None:
        return None

    def do_HEAD(self):
        try:
            self._preflight()
        except LedgerError:
            self.send_response(403)
            self.send_header('Content-Length', '0')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            return
        if self.headers.get('Origin') is not None or urlsplit(self.path).query:
            self.send_response(403)
            self.send_header('Content-Length', '0')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            return
        if self.path == '/health':
            data = json.dumps({'service': 'pobi-mobile', 'version': 1}, ensure_ascii=False, separators=(',', ':')).encode()
            self.send_response(HTTPStatus.OK)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            return
        self.send_response(405)
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()


class _MobileHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that suppresses noisy TLS handshake / disconnect tracebacks."""

    _QUIET_ERRORS = (
        ssl.SSLError,
        ConnectionResetError,
        BrokenPipeError,
        TimeoutError,
        EOFError,
        ConnectionAbortedError,
    )

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, self._QUIET_ERRORS):
            logging.warning('TLS/connection closed (%s)', type(exc).__name__)
            return
        super().handle_error(request, client_address)


def _bind_tls_listener(factory, *, retry_seconds=30.0, interval=2.0, sleep_fn=time.sleep):
    """Retry binding a Tailscale CGNAT IP while macOS VPN utun interface comes up at boot."""
    retryable = {errno.EADDRNOTAVAIL, errno.ENETDOWN}
    if hasattr(errno, 'ENETUNREACH'):
        retryable.add(errno.ENETUNREACH)
    deadline = time.monotonic() + max(0.0, retry_seconds)
    while True:
        try:
            return factory()
        except OSError as exc:
            if exc.errno not in retryable or time.monotonic() >= deadline:
                raise
            logging.warning('Tailscale interface not ready yet (%s), retrying...', exc.errno)
            sleep_fn(interval)


def listener(
    host,
    port,
    db,
    wake,
    remote=False,
    context=None,
    discord_dm=None,
    chat=None,
    gemini=None,
    openclaw=None,
    reader_origin=None,
    web_session=None,
    memory=None,
    watches=None,
    custom_sites=None,
    briefings=None,
    mini_apps=None,
    reservation_ledger=None,
    notifications=None,
    dining=None,
    limiter=None,
    mcp_bridge=None,
    model_hub=None,
    calendar_sync=None,
    telegram_bot=None,
    delegations=None,
    *,
    local_port=None,
    tls_cert_path=None,
    inference_proxy_url: str | None = None,
    full_access: bool = True,
    local_models_only: bool = False,
    server_factory=None,
    web_session_driver=None,
    event_browser=None,
    mini_apps_factory=None,
    grocery_db_path: Path | str | None = None,
):
    """Build the HTTP server and its managers.

    ``full_access=False`` turns off Mac-host features (clipboard, host browser, env keys,
    OpenClaw, Telegram, tasks, ...); such a profile must inject its own ``chat`` and
    ``gemini``. ``server_factory`` / ``web_session_driver`` / ``event_browser`` /
    ``mini_apps_factory`` / ``grocery_db_path`` let an embedding process swap in its own
    transport, Chrome access, mini-app store and grocery file.
    """
    is_owner = bool(full_access)
    if not is_owner and db.path.parent.resolve() == ROOT.resolve():
        raise ValueError('비소유자 프로필은 기본 소유자 데이터 폴더(ROOT)를 사용할 수 없습니다.')
    if not is_owner and (chat is None or gemini is None):
        raise ValueError('a restricted profile must inject its own chat and gemini clients')

    server = server_factory() if server_factory is not None else _MobileHTTPServer((host, port), Handler)
    resolved_local_port = local_port if local_port is not None else (LOCAL_PORT if remote else (port or LOCAL_PORT))
    server.local_port = resolved_local_port
    server.tls_cert_path = Path(tls_cert_path) if tls_cert_path else None
    server.full_access = is_owner
    server.grocery_db_path = Path(grocery_db_path) if grocery_db_path is not None else None
    server.ledger, server.wake, server.remote, server.limiter = db, wake, remote, limiter if limiter is not None else PairLimit()
    gemini_model = os.environ.get('POBI_GEMINI_MODEL') or os.environ.get('POBI_GEMINI_MODEL') or 'gemini-4-hydrogen'
    server.chat = chat if chat is not None else SubscriptionChat(db.path.parent, lock_timeout=60.0)
    server.gemini = gemini if gemini is not None else SubscriptionChat(db.path.parent, 'gemini', model=gemini_model, lock_timeout=60.0)
    if openclaw is not None:
        server.openclaw = openclaw if is_owner else None
    elif is_owner:
        server.openclaw = SubscriptionChat(db.path.parent, 'openclaw', lock_timeout=60.0)
    else:
        server.openclaw = None
    server.memory = memory if memory is not None else AgentMemory(db.path.parent)
    server.custom_sites = custom_sites if custom_sites is not None else CustomSiteStore(db.path.parent)
    server.reservation_ledger = reservation_ledger if reservation_ledger is not None else ReservationLedger(db.path.parent)
    server.notifications = notifications if notifications is not None else NotificationHub(
        db.path.parent,
        local_port=resolved_local_port,
        allow_mac_clipboard=is_owner,
        allow_host_browser_open=is_owner,
    )
    server.mcp_bridge = mcp_bridge if mcp_bridge is not None else McpBridge(
        db.path.parent,
        notifier=server.notifications,
        allow_host_stdio=is_owner,
    )
    server.model_hub = model_hub if model_hub is not None else ModelHub(
        db.path.parent,
        chat=server.chat,
        gemini=server.gemini,
        openclaw=server.openclaw,
        memory=server.memory,
        custom_sites=server.custom_sites,
        mcp_bridge=server.mcp_bridge,
        dotenv_path=None if is_owner else Path(os.devnull),
        allow_env_fallback=is_owner,
        local_only=bool(local_models_only),
        inference_proxy_url=inference_proxy_url,
        allow_openclaw=is_owner,
    )
    server.mcp_bridge._notifier = server.notifications
    server.mcp_bridge._chat_dispatch = lambda p: server.model_hub.answer_agent({'prompt': p, 'confirm_external': True})
    server.calendar_sync = calendar_sync if calendar_sync is not None else CalendarSyncManager(
        db.path.parent,
        ledger=server.reservation_ledger,
        local_port=resolved_local_port,
    )
    server.web_session = web_session if web_session is not None else WebSessionManager(
        db.path.parent / 'WebSessionBrowser',
        driver=web_session_driver,
        chat=server.chat,
        gemini=server.gemini,
        openclaw=server.openclaw,
        model_hub=server.model_hub,
        memory=server.memory,
        custom_sites=server.custom_sites,
        reservation_ledger=server.reservation_ledger,
    )
    if getattr(server.web_session, 'model_hub', None) is None:
        server.web_session.model_hub = server.model_hub
    server.watches = watches if watches is not None else WatchManager(
        db.path.parent,
        memory=server.memory,
        web_session=server.web_session,
        custom_sites=server.custom_sites,
        notifier=server.notifications,
    )
    server.repurchase = Repurchase(db.path.parent, reader_origin=reader_origin)
    if not is_owner:
        server.applications = None
    elif event_browser is not None:
        server.applications = Applications(
            db.path.with_name("event-applications.sqlite"),
            browser=event_browser,
        )
    else:
        server.applications = Applications(db.path.with_name("event-applications.sqlite"))
    server.dining = dining if dining is not None else DiningReservations(
        db.path.parent / "dining",
        provider=None if is_owner else HeyYumiProvider(api_key=''),
    )
    server.briefings = briefings if briefings is not None else BriefingManager(
        db.path.parent,
        memory=server.memory,
        watches=server.watches,
        dining=server.dining,
        applications=server.applications,
        ledger=server.reservation_ledger,
    )
    if telegram_bot is not None:
        server.telegram_bot = telegram_bot if is_owner else None
    elif is_owner:
        server.telegram_bot = TelegramOwnerBot(
            db.path.parent,
            model_hub=server.model_hub,
            briefings=server.briefings,
            watches=server.watches,
        )
    else:
        server.telegram_bot = None
    server.mini_apps = mini_apps if mini_apps is not None else (mini_apps_factory or MiniAppManager)(
        db.path.parent,
        chat=server.chat,
        gemini=server.gemini,
        openclaw=server.openclaw,
        model_hub=server.model_hub,
        memory=server.memory,
        watches=server.watches,
        briefings=server.briefings,
        ledger=server.reservation_ledger,
    )
    if getattr(server.mini_apps, 'model_hub', None) is None:
        server.mini_apps.model_hub = server.model_hub
    server.delegations = delegations if delegations is not None else DelegationManager(
        db.path.parent,
        model_hub=server.model_hub,
        memory=server.memory,
        briefings=server.briefings,
        ledger=server.reservation_ledger,
        mcp_bridge=server.mcp_bridge,
        mini_apps=server.mini_apps,
        watches=server.watches,
        notifier=server.notifications,
    )
    if getattr(server.briefings, 'delegations', None) is None:
        server.briefings.delegations = server.delegations
    server.dacon = DaconSubmissions(db.path.parent / "dacon") if is_owner else None
    server.creative = CreativeMail(db.path.with_name("creative-mail.sqlite")) if is_owner else None
    server.discord_dm = discord_dm if is_owner else None
    if context and server_factory is None:
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    return server


def work_one(db, runner=None):
    # Cancellation revokes the version immediately, but an in-flight device command can still be unwinding.
    with db.path.with_name(db.path.name + '.worker.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return _work_one_locked(db, runner)


def _work_one_locked(db, runner):
    task = db.claim()
    if task is None:
        return False
    try:
        def current():
            return db.is_current(task['id'], task['version'])

        if runner is None and task.get('product_query'):
            def report(stage):
                return db.record_search_progress(task['id'], task['version'], stage)
            state, result, detail = execute(task, is_current=current, report_progress=report)
        else:
            state, result, detail = (runner or execute)(task, is_current=current)
    except Exception as exc:
        logging.error('Executor failed (%s)', type(exc).__name__)
        state, result, detail = 'failed', None, '조회 결과를 확인할 수 없습니다.'
    try:
        db.finish(task['id'], task['version'], state, result=result, detail=detail)
    except LedgerError as error:
        if error.status != 400:
            raise
        db.finish(task['id'], task['version'], 'failed', detail='조회 결과를 확인할 수 없습니다.')
    return True


def work_loop(db, wake, stop):
    while not stop.is_set():
        wake.clear()
        try:
            if work_one(db):
                continue
        except Exception as exc:
            logging.error('Worker failed (%s)', type(exc).__name__)
        wake.wait(1.0)


def event_loop(applications, db, stop):
    def device_active(device):
        return any(d['id'] == device and d['role'] == 'mobile' and not d['revoked'] for d in db.devices())

    while not stop.is_set():
        try:
            if applications.dispatch_one(device_active):
                continue
        except Exception as exc:
            logging.error('Event worker failed (%s)', type(exc).__name__)
        stop.wait(1)


def watch_loop(watches, stop, briefings=None, *, web_session=None, model_hub=None, memory=None, delegations=None):
    while not stop.is_set():
        try:
            watches.dispatch_due()
        except Exception as exc:
            logging.error('Watch worker dispatch failed (%s)', type(exc).__name__)
        if delegations is not None:
            try:
                delegations.dispatch_due()
            except Exception as exc:
                logging.error('Delegation worker dispatch failed (%s)', type(exc).__name__)
        if briefings is not None:
            try:
                briefings.maybe_generate_daily()
            except Exception as exc:
                logging.error('Watch worker briefing failed (%s)', type(exc).__name__)
        if web_session is not None and model_hub is not None:
            try:
                web_session.reap_idle_browser(model_hub.get_idle_timeout_sec())
            except Exception as exc:
                logging.error('Idle browser reaper skipped (%s)', type(exc).__name__)
        if memory is not None:
            try:
                memory.maybe_dream_daily()
            except Exception as exc:
                logging.error('Daily memory consolidation skipped (%s)', type(exc).__name__)
        stop.wait(30)


@contextmanager
def service_lock(root, filename='service.lock'):
    lock_path = Path(root) / filename
    if lock_path.is_symlink():
        raise SystemExit('잠금 파일 경로가 올바르지 않습니다.')
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a') as lock:
        os.chmod(lock_path, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('이 저장소의 포비 서버가 이미 실행 중입니다.') from None
        yield


def serve(args, db):
    wake, stop = threading.Event(), threading.Event()
    no_watch_loop = bool(getattr(args, 'no_watch_loop', False))
    inference_proxy_url = getattr(args, 'inference_proxy_url', None)
    gemini_model = os.environ.get('POBI_GEMINI_MODEL') or os.environ.get('POBI_GEMINI_MODEL') or 'gemini-4-hydrogen'
    chat = SubscriptionChat(args.data, lock_timeout=60.0)
    gemini = SubscriptionChat(args.data, 'gemini', model=gemini_model, lock_timeout=60.0)
    openclaw = SubscriptionChat(args.data, 'openclaw', lock_timeout=60.0)
    memory = AgentMemory(args.data)
    custom_sites = CustomSiteStore(args.data)
    reservation_ledger = ReservationLedger(args.data)
    web_session = WebSessionManager(
        args.data / 'WebSessionBrowser',
        chat=chat,
        gemini=gemini,
        openclaw=openclaw,
        memory=memory,
        custom_sites=custom_sites,
        reservation_ledger=reservation_ledger,
    )
    watches = WatchManager(args.data, memory=memory, web_session=web_session, custom_sites=custom_sites)
    notifications = NotificationHub(args.data, local_port=args.port)
    watches.notifier = notifications
    try:
        reader_origin = normalize_reader_origin(args.reader_origin)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None

    with service_lock(args.data, 'service.lock'), ExitStack() as stack:
        common_kw = {
            'discord_dm': args.dm_channel,
            'chat': chat,
            'gemini': gemini,
            'openclaw': openclaw,
            'reader_origin': reader_origin,
            'web_session': web_session,
            'memory': memory,
            'watches': watches,
            'custom_sites': custom_sites,
            'reservation_ledger': reservation_ledger,
            'notifications': notifications,
            'local_port': args.port,
            'tls_cert_path': args.cert,
            'inference_proxy_url': inference_proxy_url,
        }
        servers = [stack.enter_context(listener('127.0.0.1', args.port, db, wake, **common_kw))]
        if any((args.private_ip, args.cert, args.key)):
            if not all((args.private_ip, args.cert, args.key)):
                raise SystemExit('--private-ip, --cert, --key를 함께 지정해 주세요.')
            address = ipaddress.IPv4Address(args.private_ip)
            ranges = ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10', '127.0.0.0/8']
            if not any(address in ipaddress.ip_network(r) for r in ranges):
                raise SystemExit('등록된 사설망 주소가 필요합니다.')
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(args.cert, args.key)
            tls_srv = _bind_tls_listener(
                lambda: listener(
                    str(address),
                    args.tls_port,
                    db,
                    wake,
                    True,
                    ctx,
                    briefings=servers[0].briefings,
                    mini_apps=servers[0].mini_apps,
                    dining=servers[0].dining,
                    limiter=servers[0].limiter,
                    mcp_bridge=servers[0].mcp_bridge,
                    model_hub=servers[0].model_hub,
                    calendar_sync=servers[0].calendar_sync,
                    telegram_bot=servers[0].telegram_bot,
                    delegations=servers[0].delegations,
                    **common_kw,
                )
            )
            servers.append(stack.enter_context(tls_srv))
        if reader_origin:
            readers = ReaderStore(servers[0].repurchase.reader_database)
            servers.append(stack.enter_context(reader_listener(args.reader_port, readers, reader_origin)))

        db.recover()
        if servers[0].dacon is not None:
            servers[0].dacon.recover()
        servers[0].dining.recover()
        applications = servers[0].applications
        if applications is not None:
            applications.recover()

        bg_threads: list[threading.Thread] = []
        if not no_watch_loop:
            if applications is not None:
                bg_threads.append(threading.Thread(target=event_loop, args=(applications, db, stop)))
            bg_threads.append(threading.Thread(target=work_loop, args=(db, wake, stop)))
            bg_threads.append(
                threading.Thread(
                    target=watch_loop,
                    args=(watches, stop, servers[0].briefings),
                    kwargs={
                        'web_session': web_session,
                        'model_hub': servers[0].model_hub,
                        'memory': memory,
                        'delegations': servers[0].delegations,
                    },
                )
            )
        for server in servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        for t in bg_threads:
            t.start()
        if not no_watch_loop and servers[0].telegram_bot is not None:
            servers[0].telegram_bot.start()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        try:
            print(f'Pobi · 127.0.0.1:{args.port} · 모바일 TLS ' + ('켜짐' if args.private_ip else '꺼짐'), flush=True)
            stop.wait()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            wake.set()
            if servers[0].telegram_bot is not None:
                servers[0].telegram_bot.stop()
            for server in servers:
                server.shutdown()
            for t in bg_threads:
                t.join()


def main():
    parser=argparse.ArgumentParser(description='포비 개인 작업 서비스')
    parser.add_argument('--data',type=Path,default=None)
    actions=parser.add_subparsers(dest='command',required=True)
    run=actions.add_parser('serve')
    run.add_argument('--port',type=int,default=LOCAL_PORT)
    run.add_argument('--dm-channel',help='기존 소유자 전용 Discord DM의 채널 ID')
    run.add_argument('--reader-origin', help='독자용 HTTPS 주소 또는 로컬 시험 주소')
    run.add_argument('--reader-port', type=int, default=18876, help='독자 페이지 전용 루프백 포트')
    run.add_argument('--private-ip')
    run.add_argument('--tls-port',type=int,default=18875)
    run.add_argument('--cert',type=Path)
    run.add_argument('--key',type=Path)
    run.add_argument('--no-watch-loop', action='store_true')
    run.add_argument('--inference-proxy-url', default=None)
    for action in ('chat-connect', 'chat-status', 'chat-disconnect', 'gemini-connect', 'gemini-status', 'gemini-disconnect'):
        actions.add_parser(action)
    actions.add_parser('pair-code')
    actions.add_parser('discord-key')
    actions.add_parser('hooks-token')
    actions.add_parser('devices')
    launchd_cmd = actions.add_parser('install-launchd')
    launchd_cmd.add_argument('--port', type=int, default=LOCAL_PORT)
    launchd_cmd.add_argument('--dry-run', action='store_true')
    revoke=actions.add_parser('revoke')
    revoke.add_argument('device_id')
    args=parser.parse_args()
    if args.data is None:
        args.data = ROOT
    if getattr(args, 'dm_channel', None) and not re.fullmatch(r'[0-9]{5,25}', args.dm_channel):
        parser.error('올바른 DM 채널 ID가 필요합니다.')
    os.umask(0o077)
    args.data.mkdir(parents=True,exist_ok=True,mode=0o700)
    if args.data.stat().st_mode & 0o077 or args.data.stat().st_uid != os.getuid():
        raise SystemExit('본인 소유의 700 권한 데이터 폴더가 필요합니다.')
    if args.command.startswith('gemini-'):
        from gemini_plan import GeminiPlan
        client = GeminiPlan(args.data)
        try:
            action = args.command.removeprefix('gemini-')
            result = {'status': client.status, 'connect': client.connect, 'disconnect': client.disconnect}[action]()
        except LedgerError as exc:
            raise SystemExit(str(exc)) from None
        print('Gemini 구독 연결됨' if result['connected'] else 'Gemini 구독 연결 안 됨')
        dropped = client.last_disconnect()
        if dropped and not result['connected']:
            print(f"마지막 연결 끊김: {dropped.get('at')} · {dropped.get('reason')} · {dropped.get('message')}")
        return
    if args.command.startswith('chat-'):
        # Only the owner at the Mac can use these CLI commands. The phone can
        # separately request the same browser consent through its paired session.
        try:
            with plan_errors():
                from chatgpt_plan import PlanClient
                client = PlanClient(args.data)
                if args.command == 'chat-connect':
                    state = client.connect()
                elif args.command == 'chat-disconnect':
                    state = client.disconnect()
                else:
                    state = client.status()
            print('ChatGPT 구독 연결됨' if state['connected'] else 'ChatGPT 구독 연결 안 됨')
            if state.get('revocationConfirmed') is False:
                print('ChatGPT 설정에서 포비 접근 권한 해제 여부를 확인해 주세요.')
        except LedgerError as exc:
            raise SystemExit(str(exc)) from None
        return
    db=Ledger(str(args.data/'tasks.sqlite'))
    if args.command=='serve':
        serve(args,db)
    elif args.command=='pair-code':
        print(db.issue_pair_code())
    elif args.command=='devices':
        for d in db.devices():
            print(d['id'],d['label'],'해지' if d['revoked'] else '등록됨')
    elif args.command=='revoke':
        db.revoke(args.device_id)
    elif args.command=='discord-key':
        dest=args.data/'discord.key'
        with dest.open('x') as out:
            registration=db.create_device('Discord 소유자 DM',role='discord')
            out.write(registration['token'])
        print(f'Discord 연결 파일 생성 · {dest}')
    elif args.command=='hooks-token':
        print(McpBridge(args.data).reveal_hooks_token_local())
    elif args.command=='install-launchd':
        res = install_launchd_agent(data_dir=args.data, port=args.port, dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__=='__main__':
    main()
