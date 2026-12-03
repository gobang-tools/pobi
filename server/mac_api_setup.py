"""Inspect and configure Mac API keys and tokens cleanly for Pobi Mobile LaunchAgent."""
from __future__ import annotations

import argparse
from datetime import datetime
import getpass
import json
import os
from pathlib import Path
import plistlib
import shutil
import sys

from readiness import collect_readiness
from subscription_chat import SubscriptionChat
from tailscale_tls import (
    DEFAULT_DATA,
    DEFAULT_LABEL,
    DEFAULT_LOCAL_PORT,
    DEFAULT_PLIST,
    inspect_plist_tls,
    reload_launch_agent,
    verify_health,
)


def validate_secret(raw: str, name: str) -> str:
    """Reject empty, non-ASCII, non-printable, or whitespace-containing keys."""
    value = raw.strip()
    if not value or not value.isascii() or not value.isprintable() or any(ch.isspace() for ch in value):
        raise ValueError(f'{name} 형식이 올바르지 않습니다. 공백·줄바꿈 없는 영문/숫자/기호 키를 입력해 주세요.')
    return value


def _store_dacon_keychain(token: str) -> None:
    from keyring.backends.macOS import Keyring

    Keyring().set_password('Pobi DACON', 'submission', token)


def _atomic_write_plist_0600(plist_path: Path, data: dict) -> None:
    tmp_path = plist_path.with_name(f'.{plist_path.name}.tmp.{os.getpid()}')
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as handle:
        plistlib.dump(data, handle)
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, plist_path)


