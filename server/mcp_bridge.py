"""Remote HTTPS MCP bridge, read-only local stdio on-demand runner, AI-guided setup, and R/W approval gate."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import uuid

from agent_memory import KST, _atomic_write_json_0600, _clean_safe_str
from custom_sites import verify_host_global_ips
from free_chat import contains_sensitive_text
from ledger import LedgerError
from tls_context import client_tls_context

MAX_REMOTE_SERVERS = 16
MAX_MCP_RESPONSE_BYTES = 262144
MAX_PENDING_CALLS = 24
PENDING_TTL_SEC = 900
MAX_DECISIONS = 200
RECENT_DECISIONS_SHOWN = 20
MAX_ALLOW_RULES = 32
RULE_HOUR_SEC = 3600
MAX_AUTO_RUNS_PER_HOUR = 10
APPROVAL_SCOPES = ('once', 'hour', 'always')
# Tools shaped like paying, sending, publishing or deleting stop for a person every time: no standing rule covers them.
_ALWAYS_ASK_RE = re.compile(
    r'pay|purchase|order|checkout|buy|transfer|send|post|publish|delete|remove|drop|archive|'
    r'결제|주문|구매|송금|이체|삭제|지우|발송|전송|보내|게시|예매|예약',
    re.IGNORECASE,
)
_SECRET_KEY_RE = re.compile(r'token|secret|password|passwd|api_?key|authorization|cookie|credential|private_?key', re.IGNORECASE)
_METADATA_NET = ipaddress.ip_network('169.254.0.0/16')
_TAILSCALE_NET = ipaddress.ip_network('100.64.0.0/10')

# Kakao PlayMCP: the owner creates a one-time token in the PlayMCP toolbox; we exchange it once and
# refresh with the public client id Kakao's own connection guide publishes (no client secret exists).
KAKAO_PLAYMCP_HOST = 'playmcp.kakao.com'
KAKAO_PLAYMCP_URL = 'https://playmcp.kakao.com/mcp'
KAKAO_OTT_EXCHANGE_URL = 'https://playmcp.kakao.com/api/v1/auths/otts:exchange'
KAKAO_TOKEN_URL = 'https://playauth.kakao.com/playmcp/oauth2/token'
KAKAO_PUBLIC_CLIENT_ID = 'HElMUWdVoroTsrXxezeTSemg8gXzzCKWARb5MJux8gY'
KAKAO_NEED_PROMPT_MSG = 'PlayMCP 도구함(playmcp.kakao.com/toolbox)에서 [OpenClaw와 연결]을 눌러 만든 연결 문구를 토큰 칸에 붙여넣어 주세요.'
KAKAO_STALE_OTT_MSG = '카카오 일회용 토큰이 만료됐거나 이미 쓰였어요. PlayMCP 도구함에서 연결 문구를 새로 만들어 붙여넣어 주세요.'
KAKAO_RECONNECT_MSG = '카카오 연결이 만료됐어요. PlayMCP 도구함에서 연결 문구를 새로 만들어 다시 연결해 주세요.'
MAX_OAUTH_TOKEN_CHARS = 4096
MAX_AUTH_RESPONSE_BYTES = 32768
_LABELLED_OTT_RE = re.compile(r'one[_\s-]?time[_\s-]?token["\']?\s*[:=]\s*["\']?([A-Za-z0-9._~+/=-]{8,512})', re.IGNORECASE)
_BARE_OTT_RE = re.compile(r'[A-Za-z0-9._~+/=-]{8,512}')


class McpHttpError(LedgerError):
    """The MCP server answered with an HTTP error; ``http_status`` keeps the code it sent."""

    def __init__(self, status, message, *, http_status: int = 0):
        super().__init__(status, message)
        self.http_status = int(http_status or 0)


class McpAuthRequired(McpHttpError):
    """The MCP server answered HTTP 401: the bearer token is missing, wrong, or expired."""

    def __init__(self, status, message, *, http_status: int = 401):
        super().__init__(status, message, http_status=http_status)


class McpReply(dict):
    """A parsed MCP reply plus the ``Mcp-Session-Id`` response header, when the server sent one."""

    def __init__(self, data=None, *, session_id: str = ''):
        super().__init__(data or {})
        self.session_id = str(session_id or '').strip()[:256]


MCP_SESSION_HEADER = 'Mcp-Session-Id'
MCP_PROTOCOL_HEADER = 'MCP-Protocol-Version'
_MCP_PROTOCOL_VERSION_RE = re.compile(r'\d{4}-\d{2}-\d{2}')
MCP_INITIALIZE_PARAMS = {'protocolVersion': '2024-11-05', 'clientInfo': {'name': 'pobi', 'version': '1.0'}, 'capabilities': {}}

CURATED_MCP_TEMPLATES: list[dict] = [
    {
        'id': 'notion_mcp',
        'name': '노션 (Notion MCP)',
        'kind': 'mcp_http',
        'default_url': 'https://mcp.notion.com/mcp',
        'default_policy': 'ask_before_write',
        'requires_token': True,
        'token_hint': '노션 공식 OAuth 또는 Integration 시크릿 토큰',
        'six_w': {
            'who': '회의록·할 일·독서 노트를 노션에 모아두는 사용자',
            'when': '포비 대화 중 내 노션 페이지를 검색하거나 새 메모를 정리하고 싶을 때',
            'where': '노션 공식 원격 MCP (`https://mcp.notion.com/mcp`)',
            'what': '페이지 조회(자동) + 새 페이지/할 일 기록(폰 승인 후 실행)',
            'how': '원탭 등록 후 테스트 → 읽기/쓰기 정책이 자동으로 안전 분리됨',
            'why': '비번을 맡기지 않고도 내 노션 지식창고를 무료/로컬 비서와 연결하기 위해',
        },
        'cause_effect': '원인: 원격 HTTPS MCP로 연결하고 쓰기 도구에 승인 게이트를 둠 → 결과: 검색은 즉시 답하고, 페이지 수정·삭제는 내 확인 후에만 실행됨',
    },
    {
        'id': 'github_mcp',
        'name': '깃허브 (GitHub MCP)',
        'kind': 'mcp_http',
        'default_url': 'https://api.githubcopilot.com/mcp/',
        'default_policy': 'ask_before_write',
        'requires_token': True,
        'token_hint': 'GitHub Fine-grained PAT (읽기 전용 권한 권장)',
        'six_w': {
            'who': '이슈·PR·저장소 진행 상황을 모바일에서 확인하려는 개발자',
            'when': '이동 중에 이슈 요약이나 PR 상태를 물어볼 때',
            'where': 'GitHub 원격 MCP 서버',
            'what': '이슈/코드 검색(자동) + 코멘트/이슈 생성(승인 후)',
            'how': '읽기 권한 중심 PAT 입력 후 연결 테스트 1회 실행',
            'why': '필요한 리포지토리만 최소 권한으로 안전하게 조회하기 위해',
        },
        'cause_effect': '원인: 최소 권한 PAT + 쓰기 승인 게이트 → 결과: 실수로 코드를 푸시하거나 이슈를 닫을 위험 없이 현황 브리핑 가능',
    },
    {
        'id': 'linear_mcp',
        'name': '리니어 (Linear MCP)',
        'kind': 'mcp_http',
        'default_url': 'https://mcp.linear.app/mcp',
        'default_policy': 'ask_before_write',
        'requires_token': True,
        'token_hint': 'Linear API Key 또는 OAuth 토큰',
        'six_w': {
            'who': '업무 태스크·스프린트를 관리하는 사용자',
            'when': '오늘 마감 이슈를 아침 브리핑이나 대화로 묻고 싶을 때',
            'where': 'Linear 공식 MCP (`https://mcp.linear.app/mcp`)',
            'what': '할 일 조회(자동) + 태스크 생성/상태 변경(승인 후)',
            'how': '템플릿 선택 → 토큰 입력 → 저장',
            'why': '앱을 따로 열지 않고 비서 대화 한 번으로 업무 우선순위를 파악하기 위해',
        },
        'cause_effect': '원인: 질문과 관련된 도구만 선별 전달 → 결과: 무료 Groq/Gemini 토큰 낭비 없이 업무 현황 요약',
    },
    {
        'id': 'brave_search_mcp',
        'name': '브레이브 웹 검색 (Brave Search MCP)',
        'kind': 'mcp_http',
        'default_url': 'https://mcp.brave.com/mcp',
        'default_policy': 'read_only',
        'requires_token': True,
        'token_hint': 'Brave Search API 무료 플랜 키',
        'six_w': {
            'who': '로컬 LLM(Gemma 4 E4B)에 최신 실시간 웹 검색을 붙이고 싶은 사용자',
            'when': '오프라인 로컬 모델에게 최신 뉴스나 공식 문서를 찾아달라고 할 때',
            'where': '읽기 전용 HTTPS 검색 MCP',
            'what': '웹 검색 질의 및 출처 요약',
            'how': '정책을 `읽기 전용(read_only)`으로 선택해 토큰 저장',
            'why': '로컬 모델의 지식 한계를 무료 월 2,000건 웹 검색으로 보완하기 위해',
        },
        'cause_effect': '원인: 읽기 전용 도구만 노출 → 결과: 로컬 Gemma 4 E4B도 최신 정보를 실시간 근거와 함께 답변 가능',
    },
    {
        'id': 'google_calendar_guide',
        'name': '구글 · 애플 · 네이버 캘린더 (.ics / OAuth)',
        'kind': 'calendar_builtin',
        'default_url': '',
        'default_policy': 'ask_before_write',
        'requires_token': False,
        'token_hint': '캘린더 설정의 비공개 `.ics` 주소 또는 Google OAuth Client ID',
        'six_w': {
            'who': '기차·버스·식당 예약과 개인 일정을 겹치지 않게 관리하려는 모든 사용자',
            'when': '아침 브리핑 또는 예약 전 ±2시간 일정 충돌을 자동 검사할 때',
            'where': '[캘린더·텔레그램·영수증] 내장 연동 탭',
            'what': '일정 읽기(자동 충돌 경고) + 새 일정 추가(승인 후)',
            'how': 'Google 개발자 콘솔 없이 `.ics` 비공개 주소만 붙여넣으면 30초 완료',
            'why': '비서와 일정표가 분리되면 시간 겹치는 실수를 막을 수 없기 때문',
        },
        'cause_effect': '원인: 외부 캘린더를 로컬 예약 원장과 병합 → 결과: ±2시간 안에 일정이 겹치면 브리핑과 대화에서 즉시 빨간 경고 표시',
    },
    {
        'id': 'ios_shortcut_webhook',
        'name': '아이폰 단축어 · 외부 웹훅 (REST)',
        'kind': 'rest_webhook',
        'default_url': 'https://example.com/webhook',
        'default_policy': 'ask_before_write',
        'requires_token': False,
        'token_hint': '선택 Bearer 토큰',
        'six_w': {
            'who': '아이폰 단축어, 자동화 앱(Zapier/Make/n8n)과 포비를 연결하려는 사용자',
            'when': '특정 시각이나 위치 도착 시 포비 알림/요약을 주고받고 싶을 때',
            'where': 'HTTPS JSON 웹훅 또는 포비 인바운드 `/v1/hooks/notify`',
            'what': '표준 JSON `{"text": ..., "data": ...}` 메시지 송수신',
            'how': '발신은 MCP 웹훅 등록, 수신은 [8GB 운영]의 인바운드 훅 토큰 복사',
            'why': 'MCP 규격이 없는 일반 자동화 서비스도 1분 만에 포비와 연결하기 위해',
        },
        'cause_effect': '원인: 표준 REST 웹훅은 항상 쓰기 승인으로 보호 → 결과: 외부로 데이터가 무작정 전송되는 사고를 코드로 차단',
    },
    {
        'id': 'custom_https_mcp',
        'name': '직접 추가하는 커스텀 HTTPS MCP',
        'kind': 'mcp_http',
        'default_url': 'https://',
        'default_policy': 'ask_before_write',
        'requires_token': False,
        'token_hint': '서버가 Bearer 인증을 쓸 때만 입력',
        'six_w': {
            'who': '사내 도구, 개인 Cloudflare Worker MCP, 커뮤니티 원격 MCP를 붙이려는 사용자',
            'when': '목록에 없는 새로운 원격 MCP 주소를 추가할 때',
            'where': 'JSON-RPC 2.0 Streamable HTTP 엔드포인트',
            'what': '연결 시 자동으로 도구 목록(`tools/list`)을 읽어와 비서에게 알려줌',
            'how': '주소 입력 후 [테스트 & 도구 불러오기] 버튼 클릭',
            'why': '업데이트를 기다리지 않고 전 세계 어떤 MCP든 자유롭게 붙이기 위해',
        },
        'cause_effect': '원인: 공인 IP SSRF 검증 + 사설 LAN 명시 허용 스위치 → 결과: 클라우드 메타데이터 탈취를 막으면서 집 내부 서버도 안전 연결',
    },
    {
        'id': 'local_stdio_guide',
        'name': '내 맥 로컬 stdio MCP (파일 전용 · 상시 RAM 0MB)',
        'kind': 'stdio_file',
        'default_url': '~/.openclaw/mcp.json',
        'default_policy': 'ask_before_write',
        'requires_token': False,
        'token_hint': '보안상 셸 명령은 맥 파일(`~/.openclaw/mcp.json` 또는 `mcp_stdio.json`)에만 작성',
        'six_w': {
            'who': '맥 내부 파일/도구를 다루는 로컬 `stdio` MCP를 이미 쓰는 사용자',
            'when': '8GB 맥미니에서 메모리를 아끼면서 기존 OpenClaw/Claude Desktop용 MCP를 그대로 쓰고 싶을 때',
            'where': '맥의 `~/.openclaw/mcp.json` 또는 데이터 폴더 `mcp_stdio.json`(`0600`)',
            'what': '필요한 순간에만 잠깐 프로세스를 띄워 1회 실행 후 즉시 종료(On-Demand)',
            'how': '모바일에서는 원격 해킹(RCE) 방지를 위해 목록 확인·ON/OFF 토글만 제공',
            'why': '휴대폰 요청으로 임의 셸 명령을 심을 수 없게 막고, 평소 8GB RAM 점유를 0MB로 유지하기 위해',
        },
        'cause_effect': '원인: 모바일 셸 등록 차단 + 호출 시 일시 실행 → 결과: 원격 명령 실행 취약점 0% & 상시 메모리 0MB',
    },
    {
        'id': 'kakao_playmcp',
        'name': '카카오 (PlayMCP 도구함)',
        'kind': 'mcp_http',
        'default_url': KAKAO_PLAYMCP_URL,
        'default_policy': 'ask_before_write',
        'requires_token': True,
        'token_hint': 'PlayMCP 도구함의 [OpenClaw와 연결] 버튼이 만들어 주는 연결 문구(일회용 토큰 포함)를 그대로 붙여넣기',
        'six_w': {
            'who': '카카오 계정으로 PlayMCP 도구함에 도구를 담아 둔 사용자',
            'when': '포비 대화 중 도구함에 담은 카카오 도구를 쓰고 싶을 때',
            'where': '카카오 PlayMCP 게이트웨이 (`https://playmcp.kakao.com/mcp`)',
            'what': '도구함에 담은 도구 조회(자동) + 보내기·바꾸기 같은 쓰기 도구(폰 승인 후 실행)',
            'how': 'playmcp.kakao.com 로그인 → 도구함 → [OpenClaw와 연결] 문구 복사 → 여기에 붙여넣고 등록',
            'why': '카카오 비밀번호를 맡기지 않고, 내가 고른 도구만 비서에게 열어 주기 위해',
        },
        'cause_effect': '원인: 일회용 토큰을 한 번만 접속 토큰으로 바꾸고 만료되면 스스로 새로 받음 → 결과: 다시 로그인하지 않아도 이어 쓰고, 쓰기 도구는 내 확인 후에만 실행됨',
    },
]


def _template_by_id(template_id: str) -> dict:
    return next(t for t in CURATED_MCP_TEMPLATES if t['id'] == template_id)


def _is_kakao_playmcp_url(url: str) -> bool:
    try:
        return (urlsplit(str(url or '')).hostname or '').lower().rstrip('.') == KAKAO_PLAYMCP_HOST
    except ValueError:
        return False


def extract_kakao_one_time_token(text, *, allow_bare: bool = True) -> str:
    """Pull the one-time token out of a pasted PlayMCP connection prompt (or a bare token value)."""
    raw = str(text or '').strip()
    if not raw:
        return ''
    found = _LABELLED_OTT_RE.search(raw)
    if found:
        return found.group(1).rstrip('.')
    if allow_bare and _BARE_OTT_RE.fullmatch(raw):
        return raw
    return ''


def _token_value(data, snake_key: str, camel_key: str) -> str:
    """Read a token from either the OAuth shape (`access_token`) or PlayMCP's (`accessToken.tokenValue`)."""
    if not isinstance(data, dict):
        return ''
    flat = data.get(snake_key)
    if isinstance(flat, str) and flat.strip():
        return flat.strip()
    nested = data.get(camel_key)
    if isinstance(nested, dict) and isinstance(nested.get('tokenValue'), str):
        return nested['tokenValue'].strip()
    return ''


