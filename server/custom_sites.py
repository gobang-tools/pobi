"""Owner-managed custom HTTPS site allowlist with DNS SSRF protection and SSOT site resolution."""
from __future__ import annotations

import hashlib
import ipaddress
import json
from pathlib import Path
import re
import socket
import threading
from urllib.parse import urlsplit

from agent_memory import KST, _atomic_write_json_0600
from free_chat import contains_sensitive_text
from ledger import LedgerError

MAX_CUSTOM_SITES = 24
_SAFE_PATH_RE = re.compile(r'^/[A-Za-z0-9._/-]{0,80}$')
_HOST_RE = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$')
_CGNAT_NET = ipaddress.ip_network('100.64.0.0/10')

_BLOCKED_HOST_TOKENS = (
    'kbstar', 'wooribank', 'kakaobank', 'shinhan', 'nhbank', 'ibk', 'tossbank',
    'kebhana', 'citibank', 'binance', 'upbit', 'bithumb', 'coinone',
    'pay.naver.com', 'kakaopay', 'inicis', 'tosspayments', 'kcp.co.kr',
    'nicepay', 'payco.com', 'kspay',
)
_BLOCKED_LOGIN_HOSTS = frozenset({
    'nid.naver.com', 'kauth.kakao.com', 'accounts.kakao.com',
    'accounts.google.com', 'appleid.apple.com',
})
_BLOCKED_SUFFIXES = ('.local', '.localhost', '.internal', '.lan', '.home', '.arpa', '.ts.net')


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    if ip_obj.version == 4 and ip_obj in _CGNAT_NET:
        return True
    if ip_obj.version == 6 and ip_obj.ipv4_mapped is not None:
        return _is_forbidden_ip(ip_obj.ipv4_mapped)
    return not ip_obj.is_global


def verify_host_global_ips(host: str, *, resolver=None) -> list[str]:
    """Resolve host on TCP 443 and fail closed if any address is private, loopback, or non-global."""
    resolve = socket.getaddrinfo if resolver is None else resolver
    try:
        records = resolve(host, 443, type=socket.SOCK_STREAM)
    except (OSError, socket.gaierror, UnicodeError):
        raise LedgerError(400, '입력한 도메인 주소를 확인할 수 없어요. 주소를 다시 확인해 주세요.') from None
    ips: list[str] = []
    for entry in records or ():
        if not isinstance(entry, tuple) or len(entry) < 5:
            continue
        sockaddr = entry[4]
        raw_ip = sockaddr[0] if isinstance(sockaddr, tuple) and sockaddr else None
        if not isinstance(raw_ip, str):
            continue
        bare_ip = raw_ip.split('%', 1)[0]
        try:
            ip_obj = ipaddress.ip_address(bare_ip)
        except ValueError:
            raise LedgerError(403, '사설 네트워크 또는 내부 주소는 추가할 수 없어요.') from None
        if _is_forbidden_ip(ip_obj):
            raise LedgerError(403, '사설 네트워크 또는 금융·인증 사이트는 추가할 수 없어요.')
        if bare_ip not in ips:
            ips.append(bare_ip)
    if not ips:
        raise LedgerError(400, '입력한 도메인 주소를 확인할 수 없어요. 주소를 다시 확인해 주세요.')
    return ips


def validate_custom_site_input(
    raw_url: str,
    label: str | None = None,
    *,
    resolver=None,
) -> dict:
    """Validate and normalize an owner custom HTTPS site without false-positive PII checks on numeric URLs."""
    if not isinstance(raw_url, str):
        raise LedgerError(400, '추가할 웹 사이트 주소를 입력해 주세요.')
    candidate = raw_url.strip()
    if not candidate or len(candidate) > 160 or any(ord(ch) < 32 or ch.isspace() for ch in candidate):
        raise LedgerError(400, '웹 사이트 주소 형식을 확인해 주세요.')

    lower_candidate = candidate.lower()
    if '://' not in candidate and ':' not in candidate.split('/', 1)[0]:
        candidate = f'https://{candidate}'
    elif not lower_candidate.startswith('https://'):
        raise LedgerError(400, '보안상 https:// 주소만 추가할 수 있어요.')

    try:
        parts = urlsplit(candidate)
    except ValueError:
        raise LedgerError(400, '웹 사이트 주소 형식을 확인해 주세요.') from None

    if (
        parts.scheme.lower() != 'https'
        or parts.username is not None
        or parts.password is not None
        or parts.port not in (None, 443)
        or parts.query
        or parts.fragment
    ):
        raise LedgerError(400, '포트·로그인 정보·쿼리 없는 https:// 주소만 추가할 수 있어요.')

    host = (parts.hostname or '').lower().rstrip('.')
    if not host:
        raise LedgerError(400, '웹 사이트 도메인을 확인해 주세요.')
    try:
        ipaddress.ip_address(host)
        raise LedgerError(403, '사설 네트워크 또는 금융·인증 사이트는 추가할 수 없어요.')
    except ValueError:
        pass

    if (
        host == 'localhost'
        or any(host.endswith(suffix) for suffix in _BLOCKED_SUFFIXES)
        or not _HOST_RE.fullmatch(host)
        or not host.rsplit('.', 1)[-1].isalpha()
    ):
        raise LedgerError(403, '사설 네트워크 또는 금융·인증 사이트는 추가할 수 없어요.')

    if host in _BLOCKED_LOGIN_HOSTS or any(tok in host for tok in _BLOCKED_HOST_TOKENS):
        raise LedgerError(403, '사설 네트워크 또는 금융·인증 사이트는 추가할 수 없어요.')

    path = parts.path or '/'
    if '..' in path or '//' in path or not _SAFE_PATH_RE.fullmatch(path):
        raise LedgerError(400, '허용되지 않는 경로 형식이에요. 기본 도메인 주소를 입력해 주세요.')

    verify_host_global_ips(host, resolver=resolver)

    clean_label = ''
    if label is not None:
        if not isinstance(label, str):
            raise LedgerError(400, '사이트 이름 형식을 확인해 주세요.')
        clean_label = ' '.join(label.split()).strip()
        if clean_label:
            if len(clean_label) > 24 or not clean_label.isprintable():
                raise LedgerError(400, '사이트 이름은 1~24자로 입력해 주세요.')
            blocked = contains_sensitive_text(clean_label)
            if blocked:
                raise LedgerError(400, blocked)
    if not clean_label:
        clean_label = host[:24]

    digest = hashlib.sha256(f'{host}{path}'.encode('utf-8')).hexdigest()[:8]
    return {
        'id': f'custom_{digest}',
        'label': clean_label,
        'url': f'https://{host}{path}',
        'host': host,
        'search_url': None,
        'custom': True,
    }


