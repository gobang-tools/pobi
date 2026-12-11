"""Personal Mac host for OpenAI's direct Sign in with ChatGPT plan-usage flow."""
import base64
import fcntl
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import sys
import tempfile
import time
import uuid
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

import jwt
from cryptography.fernet import Fernet, InvalidToken

from free_chat import FREE_INSTRUCTIONS
from tls_context import client_tls_context

ISSUER = 'https://auth.openai.com'
AUTHORIZE = ISSUER + '/api/accounts/authorize'
TOKEN = ISSUER + '/api/accounts/oauth/token'
JWKS = ISSUER + '/.well-known/jwks.json'
API = 'https://api.openai.com/v1'
DIRECT = 'chatgpt.tokens.use.direct'
SCOPES = 'openid profile email offline_access resource.invoke ' + DIRECT
DYNAMIC_CLIENT = 'dynamic_agent_client'
MAX_BYTES = 4 * 1024 * 1024
TERMINAL_REFRESH = {'invalid_grant', 'invalid_refresh_token', 'token_expired',
                    'refresh_token_expired', 'refresh_token_invalidated', 'refresh_token_reused'}


class PlanError(Exception):
    """Only prewritten, credential-free messages cross the Pobi service boundary."""

    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


def _invalid():
    return PlanError(502, 'OpenAI의 응답을 확인할 수 없습니다.')


def _unavailable():
    return PlanError(503, 'OpenAI에 연결할 수 없습니다. 잠시 뒤 다시 시도해 주세요.')


def _storage_error():
    return PlanError(503, '맥에서 포비 저장 폴더와 로그인 키체인의 접근 권한을 확인해 주세요.')


def _signin_required():
    return PlanError(401, '맥에서 포비에 ChatGPT 계정을 연결해 주세요.')


def _provider_error(status, payload):
    error = payload.get('error') if isinstance(payload, dict) else None
    code = (error.get('code') or error.get('type')) if isinstance(error, dict) else error
    if not isinstance(code, str):
        code = None
    if code == 'subscription_sharing_usage_limit_exceeded' or status == 429:
        return PlanError(429, 'ChatGPT 사용 한도에 도달했습니다. ChatGPT 설정의 사용량을 확인해 주세요.', code)
    if code in {'subscription_sharing_usage_unavailable', 'subscription_sharing_user_unavailable'}:
        return PlanError(503, 'ChatGPT 구독 사용 가능 여부를 확인할 수 없습니다. 잠시 뒤 다시 시도해 주세요.', code)
    if code == 'subscription_sharing_user_not_eligible':
        return PlanError(403, '이 ChatGPT 계정 또는 워크스페이스에서는 포비에 구독을 사용할 수 없습니다.', code)
    if code in TERMINAL_REFRESH or status == 401:
        return PlanError(401, '맥에서 ChatGPT 연결을 다시 확인해 주세요.', code if code in TERMINAL_REFRESH else None)
    if status == 403:
        return PlanError(403, 'ChatGPT에서 이 요청을 허용하지 않았습니다. 계정과 구독 사용 권한을 확인해 주세요.')
    if status >= 500:
        return _unavailable()
    return _invalid()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


@contextmanager
def _request(url, *, form=None, payload=None, bearer=None, timeout=20):
    headers = {'Accept': 'text/event-stream' if payload is not None else 'application/json'}
    data = None
    if form is not None:
        data = urlencode(form).encode('ascii')
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    elif payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode()
        headers['Content-Type'] = 'application/json'
    if bearer:
        headers['Authorization'] = 'Bearer ' + bearer
    request = Request(url, data=data, headers=headers)
    try:
        with build_opener(_NoRedirect(), HTTPSHandler(context=client_tls_context())).open(request, timeout=timeout) as response:
            yield response
    except HTTPError as exc:
        with exc:
            try:
                detail = json.loads(exc.read(8192))
            except (ValueError, OSError, http.client.HTTPException):
                detail = {}
        raise _provider_error(exc.code, detail) from None
    except (OSError, URLError, http.client.HTTPException):
        raise _unavailable() from None


def _json_request(url, **kwargs):
    with _request(url, **kwargs) as response:
        data = response.read(MAX_BYTES + 1)
    try:
        value = json.loads(data) if len(data) <= MAX_BYTES else None
    except (ValueError, RecursionError):
        raise _invalid() from None
    if not isinstance(value, dict):
        raise _invalid()
    return value