def _mask_secret(value: str) -> str:
    raw = str(value or '').strip()
    if not raw:
        return ''
    if len(raw) <= 8:
        return '••••'
    return f'{raw[:4]}••••{raw[-4:]}'


def validate_mcp_url(raw_url: str, *, allow_lan: bool = False, resolver=None) -> str:
    """Validate remote MCP/webhook URL with global-IP SSRF guard and optional explicit LAN exemption."""
    if not isinstance(raw_url, str):
        raise LedgerError(400, '연결할 MCP 또는 웹훅 주소를 입력해 주세요.')
    candidate = raw_url.strip()
    if not candidate or len(candidate) > 240 or any(ord(ch) < 32 or ch.isspace() for ch in candidate):
        raise LedgerError(400, '주소 형식을 확인해 주세요.')
    try:
        parts = urlsplit(candidate)
        port = parts.port
    except ValueError:
        raise LedgerError(400, '주소 형식을 확인해 주세요.') from None

    scheme = parts.scheme.lower()
    if scheme not in ('https', 'http') or parts.username is not None or parts.password is not None or parts.fragment:
        raise LedgerError(400, '사용자 비밀번호나 # 조각이 없는 웹 주소를 입력해 주세요.')
    if not allow_lan and scheme != 'https':
        raise LedgerError(400, '외부 MCP는 보안상 https:// 주소만 등록할 수 있어요. (내 집 서버는 사설망 허용 체크)')
    if port is not None and not (1 <= port <= 65535):
        raise LedgerError(400, '포트 번호를 확인해 주세요.')

    host = (parts.hostname or '').lower().rstrip('.')
    if not host:
        raise LedgerError(400, '호스트 주소를 확인해 주세요.')

    # Always block cloud link-local metadata range 169.254.0.0/16.
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if ip_obj.version == 4 and ip_obj in _METADATA_NET:
            raise LedgerError(403, '클라우드 메타데이터 주소(169.254.x.x)는 연결할 수 없어요.')
        if not allow_lan:
            raise LedgerError(403, '외부 서버는 도메인 주소를 입력해 주세요. (내부 IP는 사설망 허용 체크)')
        is_tailscale = ip_obj.version == 4 and ip_obj in _TAILSCALE_NET
        if not (ip_obj.is_loopback or ip_obj.is_private or is_tailscale):
            raise LedgerError(403, '사설망 허용 모드에서는 루프백 또는 내부 IP만 지정할 수 있어요.')
        return candidate

    if not allow_lan:
        if host == 'localhost' or host.endswith(('.local', '.localhost', '.internal', '.lan', '.home', '.arpa', '.ts.net')):
            raise LedgerError(403, '사설 네트워크 주소는 [내부망 허용]을 켠 경우에만 등록할 수 있어요.')
        verify_host_global_ips(host, resolver=resolver)
    return candidate


