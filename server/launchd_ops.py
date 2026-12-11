"""macOS launchd service plist generator and read-only host 24/7 readiness doctor."""
from __future__ import annotations

import os
from pathlib import Path
import plistlib
import platform
import subprocess
import sys

from ledger import LedgerError
from model_hub import read_openclaw_dotenv
from setup_advisor import inspect_host_hardware
from tailscale_tls import (
    find_tailscale_cli,
    inspect_cert_expiry,
    inspect_plist_tls,
    parse_tailscale_status,
)


DEFAULT_LAUNCHD_LABEL = 'dev.pobi.service'
MOBILE_LAUNCHD_LABEL = 'dev.pobi.mobile.service'


def build_launchd_plist(
    *,
    python_bin: Path | None = None,
    service_py: Path | None = None,
    data_dir: Path | None = None,
    port: int = 18874,
    label: str = DEFAULT_LAUNCHD_LABEL,
) -> bytes:
    """Build a valid macOS LaunchAgent plist dictionary keeping the service alive without sudo."""
    py = str(python_bin or Path(sys.executable))
    svc = str(service_py or (Path(__file__).resolve().parent / 'service.py'))
    root = str(data_dir or (Path.home() / 'Library' / 'Application Support' / 'PobiMobile'))
    log_dir = Path(root) / 'logs'
    payload = {
        'Label': label,
        'ProgramArguments': [py, svc, '--data', root, 'serve', '--port', str(port)],
        'RunAtLoad': True,
        'KeepAlive': True,
        'ProcessType': 'Background',
        'WorkingDirectory': str(Path(svc).parent.parent),
        'StandardOutPath': str(log_dir / 'service.out.log'),
        'StandardErrorPath': str(log_dir / 'service.err.log'),
        'EnvironmentVariables': {
            'PYTHONUNBUFFERED': '1',
            'NO_PROXY': '127.0.0.1,localhost',
        },
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=False)


def install_launchd_agent(
    *,
    data_dir: Path,
    port: int = 18874,
    label: str = DEFAULT_LAUNCHD_LABEL,
    launch_agents_dir: Path | None = None,
    dry_run: bool = False,
) -> dict:
    agents_dir = launch_agents_dir or (Path.home() / 'Library' / 'LaunchAgents')
    plist_path = agents_dir / f'{label}.plist'
    xml_bytes = build_launchd_plist(data_dir=data_dir, port=port, label=label)
    if dry_run:
        return {'installed': False, 'dry_run': True, 'plist_path': str(plist_path), 'xml': xml_bytes.decode('utf-8')}

    agents_dir.mkdir(parents=True, exist_ok=True)
    (Path(data_dir) / 'logs').mkdir(parents=True, exist_ok=True)
    plist_path.write_bytes(xml_bytes)
    os.chmod(plist_path, 0o600)
    return {
        'installed': True,
        'dry_run': False,
        'plist_path': str(plist_path),
        'next_command': f'launchctl bootstrap gui/{os.getuid()} "{plist_path}"',
    }


def _read_pmset_sleep_state() -> dict:
    if platform.system() != 'Darwin':
        return {'supported': False, 'sleep': None, 'command_hint': ''}
    try:
        out = subprocess.check_output(['/usr/bin/pmset', '-g', 'custom'], text=True, timeout=2.0)
        sleep_val = None
        for line in out.splitlines():
            parts = line.strip().split()
            if len(parts) == 2 and parts[0] == 'sleep' and parts[1].isdecimal():
                sleep_val = int(parts[1])
                break
        return {
            'supported': True,
            'sleep': sleep_val,
            'always_on_ok': sleep_val == 0,
            'command_hint': '' if sleep_val == 0 else 'sudo pmset -a sleep 0 displaysleep 10',
        }
    except (OSError, subprocess.SubprocessError):
        return {'supported': True, 'sleep': None, 'always_on_ok': False, 'command_hint': 'sudo pmset -a sleep 0 displaysleep 10'}