def _validated_subject(token, client_id, nonce, *, refreshing=False):
    try:
        header = jwt.get_unverified_header(token)
        if header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str):
            raise ValueError
        keys = _json_request(JWKS).get('keys', [])
        matches = [item for item in keys if isinstance(item, dict) and item.get('kid') == header['kid']
                   and item.get('use', 'sig') == 'sig' and item.get('kty') == 'RSA'
                   and item.get('alg', 'RS256') == 'RS256']
        if len(matches) != 1:
            raise ValueError
        key = jwt.PyJWK.from_dict(matches[0], algorithm='RS256')
        claims = jwt.decode(token, key, algorithms=['RS256'], issuer=ISSUER, audience=client_id,
                            leeway=5, options={'require': ['sub', 'iat', 'exp']})
        if not isinstance(claims['sub'], str) or not claims['sub'].strip():
            raise ValueError
        aud = claims['aud']
        if ('azp' in claims or isinstance(aud, list) and len(aud) > 1) and claims.get('azp') != client_id:
            raise ValueError
        if (not refreshing or 'nonce' in claims) and claims.get('nonce') != nonce:
            raise ValueError
        return claims['sub']
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError):
        raise PlanError(403, 'OpenAI 로그인 응답의 계정 정보를 검증하지 못했습니다.') from None


def _credential_set(reply, client_id, nonce, previous=None):
    previous = previous or {}
    refreshing = bool(previous.get('access_token'))
    identity = reply.get('id_token')
    if not refreshing and not (isinstance(identity, str) and identity):
        raise _invalid()
    subject = previous.get('subject')
    if identity is not None:
        verified = _validated_subject(identity, client_id, nonce, refreshing=refreshing)
        if subject is not None and verified != subject:
            raise PlanError(403, '포비에 등록한 소유자와 다른 ChatGPT 계정입니다.')
        subject = verified
    if not subject:
        raise _invalid()
    access = reply.get('access_token')
    refresh = reply.get('refresh_token', previous.get('refresh_token') if refreshing else None)
    scopes = reply.get('scope', previous.get('scope') if refreshing else '')
    expires = reply.get('expires_in')
    if (not isinstance(access, str) or not access or not isinstance(scopes, str)
            or not isinstance(expires, int) or isinstance(expires, bool) or expires <= 0
            or not isinstance(reply.get('token_type'), str) or reply['token_type'].lower() != 'bearer'
            or 'offline_access' in scopes.split() and not (isinstance(refresh, str) and refresh)):
        raise _invalid()
    return {'client_id': client_id, 'subject': subject, 'nonce': nonce,
            'id_token': identity or previous.get('id_token'), 'scope': scopes,
            'access_token': access, 'refresh_token': refresh, 'expires_at': time.time() + expires}


def _enabled(record):
    return bool(record.get('access_token') and {DIRECT, 'resource.invoke'} <= set(record['scope'].split()))