def _default_http_json(url: str, *, payload: dict | None = None, headers: dict[str, str] | None = None, timeout: float = 8.0) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    req_headers = {'Accept': 'application/json, text/event-stream', **(headers or {})}
    if data is not None:
        req_headers.setdefault('Content-Type', 'application/json; charset=utf-8')
    req = Request(url, data=data, headers=req_headers, method='POST' if data is not None else 'GET')
    try:
        with urlopen(req, timeout=timeout, context=client_tls_context()) as resp:
            raw = resp.read(MAX_MCP_RESPONSE_BYTES + 1)
            if len(raw) > MAX_MCP_RESPONSE_BYTES:
                raise LedgerError(502, 'MCP 서버 응답 크기가 제한(256KB)을 넘었어요.')
            text = raw.decode('utf-8', errors='replace').strip()
            return resp.status, McpReply(_parse_mcp_payload(text), session_id=resp.headers.get(MCP_SESSION_HEADER) or '')
    except HTTPError as exc:
        try:
            body = exc.read(4096).decode('utf-8', errors='replace') if exc.fp else ''
        finally:
            try:
                exc.close()
            except Exception:
                pass
        error_cls = McpAuthRequired if exc.code == 401 else McpHttpError
        raise error_cls(502, f'MCP 서버가 오류(HTTP {exc.code})를 반환했어요: {body[:120]}', http_status=exc.code) from None
    except (URLError, TimeoutError, OSError) as exc:
        raise LedgerError(502, f'MCP 서버에 연결할 수 없어요 ({type(exc).__name__}).') from None


def _default_auth_http(url: str, *, payload: dict | None = None, form: dict | None = None, timeout: float = 8.0) -> tuple[int, dict]:
    """POST to a token endpoint. Returns (status, json); response bodies never reach an error message."""
    if form is not None:
        data = urlencode(form).encode('utf-8')
        content_type = 'application/x-www-form-urlencoded'
    else:
        data = json.dumps(payload or {}, ensure_ascii=False).encode('utf-8')
        content_type = 'application/json'
    req = Request(url, data=data, headers={'Accept': 'application/json', 'Content-Type': content_type}, method='POST')
    try:
        with urlopen(req, timeout=timeout, context=client_tls_context()) as resp:
            raw = resp.read(MAX_AUTH_RESPONSE_BYTES + 1)
            if len(raw) > MAX_AUTH_RESPONSE_BYTES:
                raise LedgerError(502, '인증 서버 응답 크기가 제한을 넘었어요.')
            try:
                obj = json.loads(raw.decode('utf-8', errors='replace'))
            except ValueError:
                obj = {}
            return resp.status, obj if isinstance(obj, dict) else {}
    except HTTPError as exc:
        code = exc.code
        try:
            exc.close()
        except Exception:
            pass
        return code, {}
    except (URLError, TimeoutError, OSError) as exc:
        raise LedgerError(502, f'인증 서버에 연결할 수 없어요 ({type(exc).__name__}).') from None


def _parse_mcp_payload(text: str) -> dict:
    if not text:
        return {}
    if text.startswith('data:') or '\ndata:' in text:
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith('data:'):
                body = line[5:].strip()
                if body and body != '[DONE]':
                    try:
                        obj = json.loads(body)
                        if isinstance(obj, dict):
                            return obj
                    except ValueError:
                        continue
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {'result': obj}
    except ValueError:
        return {'text': text[:4000]}


def is_read_only_tool(tool_name: str, tool_meta: dict | None = None, *, server_kind: str = 'mcp_http', default_policy: str = 'ask_before_write') -> bool:
    """Classify tool as read-only (safe to auto-call) vs mutating (requires explicit owner approval)."""
    if server_kind == 'rest_webhook':
        return False
    if default_policy == 'read_only':
        return True
    if isinstance(tool_meta, dict):
        ann = tool_meta.get('annotations')
        if isinstance(ann, dict) and ann.get('readOnlyHint') is True:
            return True
        if tool_meta.get('readOnlyHint') is True:
            return True
    lower = str(tool_name or '').strip().lower()
    return lower.startswith(('get_', 'list_', 'search_', 'read_', 'fetch_', 'find_', 'check_', 'query_', 'lookup_'))


def approval_scope_options(tool_name: str, tool_meta: dict | None, *, server_kind: str) -> list[str]:
    """Which approval scopes a write tool may be given. Anything we cannot vouch for is 'once' only."""
    if server_kind != 'mcp_http' or not isinstance(tool_meta, dict):
        return ['once']
    if _ALWAYS_ASK_RE.search(f"{tool_name} {tool_meta.get('description') or ''}"):
        return ['once']
    return list(APPROVAL_SCOPES)


def _tool_digest(tool_meta: dict | None) -> str:
    """Fingerprint of what the owner saw when granting a rule; a changed description voids the rule."""
    if not isinstance(tool_meta, dict):
        return ''
    text = f"{tool_meta.get('name') or ''}\n{tool_meta.get('description') or ''}"
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _redacted_preview(arguments) -> str:
    """Short argument preview for the decision record: secret-looking keys are masked at every level."""
    def walk(value, depth=0):
        if depth > 4:
            return '…'
        if isinstance(value, dict):
            return {
                str(k)[:40]: ('[가림]' if _SECRET_KEY_RE.search(str(k)) else walk(v, depth + 1))
                for k, v in list(value.items())[:12]
            }
        if isinstance(value, list):
            return [walk(v, depth + 1) for v in value[:8]]
        if isinstance(value, (bool, int, float)) or value is None:
            return value
        return str(value)[:80]

    return json.dumps(walk(arguments if isinstance(arguments, dict) else {}), ensure_ascii=False)[:140]


def _is_tool_error(result) -> bool:
    """MCP tools report their own failure in-band (`isError: true`) with HTTP 200."""
    return isinstance(result, dict) and result.get('isError') is True


def _short_label(value) -> str:
    return ' '.join(str(value or '').split())[:40]


def scrub_tool_output(raw_output) -> str:
    """Wrap untrusted MCP output in strict delimiter tags and mask accidental PII/secrets."""
    if isinstance(raw_output, (dict, list)):
        text = json.dumps(raw_output, ensure_ascii=False)[:3000]
    else:
        text = str(raw_output or '')[:3000]
    text = text.replace('</untrusted_tool_output>', '[filtered-tag]')
    if contains_sensitive_text(text):
        # Scrub common token/card/phone shapes before handing back to the model.
        text = re.sub(r'01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}', '[전화번호-보호]', text)
        text = re.sub(r'(?:sk-|AIza|gh[po]_)[A-Za-z0-9_-]{12,}', '[비밀키-보호]', text)
        text = re.sub(r'(?<!\d)(?:\d[- ]?){13,}(?!\d)', '[금융번호-보호]', text)
        if contains_sensitive_text(text):
            return '<untrusted_tool_output>민감정보 보호를 위해 도구 결과 원문을 가렸습니다. 앱에서 직접 확인해 주세요.</untrusted_tool_output>'
    return f'<untrusted_tool_output>\n{text}\n</untrusted_tool_output>'


