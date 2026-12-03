"""Owner-only mobile task service. Public operations are bounded at the ledger."""
import argparse
from collections import deque
from contextlib import ExitStack, contextmanager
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
from dining_reservations import DiningReservations
from free_chat import validate_free_request
from readiness import collect_readiness
from subscription_chat import SubscriptionChat, plan_errors
from web_session import WebSessionManager
from agent_memory import AgentMemory
from briefing import BriefingManager
from chat_sources import lookup_trains
from custom_sites import CustomSiteStore
from approval_crypto import load_key
from executors import android_home_proof, execute
from ledger import Ledger, LedgerError
from watch_jobs import WatchManager
from mini_apps import MiniAppManager
from reservation_ledger import ReservationLedger


ROOT = Path.home() / 'Library' / 'Application Support' / 'PobiMobile'
LOCAL_PORT = 18874
MAX_BODY = 4096
TASK_PATH = re.compile(r'/v1/tasks/([a-f0-9-]{32,36})(?:/(cancel|resume|approve|reject|challenge|home-check|report-shop))?')
DEVICE_PATH = re.compile(r'/v1/devices/([a-f0-9-]{32,36})/revoke')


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

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def reply(self, status, result):
        data = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def body(self, limit=MAX_BODY):
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            raise LedgerError(400, '요청 길이를 확인해 주세요.')
        length = self.headers.get('Content-Length', '')
        if not length.isdecimal() or len(length) > 5 or int(length) > limit:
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

    def route(self):
        method, path = self.command, self.path
        if self.headers.get('Origin') is not None or urlsplit(path).query:
            raise LedgerError(403, '지원하지 않는 접속 경로입니다.')
        if path == '/health' and method == 'GET':
            return {'service': 'pobi-mobile', 'version': 1}
        db = self.server.ledger
        if path == '/v1/pair' and method == 'POST':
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
            return db.pair(data['code'], data['label'], key)
        auth = self.headers.get('Authorization', '')
        if len(self.headers.get_all('Authorization', [])) != 1 or not auth.startswith('Bearer '):
            raise LedgerError(401, '기기를 먼저 등록해 주세요.')
        principal = db.authenticate(auth[7:])
        if not principal:
            raise LedgerError(401, '등록 정보를 확인해 주세요.')
        if principal['role'] == 'discord' and self.server.remote:
            raise LedgerError(403, 'Discord 연결은 맥에서만 사용할 수 있습니다.')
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
        if path == '/v1/mini-apps' or path.startswith('/v1/mini-apps/'):
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 개인 기기에서 미니앱 보관함을 열어 주세요.')
            if path == '/v1/mini-apps':
                if method != 'GET':
                    raise LedgerError(405, '지원하지 않는 요청 방식이에요.')
                return self.server.mini_apps.run('list', {}, principal['id'])
            op = path.removeprefix('/v1/mini-apps/')
            if op not in ('generate', 'state', 'delete', 'export-template', 'import-template'):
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
            raise LedgerError(404 if operation not in ('prefs', 'recent', 'flush') else 405, '기억 요청을 확인할 수 없어요.')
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
            return Grocery(db.path.with_name('household-grocery.sqlite')).run(action, body)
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
            if path.startswith('/v1/chat/openclaw/'):
                provider_name = 'openclaw'
                action = path.removeprefix('/v1/chat/openclaw/')
                chat = self.server.openclaw
            else:
                gemini = path.startswith('/v1/chat/gemini/')
                provider_name = 'gemini' if gemini else 'chatgpt'
                action = path.removeprefix('/v1/chat/gemini/' if gemini else '/v1/chat/')
                chat = self.server.gemini if gemini else self.server.chat
            with plan_errors(provider_name):
                if action == 'plan' and method == 'GET':
                    return chat.status()
                if action == 'answer' and method == 'POST':
                    data = self.body()
                    fields(data, ('topic', 'intent', 'journey', 'selection'), ('topic', 'intent'))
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
                trains = lookup_trains(data)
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
        if path == '/v1/readiness' and method == 'GET':
            if principal['role'] != 'mobile':
                raise LedgerError(403, '등록된 앱에서 준비 상태를 확인해 주세요.')
            return {'items': collect_readiness(db.path.parent, chat=self.server.chat, gemini=self.server.gemini, openclaw=self.server.openclaw)}
        raise LedgerError(404, '요청을 찾을 수 없습니다.')

    def dispatch(self):
        try:
            self.reply(HTTPStatus.OK, self.route())
        except LedgerError as exc:
            self.reply(exc.status, {'error': str(exc)})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as exc:
            logging.error('Request failed (%s)', type(exc).__name__)
            self.reply(500, {'error':'처리 결과를 확인할 수 없습니다. 다시 조회해 주세요.'})

    do_GET = do_POST = do_DELETE = dispatch