def _authorize(host, registration):
    """The loopback handler only hands a state-bound code to the waiting local client."""
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    query = None

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def setup(self):
            self.request.settimeout(2)
            super().setup()

        def do_GET(self):
            nonlocal query
            try:
                uri = urlsplit(self.path)
                args = parse_qs(uri.query, max_num_fields=20)
                returned_state = args.get('state', [''])[0]
                valid = (self.headers.get('Host') == self.server.expected_host
                         and uri.path == '/auth/callback' and not uri.netloc and not uri.fragment
                         and all(len(values) == 1 for values in args.values())
                         and returned_state.isascii() and hmac.compare_digest(returned_state, state))
            except ValueError:
                valid = False
            if valid:
                query = {key: values[0] for key, values in args.items()}
            self.send_response(200 if valid else 400)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers()
            self.wfile.write(('포비에서 연결 결과를 확인해 주세요.' if valid else '잘못된 로그인 요청입니다.').encode())

    class Listener(HTTPServer):
        def handle_error(self, *args):
            pass  # Raw HTTP data must never be logged.

    try:
        with Listener(('127.0.0.1', 0), Callback) as server:
            server.expected_host = f'127.0.0.1:{server.server_port}'
            redirect = 'http://' + server.expected_host + '/auth/callback'
            client = registration.get('client_id', DYNAMIC_CLIENT)
            args = {'client_id': client, 'ext_agent_host_id': host, 'response_type': 'code',
                    'scope': SCOPES, 'resource': API, 'state': state, 'nonce': nonce,
                    'code_challenge_method': 'S256', 'redirect_uri': redirect,
                    'code_challenge': base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')}
            if client == DYNAMIC_CLIENT:
                args['agent_name_hint'] = 'Pobi'
            elif registration.get('id_token'):
                args['id_token_hint'] = registration['id_token']
            if registration.get('access_token') and not _enabled(registration):
                args['prompt'] = 'consent'
            if not webbrowser.get('macosx').open(AUTHORIZE + '?' + urlencode(args)):
                raise PlanError(503, '맥에서 기본 브라우저를 열지 못했습니다.')
            deadline = time.monotonic() + 180
            server.timeout = 1
            while query is None and time.monotonic() < deadline:
                server.handle_request()
    except (OSError, webbrowser.Error):
        raise PlanError(503, '맥에서 로그인용 브라우저와 로컬 연결을 열지 못했습니다.') from None
    if query is None:
        raise PlanError(408, 'ChatGPT 로그인 시간이 지났습니다. 맥에서 다시 연결해 주세요.')
    if 'error' in query:
        raise PlanError(403, 'ChatGPT 로그인을 완료하지 않았습니다.')
    issued = query.get('client_id', client)
    if (not query.get('code') or not issued or issued == DYNAMIC_CLIENT
            or client != DYNAMIC_CLIENT and issued != client):
        raise _invalid()
    reply = _json_request(TOKEN, form={'grant_type': 'authorization_code', 'client_id': issued,
                                      'code': query['code'], 'code_verifier': verifier,
                                      'redirect_uri': redirect, 'resource': API})
    # A returning authorization always requires a new ID token and fresh nonce.
    previous = {'subject': registration['subject']} if 'subject' in registration else {}
    return _credential_set(reply, issued, nonce, previous)


def _write_private(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _mac_key(host, create, *, keychain_scope='owner'):
    if sys.platform != 'darwin':
        raise _storage_error()
    if not isinstance(keychain_scope, str) or not re.fullmatch(r'[a-z0-9_-]{2,24}', keychain_scope) or keychain_scope == 'shared':
        raise _storage_error()
    try:
        from keyring.backends.macOS import Keyring
        from keyring.errors import KeyringError
    except ImportError:
        raise PlanError(503, '맥에 포비 서버의 키체인 연결 패키지를 설치해 주세요.') from None
    try:
        backend = Keyring()
        backend.keychain = None  # Always use the owner's default macOS Keychain.
        account = f'{host}:{keychain_scope}'
        key = backend.get_password('Pobi ChatGPT local storage', account)
        if key is None and keychain_scope == 'owner':
            legacy_key = backend.get_password('Pobi ChatGPT local storage', host)
            if legacy_key is not None:
                Fernet(legacy_key)
                backend.set_password('Pobi ChatGPT local storage', account, legacy_key)
                key = legacy_key
        if key is None and create:
            key = Fernet.generate_key().decode()
            backend.set_password('Pobi ChatGPT local storage', account, key)
        if key is None:
            raise _storage_error()
        return Fernet(key)
    except (KeyringError, ValueError):
        raise _storage_error() from None


def _stream_answer(response):
    """Consume one finite SSE response. Never return a partial completion."""
    text = []
    data = []
    total = 0
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        line = response.readline(MAX_BYTES + 1)
        total += len(line)
        if total > MAX_BYTES:
            raise _invalid()
        if line.startswith(b'data:'):
            data.append(line[5:].strip())
        elif not line.strip() and data:
            try:
                event = json.loads(b'\n'.join(data))
            except (ValueError, RecursionError):
                raise _invalid() from None
            if not isinstance(event, dict):
                raise _invalid()
            data.clear()
            kind = event.get('type')
            if kind == 'response.output_text.delta' and isinstance(event.get('delta'), str):
                text.append(event['delta'])
            elif kind == 'response.completed':
                final = event.get('response', {})
                if not isinstance(final, dict) or final.get('status', 'completed') != 'completed':
                    raise _invalid()
                # The completed response includes the full output in the standard API.
                # Some providers emit only the terminal marker after a sequence of deltas.
                output = final.get('output', [])
                if not isinstance(output, list):
                    raise _invalid()
                final_text = []
                for item in output:
                    if not isinstance(item, dict) or item.get('type') != 'message':
                        continue
                    content = item.get('content')
                    if not isinstance(content, list):
                        raise _invalid()
                    for part in content:
                        if isinstance(part, dict) and part.get('type') == 'output_text' and isinstance(part.get('text'), str):
                            final_text.append(part['text'])
                result = ''.join(final_text or text).strip()
                if not result:
                    raise _invalid()
                return result
            elif kind == 'response.failed':
                raise _provider_error(502, event.get('response'))
            elif kind == 'error':
                raise _provider_error(502, {'error': event.get('error') or event})
            elif kind == 'response.incomplete':
                break
        if not line:
            break
    raise PlanError(502, 'ChatGPT가 답변을 끝내지 못했습니다. 다시 시도해 주세요.')


def _revoke(record):
    refresh = record.get('refresh_token')
    revoked = not bool(refresh or record.get('access_token'))
    if refresh:
        for attempt in range(2):
            try:
                config = _json_request(ISSUER + '/.well-known/openid-configuration', timeout=5)
                endpoint = config.get('revocation_endpoint')
                if config.get('issuer') != ISSUER or not isinstance(endpoint, str) or not endpoint.startswith(ISSUER + '/'):
                    raise _invalid()
                with _request(endpoint, form={'token': refresh, 'token_type_hint': 'refresh_token',
                                             'client_id': record['client_id']}, timeout=5) as reply:
                    revoked = reply.status == 200
                break
            except PlanError as error:
                if attempt or error.status < 500:
                    break
                time.sleep(0.3)
    return revoked


class PlanClient:
    """One owner registration per Pobi data root. Constructor and idle status are offline."""

    def __init__(self, root: Path, *, keychain_scope: str = 'owner', allow_host_browser_open: bool = True):
        # keychain_scope namespaces the Keychain account (host:scope) so separate data roots
        # never share one encryption key. The default keeps the original account name.
        if not isinstance(keychain_scope, str) or not re.fullmatch(r'[a-z0-9_-]{2,24}', keychain_scope) or keychain_scope == 'shared':
            raise _storage_error()
        self.directory = Path(root) / 'chatgpt-plan'
        self.keychain_scope = keychain_scope
        self.allow_host_browser_open = bool(allow_host_browser_open)

    @contextmanager
    def _lock(self, name='session', *, exclusive_attempt=False, shared=False):
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.directory / (name + '.lock'), os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(fd, 'rb') as handle:
                try:
                    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
                    fcntl.flock(handle, mode | (fcntl.LOCK_NB if exclusive_attempt else 0))
                except BlockingIOError:
                    raise PlanError(409, '로그인이 이미 진행 중입니다. 맥의 브라우저를 확인해 주세요.') from None
                yield
        except (OSError, InvalidToken, UnicodeError, json.JSONDecodeError):
            raise _storage_error() from None

    def _host(self):
        path = self.directory / 'host'
        if not path.exists():
            if (self.directory / 'session.enc').exists():
                raise _storage_error()
            _write_private(path, ('urn:uuid:' + str(uuid.uuid4())).encode())
        host = path.read_text()
        try:
            host_uuid = uuid.UUID(host.removeprefix('urn:uuid:'))
        except ValueError:
            raise _storage_error() from None
        if host_uuid.version != 4 or host != 'urn:uuid:' + str(host_uuid):
            raise _storage_error()
        return host

    def _read(self, host):
        path = self.directory / 'session.enc'
        if not path.exists():
            return {}
        cipher = _mac_key(host, False, keychain_scope=self.keychain_scope)
        record = json.loads(cipher.decrypt(path.read_bytes()))
        if not isinstance(record, dict):
            raise _storage_error()
        return record

    def _write(self, host, record):
        path = self.directory / 'session.enc'
        create = not path.exists()
        cipher = _mac_key(host, create, keychain_scope=self.keychain_scope)
        _write_private(path, cipher.encrypt(json.dumps(record).encode()))

    def status(self):
        if not (self.directory / 'session.enc').exists():
            return {'connected': False}
        with self._lock():
            return {'connected': _enabled(self._read(self._host()))}

    def connect(self):
        if not self.allow_host_browser_open:
            raise PlanError(403, '개인 프로필에서는 맥 기본 브라우저 OAuth를 실행할 수 없습니다.')
        with self._lock('login', exclusive_attempt=True):
            with self._lock():
                host = self._host()
                record = self._read(host)
                # Reserve the install key before asking the owner to grant access.
                if not record:
                    self._write(host, {})
                generation = record.get('generation', 0)
            connected = _authorize(host, record)
            with self._lock():
                if self._read(host).get('generation', 0) != generation:
                    if not _revoke(connected):
                        raise PlanError(409, '로그인이 취소됐습니다. ChatGPT 설정에서 포비 연결 해제를 확인해 주세요.')
                    raise PlanError(409, '로그인 중 연결이 해제되었습니다. 필요한 경우 다시 연결해 주세요.')
                self._write(host, {**connected, 'generation': generation})
            if not _enabled(connected):
                raise PlanError(403, 'ChatGPT에 로그인했습니다. 구독 사용 권한을 허용하려면 다시 연결해 주세요.')
        return {'connected': True}

    def disconnect(self):
        if not (self.directory / 'host').exists():
            return {'connected': False, 'revocationConfirmed': True}
        with self._lock('usage'), self._lock():
            host = self._host()
            record = self._read(host)
            revoked = _revoke(record)
            self._clear(host, record)
            return {'connected': False, 'revocationConfirmed': revoked}

    def _clear(self, host, record):
        saved = {k: record[k] for k in ('client_id', 'subject') if k in record}
        self._write(host, {**saved, 'generation': record.get('generation', 0) + 1})

    def _access(self):
        if not (self.directory / 'session.enc').exists():
            raise _signin_required()
        with self._lock():
            host = self._host()
            record = self._read(host)
            if not _enabled(record):
                raise _signin_required()
            if record['expires_at'] <= time.time() + 60:
                if not record.get('refresh_token'):
                    self._clear(host, record)
                    raise _signin_required()
                try:
                    reply = _json_request(TOKEN, form={'grant_type': 'refresh_token', 'client_id': record['client_id'],
                                                       'refresh_token': record['refresh_token'], 'resource': API})
                except PlanError as error:
                    if error.code in TERMINAL_REFRESH:
                        self._clear(host, record)
                    raise
                new = _credential_set(reply, record['client_id'], record['nonce'], record)
                record = {**new, 'generation': record.get('generation', 0)}
                self._write(host, record)
                if not _enabled(record):
                    raise _signin_required()
            return record['access_token']

    def answer(self, question: str, facts: str) -> str:
        """Caller supplies a canonical public question and public source facts only."""
        if not all(isinstance(value, str) and value.strip() for value in (question, facts)):
            raise PlanError(400, '질문과 확인된 공개 자료가 필요합니다.')
        with self._lock('usage', shared=True):
            return self._answer(question, facts, self._access())

    def answer_free(self, prompt: str, history: list[dict[str, str]] | None = None) -> str:
        """Send an opt-in, PII-filtered general conversation prompt using the user's ChatGPT plan."""
        return self.answer_with_instructions(FREE_INSTRUCTIONS, prompt, history)

    def answer_with_instructions(
        self,
        instructions: str,
        prompt: str,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        """Send a PII-filtered prompt with server-supplied system instructions using the ChatGPT plan."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise PlanError(400, '질문을 입력해 주세요.')
        messages = [{'role': item['role'], 'content': item['text']} for item in (history or [])]
        messages.append({'role': 'user', 'content': prompt})
        with self._lock('usage', shared=True):
            access = self._access()
            return self._stream_responses(
                access=access,
                model=self._select_model(access),
                instructions=instructions,
                messages=messages,
            )

    def _select_model(self, access: str) -> str:
        models = _json_request(API + '/models', bearer=access).get('models')
        if not isinstance(models, list):
            raise _invalid()
        model = next((m['slug'] for m in models if isinstance(m, dict) and m.get('visibility') == 'list'
                      and isinstance(m.get('slug'), str) and m['slug']), None)
        if not model:
            raise PlanError(403, '이 계정에서 포비가 사용할 수 있는 ChatGPT 모델이 없습니다.')
        return model

    def _stream_responses(self, *, access: str, model: str, instructions: str, messages: list[dict]) -> str:
        payload = {'model': model, 'store': False, 'stream': True,
                   'instructions': instructions, 'input': messages}
        with _request(API + '/responses', payload=payload, bearer=access, timeout=30) as response:
            return _stream_answer(response)

    def _answer(self, question, facts, access):
        return self._stream_responses(
            access=access,
            model=self._select_model(access),
            instructions=('한국어로 간단히 답하세요. 제공된 공식 자료에 나온 절차와 조건만 설명하세요. '
                          '자료에 없는 내용은 확인할 수 없다고 하세요. 외부 작업을 수행했다고 말하지 마세요.'),
            messages=[{'role': 'user', 'content': json.dumps({'질문': question, '공식 자료': facts}, ensure_ascii=False)}],
        )


ChatGPTPlan = PlanClient