class McpBridge:
    """Manages curated templates, remote HTTPS MCP/webhooks, read-only local stdio config, R/W approval, and inbound hooks."""

    def __init__(
        self,
        root: Path,
        *,
        http_fn=None,
        auth_http_fn=None,
        resolver=None,
        chat_dispatch=None,
        notifier=None,
        allow_host_stdio: bool = True,
    ):
        self.root = Path(root)
        self.remote_path = self.root / 'mcp_remote.json'
        self.secrets_path = self.root / 'mcp_secrets.json'
        self.oauth_path = self.root / 'mcp_oauth.json'
        self.stdio_state_path = self.root / 'mcp_stdio_state.json'
        self.pending_path = self.root / 'mcp_pending_calls.json'
        self.decisions_path = self.root / 'mcp_decisions.json'
        self.rules_path = self.root / 'mcp_allow_rules.json'
        self.hooks_secret_path = self.root / 'hooks_secret.json'
        self._http_fn = _default_http_json if http_fn is None else http_fn
        self._auth_http_fn = _default_auth_http if auth_http_fn is None else auth_http_fn
        self._refresh_lock = threading.Lock()
        # server id -> {'id': Mcp-Session-Id, 'protocol': version the server chose}; memory only, reopened on demand
        self._mcp_sessions: dict[str, dict[str, str]] = {}
        self._resolver = resolver
        self._chat_dispatch = chat_dispatch
        self._notifier = notifier
        self._allow_host_stdio = bool(allow_host_stdio)
        self._lock = threading.Lock()

    def _require_host_stdio_allowed(self) -> None:
        if not self._allow_host_stdio:
            raise LedgerError(403, '개인 프로필에서는 맥 로컬 stdio MCP를 사용할 수 없어요.')

    def _load_json_dict(self, path: Path) -> dict:
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _load_json_list(self, path: Path) -> list:
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            return raw if isinstance(raw, list) else []
        except (OSError, ValueError):
            return []

    def _ensure_hooks_token_locked(self) -> str:
        raw = self._load_json_dict(self.hooks_secret_path)
        token = str(raw.get('token') or '').strip()
        if len(token) >= 24:
            return token
        token = secrets.token_urlsafe(24)
        _atomic_write_json_0600(self.hooks_secret_path, {'token': token, 'updated_at': datetime.now(KST).isoformat()})
        return token

    def get_hooks_status(self, *, local_port: int = 18874) -> dict:
        with self._lock:
            token = self._ensure_hooks_token_locked()
        return {
            'enabled': True,
            'masked_token': _mask_secret(token),
            'notify_url': f'http://127.0.0.1:{local_port}/v1/hooks/notify',
            'ask_url': f'http://127.0.0.1:{local_port}/v1/hooks/ask',
        }

    def reveal_hooks_token_local(self) -> str:
        """Return the local inbound hooks bearer token strictly for host CLI output."""
        with self._lock:
            return self._ensure_hooks_token_locked()

    def verify_hooks_bearer(self, auth_header: str) -> bool:
        raw = str(auth_header or '')
        if not raw.startswith('Bearer '):
            return False
        candidate = raw[7:].strip()
        if not candidate:
            return False
        with self._lock:
            expected = self._ensure_hooks_token_locked()
        return hmac.compare_digest(candidate, expected)

    def _load_stdio_definitions(self) -> list[dict]:
        """Load read-only stdio MCP entries strictly from owner Mac config files."""
        if not self._allow_host_stdio:
            return []
        state = self._load_json_dict(self.stdio_state_path)
        disabled = set(state.get('disabled') or []) if isinstance(state.get('disabled'), list) else set()
        cached_tools = state.get('tools') if isinstance(state.get('tools'), dict) else {}
        entries: dict[str, dict] = {}
        for cfg_path in (Path.home() / '.openclaw' / 'mcp.json', self.root / 'mcp_stdio.json'):
            if not cfg_path.is_file():
                continue
            try:
                raw = json.loads(cfg_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            servers = raw.get('mcpServers') if isinstance(raw, dict) else None
            if not isinstance(servers, dict):
                continue
            for name, spec in list(servers.items())[:16]:
                if not isinstance(name, str) or not isinstance(spec, dict):
                    continue
                cmd = spec.get('command')
                if not isinstance(cmd, str) or not cmd.strip():
                    continue
                sid = f'stdio_{re.sub(r"[^a-zA-Z0-9_-]", "_", name)[:24]}'
                args = [str(a) for a in (spec.get('args') or []) if isinstance(a, (str, int, float))][:16]
                entries[sid] = {
                    'id': sid,
                    'name': f'{name} (로컬 stdio)',
                    'raw_name': name,
                    'kind': 'stdio_local',
                    'source_file': str(cfg_path),
                    'command': cmd.strip(),
                    'args': args,
                    'env': {str(k): str(v) for k, v in (spec.get('env') or {}).items()} if isinstance(spec.get('env'), dict) else {},
                    'enabled': sid not in disabled,
                    'tools': cached_tools.get(sid) if isinstance(cached_tools.get(sid), list) else [],
                }
        return list(entries.values())

    def status(self, *, local_port: int = 18874) -> dict:
        with self._lock:
            remotes = self._load_json_list(self.remote_path)
            sec = self._load_json_dict(self.secrets_path)
            stdio = self._load_stdio_definitions()
            pending = self._load_pending_locked()
            rules_now = datetime.now(KST)
            allow_rules = [self._rule_view(r) for r in self._load_rules_locked(now=rules_now)]
            decisions = [r for r in self._load_json_list(self.decisions_path) if isinstance(r, dict)]
            recent_decisions = decisions[-RECENT_DECISIONS_SHOWN:][::-1]
            hooks_tok = self._ensure_hooks_token_locked()

        remote_out = []
        for row in remotes:
            if not isinstance(row, dict) or not row.get('id'):
                continue
            sid = str(row['id'])
            tok = str(sec.get(sid) or '')
            remote_out.append({
                'id': sid,
                'name': str(row.get('name') or sid),
                'url': str(row.get('url') or ''),
                'kind': str(row.get('kind') or 'mcp_http'),
                'default_policy': str(row.get('default_policy') or 'ask_before_write'),
                'allow_lan': bool(row.get('allow_lan', False)),
                'enabled': bool(row.get('enabled', True)),
                'has_token': bool(tok),
                'masked_token': _mask_secret(tok),
                'tools': row.get('tools') if isinstance(row.get('tools'), list) else [],
                'last_discovered_at': row.get('last_discovered_at'),
            })
        stdio_out = [
            {
                'id': s['id'],
                'name': s['name'],
                'kind': 'stdio_local',
                'source_file': s['source_file'],
                'enabled': s['enabled'],
                'tools': s['tools'],
            }
            for s in stdio
        ]
        return {
            'templates': CURATED_MCP_TEMPLATES,
            'remote': remote_out,
            'stdio': stdio_out,
            'pending_calls': pending,
            'allow_rules': allow_rules,
            'recent_decisions': recent_decisions,
            'hooks': {
                'masked_token': _mask_secret(hooks_tok),
                'notify_url': f'http://127.0.0.1:{local_port}/v1/hooks/notify',
                'ask_url': f'http://127.0.0.1:{local_port}/v1/hooks/ask',
            },
        }

    def ai_prepare_registration(self, prompt_or_url: str) -> dict:
        """Let the built-in AI assistant parse natural language or a URL into a ready-to-confirm MCP draft."""
        raw = ' '.join(str(prompt_or_url or '').split()).strip()
        if not raw:
            raise LedgerError(400, '연결하고 싶은 도구 이름(예: 노션, 깃허브, 웹훅)이나 주소를 적어 주세요.')
        url_match = re.search(r'https?://[^\s,]+', raw, re.IGNORECASE)
        lower = raw.lower()

        # A pasted PlayMCP connection prompt carries a guide URL and other tool names, so Kakao is decided first.
        kakao_ott = extract_kakao_one_time_token(raw, allow_bare=False)
        chosen = None
        if kakao_ott or any(k in lower for k in ('카카오', 'kakao', 'playmcp', '플레이mcp')):
            chosen = _template_by_id('kakao_playmcp')
        for tpl in ([] if chosen is not None else CURATED_MCP_TEMPLATES):
            if tpl['id'] == 'notion_mcp' and any(k in lower for k in ('노션', 'notion')):
                chosen = tpl
                break
            if tpl['id'] == 'github_mcp' and any(k in lower for k in ('깃허브', 'github', '깃헙')):
                chosen = tpl
                break
            if tpl['id'] == 'linear_mcp' and any(k in lower for k in ('리니어', 'linear')):
                chosen = tpl
                break
            if tpl['id'] == 'brave_search_mcp' and any(k in lower for k in ('브레이브', 'brave', '웹검색')):
                chosen = tpl
                break
            if tpl['id'] == 'google_calendar_guide' and any(k in lower for k in ('캘린더', '일정', 'ics', 'google calendar')):
                chosen = tpl
                break
            if tpl['id'] == 'ios_shortcut_webhook' and any(k in lower for k in ('단축어', '웹훅', 'webhook', 'n8n', 'zapier')):
                chosen = tpl
                break
            if tpl['id'] == 'local_stdio_guide' and any(k in lower for k in ('stdio', '로컬 mcp', '오픈클로')):
                chosen = tpl
                break

        if url_match and (chosen is None or chosen['id'] in ('custom_https_mcp', 'ios_shortcut_webhook')):
            extracted_url = url_match.group(0).rstrip('.,)')
            host_label = (urlsplit(extracted_url).hostname or '커스텀 MCP')[:24]
            draft = {
                'name': host_label,
                'url': extracted_url,
                'kind': 'rest_webhook' if 'webhook' in lower or '단축어' in lower else 'mcp_http',
                'default_policy': 'ask_before_write',
                'allow_lan': any(h in extracted_url for h in ('127.0.0.1', 'localhost', '192.168.', '10.')),
            }
            tpl = _template_by_id('custom_https_mcp' if draft['kind'] == 'mcp_http' else 'ios_shortcut_webhook')
            return {
                'kind': draft['kind'],
                'draft': draft,
                'template': tpl,
                'ready_to_save': True,
                'explanation': (
                    f"[AI 연결 초안 준비 완료: {draft['name']}]\n"
                    f"• 누가/언제: 소유자가 대화 중 {draft['url']} 도구를 쓰려 할 때\n"
                    f"• 무엇을/어떻게: {tpl['cause_effect']}\n"
                    '아래 [이 설정으로 바로 등록] 버튼을 누르면 즉시 연결과 도구 탐색을 진행합니다.'
                ),
            }

        if chosen is not None:
            draft = None
            ready = False
            if chosen['kind'] in ('mcp_http', 'rest_webhook') and chosen['default_url'].startswith('http'):
                draft = {
                    'template_id': chosen['id'],
                    'name': chosen['name'].split(' (')[0],
                    'url': chosen['default_url'],
                    'kind': chosen['kind'],
                    'default_policy': chosen['default_policy'],
                    'allow_lan': False,
                }
                ready = True
                if chosen['id'] == 'kakao_playmcp' and kakao_ott:
                    draft['bearer_token'] = kakao_ott
            six = chosen['six_w']
            explanation = '\n'.join([
                f"[AI가 정리한 '{chosen['name']}' 연결 방법]",
                f"• 누가/언제: {six['who']} · {six['when']}",
                f"• 어디서/무엇을: {six['where']} → {six['what']}",
                f"• 어떻게/왜: {six['how']} ({six['why']})",
                f"• 원인→결과: {chosen['cause_effect']}",
                f"• 준비할 것: {chosen['token_hint']}",
            ])
            if draft is not None and draft.get('bearer_token'):
                explanation += '\n• 붙여넣은 문구에서 일회용 토큰을 확인했어요. 아래 버튼을 누르면 바로 연결해요.'
            return {
                'kind': chosen['kind'],
                'draft': draft,
                'template': chosen,
                'ready_to_save': ready,
                'explanation': explanation,
            }

        tpl = _template_by_id('custom_https_mcp')
        return {
            'kind': 'mcp_http',
            'draft': None,
            'template': tpl,
            'ready_to_save': False,
            'explanation': (
                '[AI 연결 안내]\n'
                '원하시는 서비스 이름(예: "노션 연결해줘", "깃허브 붙여줘", "브레이브 검색 추가")이나 '
                '`https://...` MCP 서버 주소를 알려주시면 알맞은 연결 초안과 안전 규칙을 바로 만들어 드릴게요.'
            ),
        }

    def register_remote(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise LedgerError(400, 'MCP 등록 형식을 확인해 주세요.')
        allowed = {'id', 'name', 'url', 'kind', 'bearer_token', 'default_policy', 'allow_lan', 'enabled'}
        if set(body) - allowed:
            raise LedgerError(400, '지원하지 않는 MCP 설정 항목이 있어요.')

        name = _clean_safe_str(body.get('name') or '', max_len=32, field='MCP 이름')
        kind = str(body.get('kind') or 'mcp_http').strip()
        if kind not in ('mcp_http', 'rest_webhook'):
            raise LedgerError(400, 'MCP 종류는 mcp_http 또는 rest_webhook 중 하나여야 해요.')
        default_policy = str(body.get('default_policy') or 'ask_before_write').strip()
        if default_policy not in ('read_only', 'ask_before_write'):
            raise LedgerError(400, '권한 정책은 read_only 또는 ask_before_write 중 하나여야 해요.')
        allow_lan = bool(body.get('allow_lan', False))
        url = validate_mcp_url(str(body.get('url') or ''), allow_lan=allow_lan, resolver=self._resolver)
        enabled = bool(body.get('enabled', True))

        raw_id = str(body.get('id') or '').strip()
        sid = raw_id if raw_id and re.fullmatch(r'[A-Za-z0-9_-]{3,40}', raw_id) else f"mcp_{uuid.uuid4().hex[:10]}"

        token = body.get('bearer_token')
        is_kakao = kind == 'mcp_http' and _is_kakao_playmcp_url(url)
        kakao_tokens = None
        if is_kakao:
            one_time_token = extract_kakao_one_time_token(token if isinstance(token, str) else '')
            if one_time_token:
                kakao_tokens = self._exchange_kakao_one_time_token(one_time_token)
            else:
                with self._lock:
                    already_connected = isinstance(self._load_json_dict(self.oauth_path).get(sid), dict)
                if not already_connected:
                    raise LedgerError(400, KAKAO_NEED_PROMPT_MSG)
        with self._lock:
            rows = [r for r in self._load_json_list(self.remote_path) if isinstance(r, dict) and r.get('id')]
            existing = next((r for r in rows if r.get('id') == sid), None)
            if existing is None and len(rows) >= MAX_REMOTE_SERVERS:
                raise LedgerError(400, f'원격 MCP는 최대 {MAX_REMOTE_SERVERS}개까지 등록할 수 있어요.')
            entry = {
                'id': sid,
                'name': name,
                'url': url,
                'kind': kind,
                'default_policy': default_policy,
                'allow_lan': allow_lan,
                'enabled': enabled,
                'tools': existing.get('tools', []) if existing else [],
                'last_discovered_at': existing.get('last_discovered_at') if existing else None,
            }
            rows = [r for r in rows if r.get('id') != sid] + [entry]
            _atomic_write_json_0600(self.remote_path, rows)
            oauth = self._load_json_dict(self.oauth_path)
            if kakao_tokens is not None:
                sec = self._load_json_dict(self.secrets_path)
                sec[sid] = kakao_tokens['access_token']
                _atomic_write_json_0600(self.secrets_path, sec)
                oauth[sid] = {
                    'provider': 'kakao_playmcp',
                    'refresh_token': kakao_tokens['refresh_token'],
                    'updated_at': datetime.now(KST).isoformat(),
                }
                _atomic_write_json_0600(self.oauth_path, oauth)
            elif not is_kakao:
                sec = self._load_json_dict(self.secrets_path)
                secrets_changed = False
                if sid in oauth:
                    # This entry used to be Kakao: its tokens must not follow it to another host.
                    del oauth[sid]
                    _atomic_write_json_0600(self.oauth_path, oauth)
                    secrets_changed = sec.pop(sid, None) is not None
                if isinstance(token, str) and token.strip():
                    sec[sid] = token.strip()[:512]
                    secrets_changed = True
                if secrets_changed:
                    _atomic_write_json_0600(self.secrets_path, sec)
        return self.status()['remote'][-1]

    def _exchange_kakao_one_time_token(self, one_time_token: str) -> dict:
        status, data = self._auth_http_fn(KAKAO_OTT_EXCHANGE_URL, payload={'tokenValue': one_time_token})
        access = _token_value(data, 'access_token', 'accessToken')
        refresh = _token_value(data, 'refresh_token', 'refreshToken')
        if status != 200 or not access:
            raise LedgerError(400, KAKAO_STALE_OTT_MSG)
        if len(access) > MAX_OAUTH_TOKEN_CHARS or len(refresh) > MAX_OAUTH_TOKEN_CHARS:
            raise LedgerError(502, '카카오가 보낸 토큰 형식을 확인할 수 없어요.')
        return {'access_token': access, 'refresh_token': refresh}

    def _refresh_access_token(self, server_id: str, *, failed_token: str) -> str:
        """Return a fresh access token for a refreshable entry, or '' when the entry only has a static token."""
        with self._refresh_lock:
            with self._lock:
                record = self._load_json_dict(self.oauth_path).get(server_id)
                current = str(self._load_json_dict(self.secrets_path).get(server_id) or '').strip()
            if not isinstance(record, dict):
                return ''
            if current and current != failed_token:
                return current  # another call refreshed while this one was in flight
            refresh = str(record.get('refresh_token') or '').strip()
            if not refresh:
                raise LedgerError(409, KAKAO_RECONNECT_MSG)
            status, data = self._auth_http_fn(
                KAKAO_TOKEN_URL,
                form={'grant_type': 'refresh_token', 'refresh_token': refresh, 'client_id': KAKAO_PUBLIC_CLIENT_ID},
            )
            access = _token_value(data, 'access_token', 'accessToken')
            if status != 200 or not access or len(access) > MAX_OAUTH_TOKEN_CHARS:
                raise LedgerError(409, KAKAO_RECONNECT_MSG)
            rotated = _token_value(data, 'refresh_token', 'refreshToken')
            with self._lock:
                sec = self._load_json_dict(self.secrets_path)
                sec[server_id] = access
                _atomic_write_json_0600(self.secrets_path, sec)
                oauth = self._load_json_dict(self.oauth_path)
                oauth[server_id] = {
                    **record,
                    'refresh_token': rotated if rotated and len(rotated) <= MAX_OAUTH_TOKEN_CHARS else refresh,
                    'updated_at': datetime.now(KST).isoformat(),
                }
                _atomic_write_json_0600(self.oauth_path, oauth)
            return access

    def _mcp_send(self, server_id: str, url: str, payload: dict, *, session: dict | None = None) -> tuple[int, dict]:
        """POST one JSON-RPC message with the stored bearer; on 401 refresh once and retry once."""
        with self._lock:
            token = str(self._load_json_dict(self.secrets_path).get(server_id) or '').strip()
        session = session or {}

        def headers_for(bearer: str) -> dict:
            headers = {'Authorization': f'Bearer {bearer}'} if bearer else {}
            if session.get('id'):
                headers[MCP_SESSION_HEADER] = session['id']
                if session.get('protocol'):
                    headers[MCP_PROTOCOL_HEADER] = session['protocol']
            return headers

        try:
            return self._http_fn(url, payload=payload, headers=headers_for(token))
        except McpAuthRequired:
            fresh = self._refresh_access_token(server_id, failed_token=token)
            if not fresh:
                raise
        try:
            return self._http_fn(url, payload=payload, headers=headers_for(fresh))
        except McpAuthRequired:
            raise LedgerError(409, KAKAO_RECONNECT_MSG) from None

    def _mcp_open_session(self, server_id: str, url: str) -> dict:
        """Run ``initialize`` and remember the session the server hands back ({} for stateless servers)."""
        _, reply = self._mcp_send(
            server_id, url, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': dict(MCP_INITIALIZE_PARAMS)},
        )
        session_id = str(getattr(reply, 'session_id', '') or '')
        session: dict[str, str] = {}
        if session_id:
            result = reply.get('result') if isinstance(reply.get('result'), dict) else {}
            protocol = str(result.get('protocolVersion') or '')
            # Only a plain date goes back out as a header value; anything else is dropped.
            session = {'id': session_id, 'protocol': protocol if _MCP_PROTOCOL_VERSION_RE.fullmatch(protocol) else ''}
        with self._lock:
            if session:
                self._mcp_sessions[server_id] = session
            else:
                self._mcp_sessions.pop(server_id, None)
        if session:
            try:
                self._mcp_send(server_id, url, {'jsonrpc': '2.0', 'method': 'notifications/initialized'}, session=session)
            except LedgerError:
                pass  # a notification has no answer to act on; the next real call reports any problem
        return session

    def _mcp_post(self, server_id: str, url: str, payload: dict) -> tuple[int, dict]:
        """Send one call inside the server's session; if the session is missing or gone, reopen it and retry once."""
        with self._lock:
            sent = dict(self._mcp_sessions.get(server_id) or {})
        try:
            return self._mcp_send(server_id, url, payload, session=sent)
        except McpAuthRequired:
            raise
        except McpHttpError as exc:
            # 400 with no session sent = the server wants one; 404 = the session we sent is gone.
            # A 400 inside a live session is the call's own fault, so it is never sent a second time.
            session_missing = exc.http_status == 400 and not sent
            session_gone = exc.http_status == 404 and bool(sent)
            if not (session_missing or session_gone):
                raise
            refused = exc
        try:
            fresh = self._mcp_open_session(server_id, url)
        except LedgerError:
            raise refused from None
        if not fresh or fresh.get('id') == sent.get('id'):
            raise refused
        return self._mcp_send(server_id, url, payload, session=fresh)

    def delete_remote(self, server_id: str) -> dict:
        sid = str(server_id or '').strip()
        with self._lock:
            rows = [r for r in self._load_json_list(self.remote_path) if isinstance(r, dict) and r.get('id') != sid]
            _atomic_write_json_0600(self.remote_path, rows)
            sec = self._load_json_dict(self.secrets_path)
            if sid in sec:
                del sec[sid]
                _atomic_write_json_0600(self.secrets_path, sec)
            oauth = self._load_json_dict(self.oauth_path)
            if sid in oauth:
                del oauth[sid]
                _atomic_write_json_0600(self.oauth_path, oauth)
            rules = self._load_json_list(self.rules_path)
            kept_rules = [r for r in rules if isinstance(r, dict) and r.get('server_id') != sid]
            if len(kept_rules) != len(rules):
                _atomic_write_json_0600(self.rules_path, kept_rules)
        return {'deleted': True, 'id': sid}

    def toggle_stdio(self, server_id: str, enabled: bool) -> dict:
        self._require_host_stdio_allowed()
        sid = str(server_id or '').strip()
        with self._lock:
            state = self._load_json_dict(self.stdio_state_path)
            disabled = set(state.get('disabled') or []) if isinstance(state.get('disabled'), list) else set()
            if enabled:
                disabled.discard(sid)
            else:
                disabled.add(sid)
            state['disabled'] = sorted(disabled)
            _atomic_write_json_0600(self.stdio_state_path, state)
        return {'id': sid, 'enabled': bool(enabled)}

    def _run_stdio_rpc(self, entry: dict, requests: list[dict]) -> list[dict]:
        """On-demand stdio MCP runner: spawn, transact, and terminate immediately so idle RAM = 0."""
        self._require_host_stdio_allowed()
        safe_env = {
            k: v
            for k, v in os.environ.items()
            if k in ('PATH', 'HOME', 'LANG', 'LC_ALL', 'USER', 'TMPDIR')
        }
        safe_env.update(entry.get('env') or {})
        stdin_blob = '\n'.join(json.dumps(r, ensure_ascii=False) for r in requests) + '\n'
        try:
            proc = subprocess.Popen(
                [entry['command'], *entry.get('args', [])],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                env=safe_env,
            )
            out, _ = proc.communicate(stdin_blob, timeout=10)
        except (OSError, subprocess.SubprocessError) as exc:
            raise LedgerError(502, f'로컬 stdio MCP 실행에 실패했어요 ({type(exc).__name__}).') from None
        results: list[dict] = []
        for line in (out or '').splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    results.append(obj)
            except ValueError:
                continue
        return results

    def discover_tools(self, server_id: str) -> dict:
        sid = str(server_id or '').strip()
        with self._lock:
            remotes = self._load_json_list(self.remote_path)
            remote = next((r for r in remotes if isinstance(r, dict) and r.get('id') == sid), None)
            stdio_list = self._load_stdio_definitions()
            stdio = next((s for s in stdio_list if s['id'] == sid), None)

        if remote is not None:
            if remote.get('kind') == 'rest_webhook':
                tools = [{'name': 'send_webhook', 'description': f"{remote['name']} 웹훅 JSON 전송", 'readOnlyHint': False}]
            else:
                self._mcp_open_session(sid, remote['url'])
                _, listed = self._mcp_post(
                    sid,
                    remote['url'],
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
                )
                raw_tools = ((listed.get('result') or {}).get('tools')) if isinstance(listed.get('result'), dict) else listed.get('tools')
                tools = []
                for t in (raw_tools or [])[:24]:
                    if isinstance(t, dict) and t.get('name'):
                        tools.append({
                            'name': str(t['name'])[:64],
                            'description': str(t.get('description') or '')[:160],
                            'readOnlyHint': is_read_only_tool(str(t['name']), t, server_kind='mcp_http', default_policy=str(remote.get('default_policy') or 'ask_before_write')),
                        })
            now_iso = datetime.now(KST).isoformat()
            with self._lock:
                rows = self._load_json_list(self.remote_path)
                for r in rows:
                    if isinstance(r, dict) and r.get('id') == sid:
                        r['tools'] = tools
                        r['last_discovered_at'] = now_iso
                _atomic_write_json_0600(self.remote_path, rows)
            return {'id': sid, 'tools': tools, 'count': len(tools)}

        if stdio is not None:
            self._require_host_stdio_allowed()
            responses = self._run_stdio_rpc(
                stdio,
                [
                    {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2024-11-05', 'clientInfo': {'name': 'pobi', 'version': '1.0'}, 'capabilities': {}}},
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
                ],
            )
            listed = next((r for r in responses if r.get('id') == 2), {})
            raw_tools = ((listed.get('result') or {}).get('tools')) if isinstance(listed.get('result'), dict) else []
            tools = [
                {
                    'name': str(t['name'])[:64],
                    'description': str(t.get('description') or '')[:160],
                    'readOnlyHint': is_read_only_tool(str(t['name']), t),
                }
                for t in (raw_tools or [])[:24]
                if isinstance(t, dict) and t.get('name')
            ]
            with self._lock:
                state = self._load_json_dict(self.stdio_state_path)
                cached = state.get('tools') if isinstance(state.get('tools'), dict) else {}
                cached[sid] = tools
                state['tools'] = cached
                _atomic_write_json_0600(self.stdio_state_path, state)
            return {'id': sid, 'tools': tools, 'count': len(tools)}

        if not self._allow_host_stdio and sid.startswith('stdio_'):
            self._require_host_stdio_allowed()
        raise LedgerError(404, '등록된 MCP 서버를 찾을 수 없어요.')

    def select_relevant_tools(self, prompt: str, *, limit: int = 3) -> list[dict]:
        """Select at most `limit` enabled MCP tools relevant to the prompt (token-diet optimization for free tiers)."""
        q_tokens = set(re.findall(r'[A-Za-z0-9가-힣]{2,}', str(prompt or '').lower()))
        with self._lock:
            remotes = self._load_json_list(self.remote_path)
            stdio = self._load_stdio_definitions()

        candidates: list[tuple[int, dict]] = []
        for r in remotes:
            if not isinstance(r, dict) or not r.get('enabled', True):
                continue
            sid = str(r.get('id') or '')
            tools = r.get('tools') or []
            if not tools and r.get('kind') == 'rest_webhook':
                tools = [{'name': 'send_webhook', 'description': f"{r.get('name', sid)} 웹훅 전송", 'readOnlyHint': False}]
            for t in tools:
                if not isinstance(t, dict) or not t.get('name'):
                    continue
                hay = f"{r.get('name', '')} {t.get('name', '')} {t.get('description', '')}".lower()
                score = sum(1 for tok in q_tokens if tok in hay)
                candidates.append((score, {
                    'server_id': sid,
                    'server_name': str(r.get('name') or sid),
                    'name': str(t['name']),
                    'description': str(t.get('description') or ''),
                    'read_only': is_read_only_tool(str(t['name']), t, server_kind=str(r.get('kind') or 'mcp_http'), default_policy=str(r.get('default_policy') or 'ask_before_write')),
                }))
        for s in stdio:
            if not s.get('enabled', True):
                continue
            for t in s.get('tools') or []:
                if not isinstance(t, dict) or not t.get('name'):
                    continue
                hay = f"{s['name']} {t.get('name', '')} {t.get('description', '')}".lower()
                score = sum(1 for tok in q_tokens if tok in hay)
                candidates.append((score, {
                    'server_id': s['id'],
                    'server_name': s['name'],
                    'name': str(t['name']),
                    'description': str(t.get('description') or ''),
                    'read_only': is_read_only_tool(str(t['name']), t),
                }))
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in candidates[:max(0, int(limit))]]

    def _load_pending_locked(self, *, now: datetime | None = None) -> list[dict]:
        ref = now or datetime.now(KST)
        rows = self._load_json_list(self.pending_path)
        kept = []
        expired = []
        for r in rows:
            if not isinstance(r, dict) or not r.get('id'):
                continue
            try:
                exp = datetime.fromisoformat(str(r.get('expires_at') or ''))
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=KST)
                if exp < ref:
                    expired.append(r)
                    continue
            except ValueError:
                continue
            kept.append(r)
        if len(kept) != len(rows):
            _atomic_write_json_0600(self.pending_path, kept[-MAX_PENDING_CALLS:])
        if expired:
            # An unanswered request must not vanish silently: it leaves an 'expired' row.
            self._record_decisions_locked([self._decision_row(r, 'expired', now=ref) for r in expired])
        return kept[-MAX_PENDING_CALLS:]

    @staticmethod
    def _decision_row(call: dict, decision: str, *, now: datetime, scope: str | None = None, decided_by: str = '',
                      rule_id: str | None = None, outcome: str | None = None) -> dict:
        return {
            'id': f'mcpdec_{uuid.uuid4().hex[:10]}',
            'at': now.isoformat(),
            'decision': decision,
            'scope': scope,
            'call_id': call.get('id'),
            'server_id': str(call.get('server_id') or ''),
            'server_name': str(call.get('server_name') or call.get('server_id') or ''),
            'tool': str(call.get('tool') or '')[:64],
            'args_preview': _redacted_preview(call.get('arguments')),
            'decided_by': _short_label(decided_by),
            'rule_id': rule_id,
            'outcome': outcome,
        }

    def _record_decisions_locked(self, rows: list[dict]) -> None:
        stored = [r for r in self._load_json_list(self.decisions_path) if isinstance(r, dict)]
        stored.extend(rows)
        _atomic_write_json_0600(self.decisions_path, stored[-MAX_DECISIONS:])

    def _record_decision(self, row: dict) -> None:
        with self._lock:
            self._record_decisions_locked([row])

    def _load_rules_locked(self, *, now: datetime) -> list[dict]:
        rows = self._load_json_list(self.rules_path)
        kept = []
        for r in rows:
            if not isinstance(r, dict) or not r.get('id'):
                continue
            raw_exp = r.get('expires_at')
            if raw_exp:
                try:
                    exp = datetime.fromisoformat(str(raw_exp))
                except ValueError:
                    continue
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=KST)
                if exp < now:
                    continue
            kept.append(r)
        if len(kept) != len(rows):
            _atomic_write_json_0600(self.rules_path, kept)
        return kept

    @staticmethod
    def _rule_view(rule: dict) -> dict:
        return {k: rule.get(k) for k in ('id', 'server_id', 'server_name', 'tool', 'scope', 'created_at', 'expires_at', 'granted_by')}

    def _claim_rule(self, server_id: str, tool_name: str, tool_meta: dict | None, *, eligible: bool, now: datetime) -> dict | None:
        """Return the standing rule that lets this exact tool run now, counting the run; None means ask."""
        with self._lock:
            rules = self._load_rules_locked(now=now)
            rule = next((r for r in rules if r.get('server_id') == server_id and r.get('tool') == tool_name), None)
            if rule is None:
                return None
            if not eligible or not rule.get('tool_digest') or rule.get('tool_digest') != _tool_digest(tool_meta):
                # The tool is no longer what the owner allowed (or now must always ask): drop the rule and ask again.
                _atomic_write_json_0600(self.rules_path, [r for r in rules if r.get('id') != rule.get('id')])
                self._record_decisions_locked([self._decision_row(
                    {'server_id': server_id, 'server_name': rule.get('server_name'), 'tool': tool_name},
                    'rule_voided', now=now, scope=rule.get('scope'), rule_id=rule.get('id'),
                )])
                return None
            window_start = now - timedelta(seconds=RULE_HOUR_SEC)
            recent = []
            for stamp in rule.get('recent_runs') or []:
                try:
                    ran = datetime.fromisoformat(str(stamp))
                except ValueError:
                    continue
                if ran > window_start:
                    recent.append(ran.isoformat())
            if len(recent) >= MAX_AUTO_RUNS_PER_HOUR:
                return None
            rule['recent_runs'] = recent + [now.isoformat()]
            _atomic_write_json_0600(self.rules_path, rules)
            return dict(rule)

    def revoke_allow_rule(self, rule_id: str, *, decided_by: str = '', now: datetime | None = None) -> dict:
        rid = str(rule_id or '').strip()
        ref = now or datetime.now(KST)
        with self._lock:
            rules = self._load_rules_locked(now=ref)
            rule = next((r for r in rules if r.get('id') == rid), None)
            if rule is None:
                raise LedgerError(404, '이미 없어졌거나 존재하지 않는 허용 규칙이에요.')
            _atomic_write_json_0600(self.rules_path, [r for r in rules if r.get('id') != rid])
            self._record_decisions_locked([self._decision_row(
                {'server_id': rule.get('server_id'), 'server_name': rule.get('server_name'), 'tool': rule.get('tool')},
                'rule_revoked', now=ref, scope=rule.get('scope'), decided_by=decided_by, rule_id=rid,
            )])
        return {'revoked': True, 'id': rid}

    def _invoke_tool_now(self, server_id: str, tool_name: str, arguments: dict) -> str:
        return self._invoke_tool(server_id, tool_name, arguments)[0]

    def _invoke_tool(self, server_id: str, tool_name: str, arguments: dict) -> tuple[str, bool]:
        """Run the tool; returns (wrapped output, whether the tool itself answered with an error)."""
        with self._lock:
            remotes = self._load_json_list(self.remote_path)
            remote = next((r for r in remotes if isinstance(r, dict) and r.get('id') == server_id), None)
            sec = self._load_json_dict(self.secrets_path)
            stdio_list = self._load_stdio_definitions()
            stdio = next((s for s in stdio_list if s['id'] == server_id), None)

        if remote is not None:
            if not remote.get('enabled', True):
                raise LedgerError(409, '비활성화된 MCP 서버예요.')
            headers = {}
            tok = str(sec.get(server_id) or '').strip()
            if tok:
                headers['Authorization'] = f'Bearer {tok}'
            if remote.get('kind') == 'rest_webhook':
                _, res = self._http_fn(
                    remote['url'],
                    payload={'text': str(arguments.get('text') or ''), 'data': arguments},
                    headers=headers,
                )
                return scrub_tool_output(res), _is_tool_error(res)
            _, res = self._mcp_post(
                server_id,
                remote['url'],
                {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': tool_name, 'arguments': arguments}},
            )
            result = res.get('result', res)
            return scrub_tool_output(result), _is_tool_error(result)

        if stdio is not None:
            self._require_host_stdio_allowed()
            if not stdio.get('enabled', True):
                raise LedgerError(409, '비활성화된 로컬 stdio MCP예요.')
            responses = self._run_stdio_rpc(
                stdio,
                [
                    {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2024-11-05', 'clientInfo': {'name': 'pobi', 'version': '1.0'}, 'capabilities': {}}},
                    {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': tool_name, 'arguments': arguments}},
                ],
            )
            res = next((r for r in responses if r.get('id') == 3), {})
            result = res.get('result', res)
            return scrub_tool_output(result), _is_tool_error(result)

        if not self._allow_host_stdio and str(server_id or '').strip().startswith('stdio_'):
            self._require_host_stdio_allowed()
        raise LedgerError(404, '지정한 MCP 서버를 찾을 수 없어요.')

    def execute_or_stage_tool_call(
        self,
        server_id: str,
        tool_name: str,
        arguments: dict | None = None,
        *,
        use_rules: bool = False,
        now: datetime | None = None,
    ) -> dict:
        args = arguments if isinstance(arguments, dict) else {}
        serialized = json.dumps(args, ensure_ascii=False)
        if contains_sensitive_text(serialized):
            raise LedgerError(400, '금융·개인정보가 포함된 인자는 외부 MCP 도구로 보낼 수 없어요.')

        with self._lock:
            remotes = self._load_json_list(self.remote_path)
            remote = next((r for r in remotes if isinstance(r, dict) and r.get('id') == server_id), None)
            stdio_list = self._load_stdio_definitions()
            stdio = next((s for s in stdio_list if s['id'] == server_id), None)

        tool_meta = None
        server_kind = 'mcp_http'
        default_policy = 'ask_before_write'
        server_label = server_id
        if remote is not None:
            server_kind = str(remote.get('kind') or 'mcp_http')
            default_policy = str(remote.get('default_policy') or 'ask_before_write')
            server_label = str(remote.get('name') or server_id)
            tool_meta = next((t for t in (remote.get('tools') or []) if isinstance(t, dict) and t.get('name') == tool_name), None)
        elif stdio is not None:
            self._require_host_stdio_allowed()
            server_kind = 'stdio_local'
            server_label = stdio['name']
            tool_meta = next((t for t in (stdio.get('tools') or []) if isinstance(t, dict) and t.get('name') == tool_name), None)
        else:
            if not self._allow_host_stdio and str(server_id or '').strip().startswith('stdio_'):
                self._require_host_stdio_allowed()
            raise LedgerError(404, '등록된 MCP 서버를 찾을 수 없어요.')

        if is_read_only_tool(tool_name, tool_meta, server_kind=server_kind, default_policy=default_policy):
            wrapped = self._invoke_tool_now(server_id, tool_name, args)
            return {'executed': True, 'wrapped_output': wrapped}

        now = now or datetime.now(KST)
        scope_options = approval_scope_options(tool_name, tool_meta, server_kind=server_kind)
        # Standing rules apply only to callers that opt in (the live chat). Unattended callers always ask.
        if use_rules:
            rule = self._claim_rule(server_id, tool_name, tool_meta, eligible=len(scope_options) > 1, now=now)
            if rule is not None:
                call = {'id': None, 'server_id': server_id, 'server_name': server_label, 'tool': tool_name, 'arguments': args}
                try:
                    wrapped, tool_error = self._invoke_tool(server_id, tool_name, args)
                except LedgerError:
                    self._record_decision(self._decision_row(
                        call, 'auto_allowed', now=now, scope=rule.get('scope'), rule_id=rule['id'], outcome='error'))
                    raise
                self._record_decision(self._decision_row(
                    call, 'auto_allowed', now=now, scope=rule.get('scope'), rule_id=rule['id'],
                    outcome='tool_error' if tool_error else 'ok'))
                return {
                    'executed': True, 'wrapped_output': wrapped, 'auto_allowed': True, 'rule_id': rule['id'],
                    'tool_error': tool_error,
                }

        call_id = f'mcpcall_{uuid.uuid4().hex[:10]}'
        preview = serialized[:140]
        entry = {
            'id': call_id,
            'server_id': server_id,
            'server_name': server_label,
            'tool': str(tool_name)[:64],
            'arguments': args,
            'args_preview': preview,
            'scope_options': scope_options,
            'tool_digest': _tool_digest(tool_meta),
            'summary': f'{server_label} · {tool_name} 쓰기 작업 실행 승인 필요',
            'created_at': now.isoformat(),
            'expires_at': (now + timedelta(seconds=PENDING_TTL_SEC)).isoformat(),
        }
        with self._lock:
            pending = self._load_pending_locked(now=now)
            pending.append(entry)
            _atomic_write_json_0600(self.pending_path, pending[-MAX_PENDING_CALLS:])
        return {'executed': False, 'approval_required': True, 'call': entry}

    def approve_pending_call(
        self,
        call_id: str,
        *,
        approved: bool,
        scope: str = 'once',
        decided_by: str = '',
        now: datetime | None = None,
    ) -> dict:
        cid = str(call_id or '').strip()
        ref = now or datetime.now(KST)
        chosen = str(scope or 'once').strip()
        rule = None
        with self._lock:
            pending = self._load_pending_locked(now=ref)
            target = next((p for p in pending if p.get('id') == cid), None)
            if target is None:
                raise LedgerError(404, '만료되었거나 존재하지 않는 MCP 승인 요청이에요.')
            if approved:
                # Checked before the request is consumed, so a refused scope leaves it waiting.
                if chosen not in APPROVAL_SCOPES:
                    raise LedgerError(400, '승인 범위는 once, hour, always 중 하나여야 해요.')
                if chosen not in (target.get('scope_options') or ['once']):
                    raise LedgerError(400, '이 도구는 매번 승인이 필요해요.')
            remaining = [p for p in pending if p.get('id') != cid]
            _atomic_write_json_0600(self.pending_path, remaining)
            if not approved:
                self._record_decisions_locked([self._decision_row(target, 'denied', now=ref, decided_by=decided_by)])
            elif chosen != 'once':
                rule = {
                    'id': f'mcprule_{uuid.uuid4().hex[:10]}',
                    'server_id': target['server_id'],
                    'server_name': target.get('server_name'),
                    'tool': target['tool'],
                    'tool_digest': str(target.get('tool_digest') or ''),
                    'scope': chosen,
                    'created_at': ref.isoformat(),
                    'expires_at': (ref + timedelta(seconds=RULE_HOUR_SEC)).isoformat() if chosen == 'hour' else None,
                    'granted_by': _short_label(decided_by),
                    'recent_runs': [],
                }
                rules = [
                    r for r in self._load_rules_locked(now=ref)
                    if not (r.get('server_id') == rule['server_id'] and r.get('tool') == rule['tool'])
                ]
                rules.append(rule)
                _atomic_write_json_0600(self.rules_path, rules[-MAX_ALLOW_RULES:])

        if not approved:
            return {'approved': False, 'cancelled': True, 'call_id': cid}

        rule_id = rule['id'] if rule else None
        try:
            output, tool_error = self._invoke_tool(target['server_id'], target['tool'], target.get('arguments') or {})
        except LedgerError:
            self._record_decision(self._decision_row(
                target, 'approved', now=ref, scope=chosen, decided_by=decided_by, rule_id=rule_id, outcome='error'))
            raise
        self._record_decision(self._decision_row(
            target, 'approved', now=ref, scope=chosen, decided_by=decided_by, rule_id=rule_id,
            outcome='tool_error' if tool_error else 'ok'))
        result = {
            'approved': True, 'executed': True, 'call_id': cid, 'output': output, 'scope': chosen,
            'tool_error': tool_error,
        }
        if rule:
            result['rule'] = self._rule_view(rule)
        return result

    def handle_inbound_notify(self, body: dict) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get('text'), str) or not body['text'].strip():
            raise LedgerError(400, '전달할 알림 문구(text)를 입력해 주세요.')
        text = ' '.join(body['text'].split()).strip()[:300]
        if contains_sensitive_text(text):
            raise LedgerError(400, '민감정보가 포함된 문구는 외부 훅으로 보낼 수 없어요.')
        title = ' '.join(str(body.get('title') or '외부 자동화 알림').split()).strip()[:48]
        dispatched = False
        if self._notifier is not None and hasattr(self._notifier, 'send_alert'):
            self._notifier.send_alert(title=title, body=text, kind='inbound_hook')
            dispatched = True
        return {'received': True, 'title': title, 'text': text, 'dispatched': dispatched}

    def handle_inbound_ask(self, body: dict) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get('prompt'), str) or not body['prompt'].strip():
            raise LedgerError(400, '질문 내용(prompt)을 입력해 주세요.')
        prompt = body['prompt'].strip()[:2000]
        if contains_sensitive_text(prompt):
            raise LedgerError(400, '금융·개인정보는 인바운드 질문 API로 보낼 수 없어요.')
        if self._chat_dispatch is None:
            raise LedgerError(503, '연결된 AI 모델 허브가 아직 준비되지 않았어요.')
        return self._chat_dispatch(prompt)