def listener(host, port, db, wake, remote=False, context=None, discord_dm=None, chat=None, gemini=None, openclaw=None, reader_origin=None, web_session=None, memory=None, watches=None, custom_sites=None, briefings=None, mini_apps=None, reservation_ledger=None):
    server = ThreadingHTTPServer((host, port), Handler)
    server.ledger, server.wake, server.remote, server.limiter = db, wake, remote, PairLimit()
    server.chat = chat if chat is not None else SubscriptionChat(db.path.parent)
    server.gemini = gemini if gemini is not None else SubscriptionChat(db.path.parent, 'gemini')
    server.openclaw = openclaw if openclaw is not None else SubscriptionChat(db.path.parent, 'openclaw')
    server.memory = memory if memory is not None else AgentMemory(db.path.parent)
    server.custom_sites = custom_sites if custom_sites is not None else CustomSiteStore(db.path.parent)
    server.reservation_ledger = reservation_ledger if reservation_ledger is not None else ReservationLedger(db.path.parent)
    server.web_session = web_session if web_session is not None else WebSessionManager(
        db.path.parent / 'WebSessionBrowser',
        chat=server.chat,
        gemini=server.gemini,
        openclaw=server.openclaw,
        memory=server.memory,
        custom_sites=server.custom_sites,
        reservation_ledger=server.reservation_ledger,
    )
    server.watches = watches if watches is not None else WatchManager(
        db.path.parent,
        memory=server.memory,
        web_session=server.web_session,
        custom_sites=server.custom_sites,
    )
    server.repurchase = Repurchase(db.path.parent, reader_origin=reader_origin)
    server.applications = Applications(db.path.with_name("event-applications.sqlite"))
    server.dining = DiningReservations(db.path.parent / "dining")
    server.briefings = briefings if briefings is not None else BriefingManager(
        db.path.parent,
        memory=server.memory,
        watches=server.watches,
        dining=server.dining,
        applications=server.applications,
        ledger=server.reservation_ledger,
    )
    server.mini_apps = mini_apps if mini_apps is not None else MiniAppManager(
        db.path.parent,
        chat=server.chat,
        gemini=server.gemini,
        openclaw=server.openclaw,
        memory=server.memory,
        watches=server.watches,
        briefings=server.briefings,
        ledger=server.reservation_ledger,
    )
    server.dacon = DaconSubmissions(db.path.parent / "dacon")
    server.creative = CreativeMail(db.path.with_name("creative-mail.sqlite"))
    server.discord_dm = discord_dm
    if context:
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


def watch_loop(watches, stop, briefings=None):
    while not stop.is_set():
        try:
            watches.dispatch_due()
            if briefings is not None:
                briefings.maybe_generate_daily()
        except Exception as exc:
            logging.error('Watch worker failed (%s)', type(exc).__name__)
        stop.wait(30)


@contextmanager
def service_lock(root):
    with (root/'service.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('이 저장소의 포비 서버가 이미 실행 중입니다.') from None
        yield


def serve(args, db):
    wake, stop = threading.Event(), threading.Event()
    chat = SubscriptionChat(args.data)
    gemini = SubscriptionChat(args.data, 'gemini')
    openclaw = SubscriptionChat(args.data, 'openclaw')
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
    try:
        reader_origin = normalize_reader_origin(args.reader_origin)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    with service_lock(args.data), ExitStack() as stack:
        servers = [stack.enter_context(listener('127.0.0.1',args.port,db,wake,discord_dm=args.dm_channel,chat=chat,gemini=gemini,openclaw=openclaw,reader_origin=reader_origin,web_session=web_session,memory=memory,watches=watches,custom_sites=custom_sites,reservation_ledger=reservation_ledger))]
        if any((args.private_ip,args.cert,args.key)):
            if not all((args.private_ip,args.cert,args.key)):
                raise SystemExit('--private-ip, --cert, --key를 함께 지정해 주세요.')
            address = ipaddress.IPv4Address(args.private_ip)
            ranges = ['10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10','127.0.0.0/8']
            if not any(address in ipaddress.ip_network(r) for r in ranges):
                raise SystemExit('등록된 사설망 주소가 필요합니다.')
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(args.cert,args.key)
            servers.append(stack.enter_context(listener(str(address),args.tls_port,db,wake,True,ctx,args.dm_channel,chat,gemini,openclaw,reader_origin,web_session,memory,watches,custom_sites,servers[0].briefings,servers[0].mini_apps,reservation_ledger)))
        if reader_origin:
            readers = ReaderStore(servers[0].repurchase.reader_database)
            servers.append(stack.enter_context(reader_listener(args.reader_port, readers, reader_origin)))
        db.recover()
        servers[0].dacon.recover()
        servers[0].dining.recover()
        applications = servers[0].applications
        applications.recover()
        events_worker = threading.Thread(target=event_loop, args=(applications, db, stop))
        worker = threading.Thread(target=work_loop,args=(db,wake,stop))
        watch_worker = threading.Thread(target=watch_loop, args=(watches, stop, servers[0].briefings))
        for server in servers:
            threading.Thread(target=server.serve_forever,daemon=True).start()
        worker.start()
        events_worker.start()
        watch_worker.start()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        try:
            print(f'Pobi · 127.0.0.1:{args.port} · 모바일 TLS ' + ('켜짐' if args.private_ip else '꺼짐'),flush=True)
            stop.wait()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            wake.set()
            for server in servers:
                server.shutdown()
            worker.join()
            events_worker.join()
            watch_worker.join()


def main():
    parser=argparse.ArgumentParser(description='포비 개인 작업 서비스')
    parser.add_argument('--data',type=Path,default=ROOT)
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
    for action in ('chat-connect', 'chat-status', 'chat-disconnect', 'gemini-connect', 'gemini-status', 'gemini-disconnect'):
        actions.add_parser(action)
    actions.add_parser('pair-code')
    actions.add_parser('discord-key')
    actions.add_parser('devices')
    revoke=actions.add_parser('revoke')
    revoke.add_argument('device_id')
    args=parser.parse_args()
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


if __name__=='__main__':
    main()