def _backup_plist(plist_path: Path, data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    backup = data_dir / f'{plist_path.name}.bak-pre-api-{stamp}'
    shutil.copy2(plist_path, backup)
    os.chmod(backup, 0o600)
    return backup


def build_status_report(*, plist_path: Path, data_dir: Path) -> dict:
    """Inspect current plist environment merged with runtime status without exposing secrets."""
    merged_env = dict(os.environ)
    if plist_path.is_file():
        with plist_path.open('rb') as handle:
            plist = plistlib.load(handle)
        plist_env = plist.get('EnvironmentVariables') or {}
        for k, v in plist_env.items():
            merged_env[str(k)] = str(v)

    chat = SubscriptionChat(data_dir)
    gemini = SubscriptionChat(data_dir, 'gemini')
    items = collect_readiness(data_dir, chat=chat, gemini=gemini, env=merged_env)
    tls_info = inspect_plist_tls(plist_path)
    return {'tls': tls_info, 'items': items}


def apply_keys(
    *,
    plist_path: Path,
    data_dir: Path,
    tago_key: str | None = None,
    heyyumi_key: str | None = None,
    dacon_token: str | None = None,
    dacon_in_plist: bool = False,
    android_serial: str | None = None,
    dry_run: bool = False,
    keychain_writer=_store_dacon_keychain,
    reload_fn=reload_launch_agent,
    health_fn=verify_health,
) -> dict:
    """Validate and apply provided API keys into LaunchAgent plist / Keychain and reload."""
    os.umask(0o077)
    if not plist_path.is_file():
        raise FileNotFoundError(f'LaunchAgent plist를 찾을 수 없습니다: {plist_path}')

    env_updates: dict[str, str] = {}
    if tago_key:
        env_updates['POBI_TAGO_SERVICE_KEY'] = validate_secret(tago_key, 'TAGO 키')
    if heyyumi_key:
        env_updates['HEYYUMI_API_KEY'] = validate_secret(heyyumi_key, 'HeyYumi 키')
    if android_serial:
        env_updates['POBI_ANDROID_SERIAL'] = validate_secret(android_serial, '안드로이드 시리얼')

    validated_dacon = validate_secret(dacon_token, 'DACON 토큰') if dacon_token else None
    keychain_target = False
    if validated_dacon:
        if dacon_in_plist:
            env_updates['POBI_DACON_TOKEN'] = validated_dacon
        else:
            keychain_target = True

    if not env_updates and not keychain_target:
        raise ValueError('변경할 키나 토큰이 하나도 입력되지 않았습니다.')

    with plist_path.open('rb') as handle:
        plist_data = plistlib.load(handle)

    existing_env = {str(k): str(v) for k, v in (plist_data.get('EnvironmentVariables') or {}).items()}
    merged_env = {**existing_env, **env_updates}

    if dry_run:
        return {
            'dry_run': True,
            'updated_env_keys': sorted(env_updates.keys()),
            'keychain_dacon_update': keychain_target,
            'all_env_keys': sorted(merged_env.keys()),
        }

    if keychain_target and validated_dacon is not None:
        keychain_writer(validated_dacon)

    backup_path = None
    if env_updates:
        backup_path = str(_backup_plist(plist_path, data_dir))
        plist_data['EnvironmentVariables'] = merged_env
        _atomic_write_plist_0600(plist_path, plist_data)
        label = str(plist_data.get('Label') or DEFAULT_LABEL)
        reload_fn(plist_path, label=label)
        tls = inspect_plist_tls(plist_path)
        fqdn = Path(tls['cert']).stem if tls['enabled'] and tls['cert'] else None
        tls_port = tls['tls_port'] if fqdn else None
        health_fn(DEFAULT_LOCAL_PORT, fqdn=fqdn, tls_port=tls_port)

    return {
        'dry_run': False,
        'updated_env_keys': sorted(env_updates.keys()),
        'keychain_dacon_updated': keychain_target,
        'backup_path': backup_path,
    }


def _prompt_optional(label: str) -> str | None:
    raw = getpass.getpass(f'{label} (없으면 Enter 건너뛰기): ').strip()
    return raw or None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Pobi Mobile Mac API 키 점검 및 일괄 등록')
    sub = parser.add_subparsers(dest='command', required=True)

    st = sub.add_parser('status', help='Mac 서비스 및 API 연결 준비 상태 확인')
    st.add_argument('--plist', type=Path, default=DEFAULT_PLIST)
    st.add_argument('--data', type=Path, default=DEFAULT_DATA)
    st.add_argument('--json', action='store_true')

    ap = sub.add_parser('apply', help='API 키/토큰 안전 반영 후 LaunchAgent 재기동')
    ap.add_argument('--plist', type=Path, default=DEFAULT_PLIST)
    ap.add_argument('--data', type=Path, default=DEFAULT_DATA)
    ap.add_argument('--tago-key')
    ap.add_argument('--heyyumi-key')
    ap.add_argument('--dacon-token')
    ap.add_argument('--dacon-in-plist', action='store_true')
    ap.add_argument('--android-serial')
    ap.add_argument('--interactive', action='store_true')
    ap.add_argument('--dry-run', action='store_true')

    args = parser.parse_args(argv)
    try:
        if args.command == 'status':
            report = build_status_report(plist_path=args.plist, data_dir=args.data)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                tls = report['tls']
                print(f"- Tailscale 18875 TLS: {'켜짐 (' + str(tls['private_ip']) + ':' + str(tls['tls_port']) + ')' if tls['enabled'] else '꺼짐'}")
                for item in report['items']:
                    mark = 'READY' if item['ready'] else 'NEED '
                    print(f"[{mark}] {item['label']}: {item['note']}")
            return 0

        tago = args.tago_key
        heyyumi = args.heyyumi_key
        dacon = args.dacon_token
        if args.interactive:
            if not tago:
                tago = _prompt_optional('POBI_TAGO_SERVICE_KEY (공공데이터포털 열차정보)')
            if not heyyumi:
                heyyumi = _prompt_optional('HEYYUMI_API_KEY (헤이유미 식당 API)')
            if not dacon:
                dacon = _prompt_optional('POBI_DACON_TOKEN (데이콘 제출 토큰)')

        result = apply_keys(
            plist_path=args.plist,
            data_dir=args.data,
            tago_key=tago,
            heyyumi_key=heyyumi,
            dacon_token=dacon,
            dacon_in_plist=args.dacon_in_plist,
            android_serial=args.android_serial,
            dry_run=args.dry_run,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        print(f'오류: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
