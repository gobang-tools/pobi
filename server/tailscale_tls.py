"""Manage Tailscale HTTPS (port 18875) setup and LaunchAgent reload for Pobi Mobile."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

from cryptography import x509
from cryptography.x509.oid import NameOID

from tls_context import client_tls_context

DEFAULT_PLIST = Path.home() / 'Library' / 'LaunchAgents' / 'dev.pobi.mobile.service.plist'
FALLBACK_PLIST = Path.home() / 'Library' / 'LaunchAgents' / 'dev.pobi.service.plist'
DEFAULT_DATA = Path.home() / 'Library' / 'Application Support' / 'PobiMobile'
DEFAULT_LABEL = 'dev.pobi.mobile.service'
DEFAULT_TLS_PORT = 18875
DEFAULT_LOCAL_PORT = 18874
CGNAT_NET = ipaddress.ip_network('100.64.0.0/10')
TAILSCALE_CANDIDATES = (
    '/Applications/Tailscale.app/Contents/MacOS/Tailscale',
    '/opt/homebrew/bin/tailscale',
    '/usr/local/bin/tailscale',
)
_TLS_FLAGS = frozenset({'--private-ip', '--tls-port', '--cert', '--key'})


def find_tailscale_cli(which=shutil.which, candidates=TAILSCALE_CANDIDATES) -> Path | None:
    """Return the first executable Tailscale CLI path, or None if unavailable."""
    for raw in candidates:
        path = Path(raw)
        if path.is_file() and os.access(path, os.X_OK):
            return path
    resolved = which('tailscale')
    if resolved:
        path = Path(resolved)
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def parse_tailscale_status(raw_json: str) -> dict:
    """Extract backend state, CGNAT IPv4, MagicDNS host, and HTTPS cert domain."""
    data = json.loads(raw_json)
    backend_state = str(data.get('BackendState') or '')
    running = backend_state == 'Running'

    self_node = data.get('Self') or {}
    raw_ips = data.get('TailscaleIPs') or self_node.get('TailscaleIPs') or []
    ipv4 = None
    for raw_ip in raw_ips:
        try:
            addr = ipaddress.ip_address(str(raw_ip))
        except ValueError:
            continue
        if isinstance(addr, ipaddress.IPv4Address) and addr in CGNAT_NET:
            ipv4 = str(addr)
            break

    dns_name = str(self_node.get('DNSName') or '').rstrip('.') or None
    cert_domains = [
        str(domain).rstrip('.')
        for domain in (data.get('CertDomains') or [])
        if str(domain).strip()
    ]
    if dns_name and dns_name in cert_domains:
        cert_domain = dns_name
    elif cert_domains:
        cert_domain = cert_domains[0]
    else:
        cert_domain = None

    https_ready = bool(cert_domain)
    return {
        'backend_state': backend_state,
        'running': running,
        'ipv4': ipv4,
        'dns_name': dns_name,
        'cert_domains': cert_domains,
        'cert_domain': cert_domain,
        'https_ready': https_ready,
    }


def _extract_flag_value(args: list[str], flag: str) -> str | None:
    prefix = f'{flag}='
    for idx, item in enumerate(args):
        if item == flag and idx + 1 < len(args):
            return args[idx + 1]
        if item.startswith(prefix):
            return item[len(prefix):]
    return None


def patch_program_arguments(
    args: list[str],
    *,
    private_ip: str | None,
    tls_port: int | None,
    cert: Path | None,
    key: Path | None,
) -> list[str]:
    """Return updated LaunchAgent ProgramArguments with TLS flags set or removed."""
    cleaned: list[str] = []
    skip_next = False
    for item in args:
        if skip_next:
            skip_next = False
            continue
        if item in _TLS_FLAGS:
            skip_next = True
            continue
        if any(item.startswith(f'{flag}=') for flag in _TLS_FLAGS):
            continue
        cleaned.append(item)

    if private_ip is None:
        return cleaned

    addr = ipaddress.IPv4Address(private_ip)
    if addr not in CGNAT_NET:
        raise ValueError(f'Tailscale 사설망 주소(100.64.0.0/10)가 아닙니다: {private_ip}')
    if tls_port is None or not (1 <= tls_port <= 65535):
        raise ValueError(f'올바른 TLS 포트가 필요합니다: {tls_port}')
    if cert is None or key is None:
        raise ValueError('인증서와 개인 키 경로가 필요합니다.')

    return cleaned + [
        '--private-ip', str(addr),
        '--tls-port', str(tls_port),
        '--cert', str(cert),
        '--key', str(key),
    ]


def extract_service_cli(args: list[str], fallback_data: Path) -> tuple[str, str, Path]:
    """Extract (python_executable, service_py_path, data_dir) from ProgramArguments."""
    if len(args) < 2:
        raise ValueError('LaunchAgent ProgramArguments 형식이 올바르지 않습니다.')
    raw_data = _extract_flag_value(args, '--data')
    data_dir = Path(raw_data) if raw_data else fallback_data
    return args[0], args[1], data_dir


def _extract_local_port(args: list[str]) -> int:
    raw = _extract_flag_value(args, '--port')
    if raw is None:
        return DEFAULT_LOCAL_PORT
    return int(raw)


def inspect_plist_tls(plist_path: Path) -> dict:
    """Inspect LaunchAgent plist TLS configuration without modifying anything."""
    if not plist_path.is_file():
        return {'exists': False, 'enabled': False, 'private_ip': None, 'tls_port': None, 'cert': None, 'key': None}
    try:
        with plist_path.open('rb') as handle:
            plist = plistlib.load(handle)
    except Exception:
        return {'exists': True, 'enabled': False, 'private_ip': None, 'tls_port': None, 'cert': None, 'key': None}
    if not isinstance(plist, dict):
        return {'exists': True, 'enabled': False, 'private_ip': None, 'tls_port': None, 'cert': None, 'key': None}
    args = [str(x) for x in plist.get('ProgramArguments') or []]
    private_ip = _extract_flag_value(args, '--private-ip')
    raw_port = _extract_flag_value(args, '--tls-port')
    cert = _extract_flag_value(args, '--cert')
    key = _extract_flag_value(args, '--key')
    tls_port = int(raw_port) if raw_port and raw_port.isdigit() else None
    return {
        'exists': True,
        'enabled': bool(private_ip and cert and key),
        'private_ip': private_ip,
        'tls_port': tls_port,
        'cert': cert,
        'key': key,
    }


def resolve_default_plist(preferred: Path = DEFAULT_PLIST, fallback: Path = FALLBACK_PLIST) -> Path:
    """Return existing mobile LaunchAgent plist, or install-launchd plist if present."""
    if preferred.is_file():
        return preferred
    if fallback.is_file():
        return fallback
    return preferred


def inspect_cert_expiry(
    cert_path: Path | None,
    *,
    now: datetime | None = None,
    warn_days: int = 14,
) -> dict:
    """Inspect PEM certificate validity window and remaining lifetime."""
    if cert_path is None:
        return {
            'exists': False,
            'path': None,
            'not_after': None,
            'days_remaining': None,
            'expired': False,
            'expiring_soon': False,
            'subject_cn': None,
            'error': None,
        }
    path = Path(cert_path)
    if not path.is_file():
        return {
            'exists': False,
            'path': str(path),
            'not_after': None,
            'days_remaining': None,
            'expired': False,
            'expiring_soon': False,
            'subject_cn': None,
            'error': '인증서 파일이 없습니다.',
        }
    try:
        cert = x509.load_pem_x509_certificate(path.read_bytes())
        not_after = getattr(cert, 'not_valid_after_utc', None)
        if not_after is None:
            not_after = cert.not_valid_after.replace(tzinfo=timezone.utc)
        current = now if now is not None else datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        delta_seconds = (not_after - current).total_seconds()
        days_remaining = int(delta_seconds // 86400)
        cn_attrs = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        subject_cn = str(cn_attrs[0].value) if cn_attrs else None
        expired = delta_seconds <= 0
        expiring_soon = (not expired) and days_remaining <= warn_days
        return {
            'exists': True,
            'path': str(path),
            'not_after': not_after.isoformat(),
            'days_remaining': days_remaining,
            'expired': expired,
            'expiring_soon': expiring_soon,
            'subject_cn': subject_cn,
            'error': None,
        }
    except Exception as exc:
        return {
            'exists': True,
            'path': str(path),
            'not_after': None,
            'days_remaining': None,
            'expired': False,
            'expiring_soon': False,
            'subject_cn': None,
            'error': f'{type(exc).__name__}: {exc}',
        }


def validate_cert_pair(cert_path: Path, key_path: Path) -> None:
    """Verify PEM certificate and private key exist and load together cleanly."""
    if not cert_path.is_file() or not key_path.is_file():
        raise FileNotFoundError(f'인증서 또는 키 파일을 찾을 수 없습니다: {cert_path}, {key_path}')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert_path), str(key_path))


def reload_launch_agent(
    plist_path: Path,
    label: str = DEFAULT_LABEL,
    uid: int | None = None,
    runner=subprocess.run,
    wait_seconds: float = 8.0,
) -> None:
    """Bootout an existing LaunchAgent cleanly, wait for unload, and bootstrap again."""
    domain_uid = os.getuid() if uid is None else uid
    domain = f'gui/{domain_uid}'
    runner(['launchctl', 'bootout', domain, str(plist_path)], capture_output=True, text=True, check=False)

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        probe = runner(['launchctl', 'print', f'{domain}/{label}'], capture_output=True, text=True, check=False)
        if probe.returncode != 0:
            break
        time.sleep(0.25)

    runner(['launchctl', 'bootstrap', domain, str(plist_path)], capture_output=True, text=True, check=True)


def _direct_tls_context() -> ssl.SSLContext:
    """Return TLS context including macOS system roots even when SSL_CERT_FILE points to a proxy CA."""
    ctx = client_tls_context()
    if sys.platform == 'darwin' and Path('/etc/ssl/cert.pem').is_file() and 'SSL_CERT_FILE' in os.environ:
        ctx.load_verify_locations(cafile='/etc/ssl/cert.pem')
    return ctx


def verify_health(
    local_port: int,
    fqdn: str | None = None,
    tls_port: int | None = None,
    timeout: float = 10.0,
) -> dict:
    """Poll loopback (and optional Tailscale HTTPS) /health endpoints bypassing proxies."""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=_direct_tls_context()),
    )
    targets = [('local', f'http://127.0.0.1:{local_port}/health')]
    if fqdn and tls_port:
        targets.append(('https', f'https://{fqdn}:{tls_port}/health'))

    results: dict = {}
    deadline = time.monotonic() + timeout
    last_error = 'unknown error'
    while time.monotonic() < deadline:
        all_ok = True
        for key, url in targets:
            try:
                with opener.open(url, timeout=2.0) as resp:
                    if resp.status != 200:
                        raise RuntimeError(f'HTTP {resp.status}')
                    payload = json.loads(resp.read().decode('utf-8'))
                    if payload.get('service') != 'pobi-mobile':
                        raise RuntimeError(f'unexpected payload: {payload}')
                    results[key] = payload
            except (OSError, urllib.error.URLError, RuntimeError, ValueError) as exc:
                last_error = f'{url}: {exc}'
                all_ok = False
                break
        if all_ok:
            return results
        time.sleep(0.4)
    raise RuntimeError(f'헬스 확인에 실패했습니다 ({last_error})')


def _collect_status(plist_path: Path, runner=subprocess.run, which=shutil.which, *, now: datetime | None = None) -> dict:
    cli = find_tailscale_cli(which=which)
    plist_info = inspect_plist_tls(plist_path)
    cert_path = Path(plist_info['cert']) if plist_info.get('cert') else None
    cert_info = inspect_cert_expiry(cert_path, now=now)
    base = {
        'cli_path': str(cli) if cli else None,
        'cli_installed': cli is not None,
        'tailscale': None,
        'plist': plist_info,
        'cert': cert_info,
        'ready_for_enable': False,
        'missing': [],
    }
    if cli is None:
        base['missing'].append('Mac에 Tailscale 앱/CLI 설치 및 로그인 필요')
        return base

    try:
        proc = runner([str(cli), 'status', '--json'], capture_output=True, text=True, timeout=8, check=False)
    except subprocess.TimeoutExpired:
        base['missing'].append('Tailscale 앱 초기 실행·VPN 권한 승인 또는 로그인 대기 중 (CLI 응답 시간 초과)')
        return base
    if proc.returncode != 0 or not proc.stdout.strip():
        err = (proc.stderr or proc.stdout or '').strip()
        base['missing'].append(f'Tailscale 데몬 연결 확인 필요 ({err or "not running"})')
        return base

    ts = parse_tailscale_status(proc.stdout)
    base['tailscale'] = ts
    if not ts['running']:
        base['missing'].append(f"Tailscale 로그인/연결 필요 (현재 상태: {ts['backend_state'] or 'unknown'})")
    if not ts['ipv4']:
        base['missing'].append('Tailscale IPv4(100.x) 할당 필요')
    if not ts['dns_name']:
        base['missing'].append('Tailscale Admin Console에서 MagicDNS 활성화 필요')
    if not ts['https_ready']:
        base['missing'].append('Tailscale Admin Console → DNS에서 HTTPS Certificates 활성화 필요')

    base['ready_for_enable'] = not base['missing']
    return base


def _print_status_report(report: dict) -> None:
    print(f"- Tailscale CLI: {report['cli_path'] or '미설치'}")
    ts = report.get('tailscale')
    if ts:
        print(f"- 연결 상태: {ts['backend_state'] or '알 수 없음'}")
        print(f"- Tailscale IPv4: {ts['ipv4'] or '없음'}")
        print(f"- MagicDNS 이름: {ts['dns_name'] or '비활성'}")
        print(f"- HTTPS 인증서 도메인: {ts['cert_domain'] or '비활성 (Admin Console 설정 필요)'}")
    plist = report['plist']
    if plist['exists']:
        state = f"켜짐 ({plist['private_ip']}:{plist['tls_port']})" if plist['enabled'] else '꺼짐 (127.0.0.1 전용)'
    else:
        state = 'plist 없음'
    print(f"- LaunchAgent TLS: {state}")
    cert = report.get('cert') or {}
    if cert.get('exists') and cert.get('not_after'):
        rem = cert.get('days_remaining')
        if cert.get('expired'):
            print(f"- TLS 인증서: 만료됨 ({cert['not_after']}) → renew 실행 필요")
        elif cert.get('expiring_soon'):
            print(f"- TLS 인증서: 곧 만료 ({rem}일 남음, {cert['not_after']}) → renew 권장")
        else:
            print(f"- TLS 인증서: 정상 ({rem}일 남음, ~{cert['not_after'][:10]})")
    elif cert.get('error'):
        print(f"- TLS 인증서: 확인 실패 ({cert['error']})")
    if report['missing']:
        print('- 남은 사전 준비:')
        for item in report['missing']:
            print(f'  · {item}')
    else:
        print('- 사전 준비 완료: enable --issue-pair-code 실행 가능')


def _atomic_write_plist(plist_path: Path, data: dict) -> None:
    tmp_path = plist_path.with_name(f'.{plist_path.name}.tmp.{os.getpid()}')
    with tmp_path.open('wb') as handle:
        plistlib.dump(data, handle)
    os.replace(tmp_path, plist_path)


def _backup_plist(plist_path: Path, data_dir: Path, tag: str) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    backup = data_dir / f'{plist_path.name}.bak-{tag}-{stamp}'
    shutil.copy2(plist_path, backup)
    return backup


def enable_tls(
    *,
    plist_path: Path,
    data_dir: Path,
    tls_port: int,
    dry_run: bool = False,
    issue_pair_code: bool = False,
    runner=subprocess.run,
    which=shutil.which,
    health_fn=verify_health,
) -> dict:
    """Fetch Tailscale HTTPS cert, update LaunchAgent plist, reload service, and verify."""
    os.umask(0o077)
    status = _collect_status(plist_path, runner=runner, which=which)
    if not status['ready_for_enable']:
        raise RuntimeError(' / '.join(status['missing']))
    if not plist_path.is_file():
        raise FileNotFoundError(f'LaunchAgent plist를 찾을 수 없습니다: {plist_path}')

    ts = status['tailscale']
    cli = Path(status['cli_path'])
    domain = ts['cert_domain']
    private_ip = ts['ipv4']

    with plist_path.open('rb') as handle:
        plist_data = plistlib.load(handle)
    original_args = [str(x) for x in plist_data.get('ProgramArguments') or []]
    py_exe, service_py, effective_data = extract_service_cli(original_args, data_dir)
    tls_dir = effective_data / 'tls'
    cert_path = tls_dir / f'{domain}.crt'
    key_path = tls_dir / f'{domain}.key'
    updated_args = patch_program_arguments(
        original_args,
        private_ip=private_ip,
        tls_port=tls_port,
        cert=cert_path,
        key=key_path,
    )

    if dry_run:
        return {
            'dry_run': True,
            'domain': domain,
            'private_ip': private_ip,
            'tls_port': tls_port,
            'cert_path': str(cert_path),
            'key_path': str(key_path),
            'program_arguments': updated_args,
        }

    tls_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(tls_dir, 0o700)
    runner(
        [str(cli), 'cert', '--cert-file', str(cert_path), '--key-file', str(key_path), domain],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    os.chmod(key_path, 0o600)
    validate_cert_pair(cert_path, key_path)

    backup_path = _backup_plist(plist_path, effective_data, 'pre-tls')
    plist_data['ProgramArguments'] = updated_args
    _atomic_write_plist(plist_path, plist_data)

    label = str(plist_data.get('Label') or DEFAULT_LABEL)
    reload_launch_agent(plist_path, label=label, runner=runner)
    local_port = _extract_local_port(updated_args)
    health = health_fn(local_port, fqdn=domain, tls_port=tls_port)

    pair_code = None
    pair_bundle = None
    if issue_pair_code:
        pair_proc = runner(
            [py_exe, service_py, '--data', str(effective_data), 'pair-code'],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        pair_code = pair_proc.stdout.strip()
        pair_bundle = f'https://{domain}:{tls_port}|{pair_code}|내 휴대폰'

    return {
        'dry_run': False,
        'https_origin': f'https://{domain}:{tls_port}',
        'private_ip': private_ip,
        'tls_port': tls_port,
        'cert_path': str(cert_path),
        'key_path': str(key_path),
        'cert_expiry': inspect_cert_expiry(cert_path),
        'backup_path': str(backup_path),
        'health': health,
        'pair_code': pair_code,
        'pair_bundle': pair_bundle,
    }


def renew_tls(
    *,
    plist_path: Path,
    data_dir: Path,
    runner=subprocess.run,
    which=shutil.which,
    health_fn=verify_health,
) -> dict:
    """Re-issue Tailscale Let's Encrypt certificate and reload the LaunchAgent."""
    os.umask(0o077)
    status = _collect_status(plist_path, runner=runner, which=which)
    if not status['ready_for_enable']:
        raise RuntimeError(' / '.join(status['missing']))
    plist_info = status['plist']
    if not plist_info['exists'] or not plist_info['enabled']:
        raise RuntimeError('LaunchAgent TLS가 아직 활성화되지 않았습니다. 먼저 enable을 실행하세요.')

    ts = status['tailscale']
    cli = Path(status['cli_path'])
    domain = ts['cert_domain']
    with plist_path.open('rb') as handle:
        plist_data = plistlib.load(handle)
    original_args = [str(x) for x in plist_data.get('ProgramArguments') or []]
    local_port = _extract_local_port(original_args)
    tls_port = int(plist_info['tls_port'] or DEFAULT_TLS_PORT)
    cert_path = Path(plist_info['cert'])
    key_path = Path(plist_info['key'])
    cert_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(cert_path.parent, 0o700)

    runner(
        [str(cli), 'cert', '--cert-file', str(cert_path), '--key-file', str(key_path), domain],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    os.chmod(key_path, 0o600)
    validate_cert_pair(cert_path, key_path)

    label = str(plist_data.get('Label') or DEFAULT_LABEL)
    reload_launch_agent(plist_path, label=label, runner=runner)
    health = health_fn(local_port, fqdn=domain, tls_port=tls_port)
    return {
        'https_origin': f'https://{domain}:{tls_port}',
        'cert_path': str(cert_path),
        'key_path': str(key_path),
        'cert_expiry': inspect_cert_expiry(cert_path),
        'health': health,
    }


def run_doctor(
    *,
    plist_path: Path,
    runner=subprocess.run,
    which=shutil.which,
    health_fn=verify_health,
    now: datetime | None = None,
) -> dict:
    """Read-only end-to-end health, VPN, cert expiry, and TLS probe check."""
    report = _collect_status(plist_path, runner=runner, which=which, now=now)
    plist_info = report['plist']
    ts = report.get('tailscale') or {}
    cert = report.get('cert') or {}

    local_port = DEFAULT_LOCAL_PORT
    if plist_info.get('exists'):
        try:
            with plist_path.open('rb') as handle:
                args = [str(x) for x in (plistlib.load(handle).get('ProgramArguments') or [])]
            local_port = _extract_local_port(args)
        except Exception:
            local_port = DEFAULT_LOCAL_PORT

    health = None
    health_error = None
    fqdn = ts.get('cert_domain') if plist_info.get('enabled') else None
    tls_port = plist_info.get('tls_port') if plist_info.get('enabled') else None
    if report['ready_for_enable'] and plist_info.get('enabled'):
        try:
            health = health_fn(local_port, fqdn=fqdn, tls_port=tls_port, timeout=4.0)
        except Exception as exc:
            health_error = str(exc)

    healthy = (
        bool(report['ready_for_enable'])
        and bool(plist_info.get('enabled'))
        and bool(cert.get('exists'))
        and not bool(cert.get('expired'))
        and health is not None
        and health_error is None
    )
    return {
        **report,
        'local_port': local_port,
        'health': health,
        'health_error': health_error,
        'healthy': healthy,
    }


def disable_tls(
    *,
    plist_path: Path,
    data_dir: Path,
    runner=subprocess.run,
    health_fn=verify_health,
) -> dict:
    """Remove Tailscale TLS flags from LaunchAgent plist and reload loopback service."""
    if not plist_path.is_file():
        raise FileNotFoundError(f'LaunchAgent plist를 찾을 수 없습니다: {plist_path}')
    with plist_path.open('rb') as handle:
        plist_data = plistlib.load(handle)
    original_args = [str(x) for x in plist_data.get('ProgramArguments') or []]
    _, _, effective_data = extract_service_cli(original_args, data_dir)
    updated_args = patch_program_arguments(
        original_args,
        private_ip=None,
        tls_port=None,
        cert=None,
        key=None,
    )
    backup_path = _backup_plist(plist_path, effective_data, 'pre-disable-tls')
    plist_data['ProgramArguments'] = updated_args
    _atomic_write_plist(plist_path, plist_data)

    label = str(plist_data.get('Label') or DEFAULT_LABEL)
    reload_launch_agent(plist_path, label=label, runner=runner)
    local_port = _extract_local_port(updated_args)
    health = health_fn(local_port)
    return {
        'backup_path': str(backup_path),
        'health': health,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Pobi Mobile Tailscale HTTPS (18875) 설정 도우미')
    sub = parser.add_subparsers(dest='command', required=True)

    st = sub.add_parser('status', help='Tailscale 및 LaunchAgent HTTPS 준비 상태 점검')
    st.add_argument('--plist', type=Path, default=None)
    st.add_argument('--json', action='store_true')

    en = sub.add_parser('enable', help='Tailscale 인증서 발급 후 18875 HTTPS 활성화')
    en.add_argument('--plist', type=Path, default=None)
    en.add_argument('--data', type=Path, default=DEFAULT_DATA)
    en.add_argument('--tls-port', type=int, default=DEFAULT_TLS_PORT)
    en.add_argument('--dry-run', action='store_true')
    en.add_argument('--issue-pair-code', action='store_true')

    rn = sub.add_parser('renew', help='Tailscale HTTPS 인증서 재발급 및 서비스 재시작')
    rn.add_argument('--plist', type=Path, default=None)
    rn.add_argument('--data', type=Path, default=DEFAULT_DATA)

    dr = sub.add_parser('doctor', help='Tailscale · 인증서 만료 · HTTPS 헬스 종합 자가진단 (읽기 전용)')
    dr.add_argument('--plist', type=Path, default=None)
    dr.add_argument('--json', action='store_true')

    dis = sub.add_parser('disable', help='18875 HTTPS 비활성화 (127.0.0.1 전용 복원)')
    dis.add_argument('--plist', type=Path, default=None)
    dis.add_argument('--data', type=Path, default=DEFAULT_DATA)

    args = parser.parse_args(argv)
    plist_path = args.plist if args.plist is not None else resolve_default_plist()
    try:
        if args.command == 'status':
            report = _collect_status(plist_path)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                _print_status_report(report)
            return 0 if report['ready_for_enable'] else 2

        if args.command == 'doctor':
            report = run_doctor(plist_path=plist_path)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                _print_status_report(report)
                if report.get('health'):
                    print(f"- HTTPS 헬스 점검: 정상 ({', '.join(report['health'].keys())})")
                elif report.get('health_error'):
                    print(f"- HTTPS 헬스 점검: 실패 ({report['health_error']})")
                elif not report['plist'].get('enabled'):
                    print('- HTTPS 헬스 점검: 건너뜀 (LaunchAgent TLS 미활성)')
            return 0 if report['healthy'] else 2

        if args.command == 'enable':
            result = enable_tls(
                plist_path=plist_path,
                data_dir=args.data,
                tls_port=args.tls_port,
                dry_run=args.dry_run,
                issue_pair_code=args.issue_pair_code,
            )
            if result['dry_run']:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"모바일 HTTPS 활성화 완료: {result['https_origin']} (IP {result['private_ip']})")
                print(f"plist 백업: {result['backup_path']}")
                if result.get('pair_code'):
                    print(f"맥의 HTTPS 주소: {result['https_origin']}")
                    print(f"일회용 등록 코드 (5분 유효): {result['pair_code']}")
                if result.get('pair_bundle'):
                    print(f"원탭 붙여넣기 묶음: {result['pair_bundle']}")
            return 0

        if args.command == 'renew':
            result = renew_tls(plist_path=plist_path, data_dir=args.data)
            rem = (result.get('cert_expiry') or {}).get('days_remaining')
            print(f"인증서 갱신 및 재시작 완료: {result['https_origin']} (남은 기간: {rem}일)")
            return 0

        result = disable_tls(plist_path=plist_path, data_dir=args.data)
        print(f"127.0.0.1 전용 모드 복원 완료 (백업: {result['backup_path']})")
        return 0
    except (RuntimeError, ValueError, FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f'오류: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