class CustomSiteStore:
    """Thread-safe 0600 JSON store for owner-added custom HTTPS sites."""

    def __init__(self, root: Path, *, resolver=None):
        self.root = Path(root)
        self.path = self.root / 'custom_sites.json'
        self._resolver = resolver
        self._lock = threading.Lock()

    def _load_locked(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, list):
            return []
        rows: list[dict] = []
        for item in raw:
            if (
                isinstance(item, dict)
                and isinstance(item.get('id'), str)
                and item['id'].startswith('custom_')
                and isinstance(item.get('url'), str)
                and isinstance(item.get('host'), str)
                and isinstance(item.get('label'), str)
            ):
                rows.append({
                    'id': item['id'][:24],
                    'label': item['label'][:24],
                    'url': item['url'][:200],
                    'host': item['host'][:120],
                    'search_url': None,
                    'custom': True,
                    'added_at': str(item.get('added_at') or ''),
                })
        return rows[-MAX_CUSTOM_SITES:]

    def list_sites(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._load_locked()]

    def get_map(self) -> dict[str, dict]:
        return {item['id']: item for item in self.list_sites()}

    def add_site(self, body: dict, *, now=None) -> dict:
        if not isinstance(body, dict) or not set(body) <= {'url', 'label'}:
            raise LedgerError(400, '추가할 사이트 정보를 확인해 주세요.')
        entry = validate_custom_site_input(
            body.get('url'),
            body.get('label'),
            resolver=self._resolver,
        )
        from datetime import datetime
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        entry['added_at'] = ref_now.isoformat()

        with self._lock:
            rows = self._load_locked()
            for idx, existing in enumerate(rows):
                if existing['id'] == entry['id'] or existing['host'] == entry['host']:
                    if existing['id'] == entry['id']:
                        rows[idx] = entry
                        _atomic_write_json_0600(self.path, rows)
                        return dict(entry)
            if len(rows) >= MAX_CUSTOM_SITES:
                raise LedgerError(400, f'사용자 추가 사이트는 최대 {MAX_CUSTOM_SITES}개까지 등록할 수 있어요.')
            rows.append(entry)
            _atomic_write_json_0600(self.path, rows)
        return dict(entry)

    def delete_site(self, site_id: str) -> dict:
        if not isinstance(site_id, str) or not site_id.startswith('custom_'):
            raise LedgerError(400, '삭제할 사용자 사이트를 확인해 주세요.')
        with self._lock:
            rows = self._load_locked()
            kept = [r for r in rows if r['id'] != site_id]
            if len(kept) == len(rows):
                raise LedgerError(404, '등록된 사용자 사이트를 찾을 수 없어요.')
            _atomic_write_json_0600(self.path, kept)
        return {'deleted': True, 'id': site_id}


def merged_sites(builtin_sites: dict[str, dict], custom_sites: CustomSiteStore | None = None) -> dict[str, dict]:
    """Return single-source-of-truth mapping of builtin + owner custom sites."""
    combined = {k: dict(v, id=k, custom=False) for k, v in builtin_sites.items()}
    if custom_sites is not None:
        for sid, spec in custom_sites.get_map().items():
            combined.setdefault(sid, spec)
    return combined


def resolve_site(
    site_id: str | None,
    builtin_sites: dict[str, dict],
    custom_sites: CustomSiteStore | None = None,
) -> dict | None:
    if not isinstance(site_id, str):
        return None
    clean_id = site_id.strip()
    if clean_id in builtin_sites:
        return dict(builtin_sites[clean_id], id=clean_id, custom=False)
    if custom_sites is not None:
        custom = custom_sites.get_map().get(clean_id)
        if custom is not None:
            return dict(custom)
    return None