def _inspect_tailscale_summary(
    data_dir: Path,
    plist_file: Path,
    *,
    cert_path: Path | None = None,
    runner=subprocess.run,
) -> dict:
    """Fast, fail-safe Tailscale & TLS cert summary for /v1/ops/status."""
    cli = find_tailscale_cli()
    plist_tls = inspect_plist_tls(plist_file)
    base: dict = {
        'cli_installed': cli is not None,
        'running': False,
        'ipv4': None,
        'cert_domain': None,
        'https_ready': False,
        'cert': {'exists': False, 'path': None, 'not_after': None, 'days_remaining': None, 'expired': False, 'expiring_soon': False},
        'ready': False,
        'hint': 'Tailscale CLI를 설치하고 로그인해 주세요.' if cli is None else 'Tailscale 상태를 확인해 주세요.',
    }
    ts: dict | None = None
    if cli is not None:
        try:
            proc = runner([str(cli), 'status', '--json'], capture_output=True, text=True, timeout=2.0, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                ts = parse_tailscale_status(proc.stdout)
        except Exception:
            ts = None

    resolved_cert = cert_path
    if resolved_cert is None and plist_tls.get('cert'):
        resolved_cert = Path(plist_tls['cert'])
    if resolved_cert is None and ts and ts.get('cert_domain'):
        candidate = Path(data_dir) / 'tls' / f"{ts['cert_domain']}.crt"
        if candidate.is_file():
            resolved_cert = candidate
    cert_info = inspect_cert_expiry(resolved_cert)

    if ts is None:
        base['cert'] = cert_info
        return base

    ready = bool(ts['running'] and ts['ipv4'] and ts['https_ready'] and not cert_info.get('expired'))
    hint = ''
    if not ts['running']:
        hint = f"맥 Tailscale 연결이 꺼져 있어요 ({ts['backend_state'] or 'offline'})."
    elif not ts['https_ready']:
        hint = 'Tailscale Admin Console에서 MagicDNS와 HTTPS 인증서를 켜 주세요.'
    elif cert_info.get('expired'):
        hint = 'HTTPS 인증서가 만료됐어요. 맥에서 tailscale_tls.py renew를 실행해 주세요.'
    elif cert_info.get('expiring_soon'):
        hint = f"HTTPS 인증서가 {cert_info['days_remaining']}일 후 만료됩니다. 곧 갱신해 주세요."

    return {
        'cli_installed': True,
        'running': ts['running'],
        'ipv4': ts['ipv4'],
        'cert_domain': ts['cert_domain'],
        'https_ready': ts['https_ready'],
        'cert': cert_info,
        'ready': ready,
        'hint': hint,
    }


def inspect_host_ops(
    *,
    data_dir: Path,
    dotenv_path: Path | None = None,
    launch_agents_dir: Path | None = None,
    label: str = DEFAULT_LAUNCHD_LABEL,
    cert_path: Path | None = None,
) -> dict:
    """Read-only inspection of .env permissions, launchd plist presence, pmset sleep state, and live hardware specs."""
    env_file = dotenv_path if dotenv_path is not None else (Path.home() / '.openclaw' / '.env')
    env_exists = env_file.is_file()
    env_mode_ok = False
    if env_exists:
        try:
            env_mode_ok = (env_file.stat().st_mode & 0o077) == 0
        except OSError:
            env_mode_ok = False
    env_vars = read_openclaw_dotenv(env_file) if env_exists else {}
    agents_dir = launch_agents_dir or (Path.home() / 'Library' / 'LaunchAgents')
    primary_plist = agents_dir / f'{label}.plist'
    mobile_plist = agents_dir / f'{MOBILE_LAUNCHD_LABEL}.plist'
    if primary_plist.is_file():
        active_label, plist_file = label, primary_plist
    elif mobile_plist.is_file():
        active_label, plist_file = MOBILE_LAUNCHD_LABEL, mobile_plist
    else:
        active_label, plist_file = label, primary_plist
    hardware = inspect_host_hardware(data_dir=data_dir)
    pmset = _read_pmset_sleep_state()
    tailscale = _inspect_tailscale_summary(data_dir, plist_file, cert_path=cert_path)
    return {
        'dotenv': {
            'path': str(env_file),
            'exists': env_exists,
            'mode_0600_ok': env_mode_ok,
            'detected_keys': sorted(k for k in env_vars if k.endswith('_API_KEY') or k.startswith('TELEGRAM_')),
        },
        'launchd': {
            'label': active_label,
            'plist_path': str(plist_file),
            'installed': plist_file.is_file(),
            'install_hint': '.venv/bin/python server/service.py install-launchd',
        },
        'pmset': pmset,
        'tailscale': tailscale,
        'hardware': hardware,
    }
