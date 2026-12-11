"""Single source of truth for Mac service readiness surfaced to owner tools and mobile."""
from __future__ import annotations

import importlib.metadata
import os
from pathlib import Path
import subprocess
import urllib.request

import dacon_submission
import event_browser
from ledger import LedgerError
import openclaw_plan
import web_session


def _probe_openclaw(port: str) -> bool:
    """Return True if local OpenClaw gateway answers HTTP 200 without proxies."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{port}/', timeout=0.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _probe_adb_serials() -> list[str]:
    """Return currently attached Android serials in 'device' state."""
    try:
        proc = subprocess.run(
            ['adb', 'devices'],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    serials: list[str] = []
    for line in proc.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == 'device':
            serials.append(parts[0])
    return serials


def _safe_plan_status(client) -> dict:
    if client is None:
        return {'connected': False}
    try:
        status = client.status()
        return status if isinstance(status, dict) else {'connected': False}
    except LedgerError as exc:
        if getattr(client, 'name', '') == 'openclaw' and exc.status == 409:
            installed = openclaw_plan.resolve_openclaw_binary() is not None or '게이트웨이' in str(exc)
            return {'connected': False, 'installed': installed, 'error': str(exc)}
        return {'connected': False}
    except Exception:
        return {'connected': False}


def _dacon_sdk_ready() -> bool:
    try:
        return importlib.metadata.version('dacon_submit_api') == '0.2.2'
    except importlib.metadata.PackageNotFoundError:
        return False


def collect_readiness(
    data_dir: Path,
    *,
    chat=None,
    gemini=None,
    openclaw=None,
    env: dict[str, str] | os._Environ[str] | None = None,
    openclaw_probe=None,
    adb_probe=None,
    dacon_token_fn=None,
    include_host_only: bool = True,
) -> list[dict]:
    """Return safe, secret-free readiness items for all Mac-backed Pobi workflows."""
    if include_host_only:
        active_env = os.environ if env is None else env
    else:
        active_env = {} if env is None else env

    gem_info = _safe_plan_status(gemini)
    gpt_info = _safe_plan_status(chat)
    chrome_installed = event_browser.CHROME.is_file()
    web_session_ready = web_session.is_ready(active_env)

    gem_ready = bool(gem_info.get('connected'))
    gem_plan = str(gem_info.get('plan') or '').strip()
    gpt_ready = bool(gpt_info.get('connected'))

    items: list[dict] = [
        {
            'id': 'gemini',
            'label': 'Gemini 구독 대화',
            'ready': gem_ready,
            'category': 'ready' if gem_ready else 'needs_setup',
            'note': f'연결됨 ({gem_plan})' if gem_ready and gem_plan else ('연결됨' if gem_ready else '맥에서 Gemini 구독 연결 필요'),
        },
        {
            'id': 'chatgpt',
            'label': 'ChatGPT 구독 대화',
            'ready': gpt_ready,
            'category': 'ready' if gpt_ready else 'needs_setup',
            'note': '연결됨' if gpt_ready else '맥에서 ChatGPT OAuth 연결 필요',
        },
    ]

    if include_host_only:
        claw_info = _safe_plan_status(openclaw)
        has_tago = bool(str(active_env.get('POBI_TAGO_SERVICE_KEY', '')).strip())
        has_heyyumi = bool(str(active_env.get('HEYYUMI_API_KEY', '')).strip())
        token_reader = dacon_submission.read_token if dacon_token_fn is None else dacon_token_fn
        try:
            has_dacon_token = bool(token_reader())
        except Exception:
            has_dacon_token = False
        sdk_ok = _dacon_sdk_ready()

        raw_port = str(active_env.get('POBI_OPENCLAW_PORT') or '18789').strip()
        openclaw_port = raw_port if raw_port.isdecimal() and 1 <= int(raw_port) <= 65535 else '18789'
        check_openclaw = _probe_openclaw if openclaw_probe is None else openclaw_probe
        openclaw_ok = bool(check_openclaw(openclaw_port))

        serial = str(active_env.get('POBI_ANDROID_SERIAL', '')).strip()
        check_adb = _probe_adb_serials if adb_probe is None else adb_probe
        attached_serials = list(check_adb())
        android_ready = bool(serial) and serial in attached_serials

        if openclaw is not None:
            claw_agent_ready = bool(claw_info.get('connected'))
            claw_installed = bool(claw_info.get('installed', claw_agent_ready))
        else:
            from openclaw_plan import OpenClawPlan
            claw_state = _safe_plan_status(OpenClawPlan(data_dir, gateway_probe=check_openclaw))
            claw_agent_ready = bool(claw_state.get('connected'))
            claw_installed = bool(claw_state.get('installed'))

        items.extend([
            {
                'id': 'tago_rail',
                'label': '기차표 예매 (코레일+)',
                'ready': True,
                'category': 'ready',
                'note': 'TAGO 시간표 + 코레일+ 바로 이동 가능' if has_tago else '조건 선택 후 코레일+ 앱·공식 웹으로 바로 이동 (TAGO 키 불필요)',
            },
            {
                'id': 'heyyumi_dining',
                'label': '식당 빈자리·예약 (HeyYumi)',
                'ready': has_heyyumi,
                'category': 'ready' if has_heyyumi else 'needs_setup',
                'note': '매장 좌석 문의·예약 가능' if has_heyyumi else 'HEYYUMI_API_KEY 설정 필요',
            },
            {
                'id': 'dacon_submit',
                'label': '데이콘 파일·코드 제출',
                'ready': sdk_ok and has_dacon_token,
                'category': 'ready' if (sdk_ok and has_dacon_token) else 'needs_setup',
                'note': (
                    '제출 준비됨'
                    if sdk_ok and has_dacon_token
                    else 'dacon_submit_api SDK 확인 필요'
                    if not sdk_ok
                    else '키체인(Pobi DACON) 또는 POBI_DACON_TOKEN 설정 필요'
                ),
            },
            {
                'id': 'openclaw_agent',
                'label': 'OpenClaw 장기기억 비서 연동',
                'ready': claw_agent_ready,
                'category': 'ready' if claw_agent_ready else 'needs_setup',
                'note': (
                    'OpenClaw 상시 에이전트 세션 연결됨'
                    if claw_agent_ready
                    else f'맥 OpenClaw({openclaw_port}) 게이트웨이 연결 필요'
                    if claw_installed
                    else 'OpenClaw 미설치 (Gemini·ChatGPT 모드로 동작)'
                ),
            },
            {
                'id': 'openclaw_web',
                'label': '맥 웹 상품·장소 조회',
                'ready': openclaw_ok,
                'category': 'ready' if openclaw_ok else 'needs_setup',
                'note': 'OpenClaw 브라우저 준비됨' if openclaw_ok else f'맥 OpenClaw({openclaw_port}) 연결 확인 필요',
            },
            {
                'id': 'android_usb',
                'label': '집 안드로이드 USB',
                'ready': android_ready,
                'category': 'ready' if android_ready else 'needs_setup',
                'note': (
                    '지정 안드로이드 USB 연결됨'
                    if android_ready
                    else 'POBI_ANDROID_SERIAL은 설정됨 · USB 연결 대기 중'
                    if serial
                    else 'POBI_ANDROID_SERIAL 설정 및 USB 연결 필요'
                ),
            },
        ])

    items.extend([
        {
            'id': 'chrome_events',
            'label': '서울시 행사·Chrome 제출',
            'ready': chrome_installed,
            'category': 'ready' if chrome_installed else 'needs_setup',
            'note': '목록 탐색 즉시 가능 · 제출은 포비 전용 Chrome 탭 필요' if chrome_installed else 'Google Chrome 설치 필요',
        },
        {
            'id': 'pobi_chrome',
            'label': '포비 전용 Chrome 웹 에이전트',
            'ready': web_session_ready,
            'category': 'ready' if web_session_ready else 'needs_setup',
            'note': '격리 Chrome 프로필 준비됨 · 사이트 1회 로그인 후 원격 탐색·승인 가능' if web_session_ready else 'Google Chrome 및 Playwright 설치 필요',
        },
        {
            'id': 'repurchase_owner',
            'label': '재구매 실계정 비교',
            'ready': False,
            'category': 'manual_boundary',
            'note': '샘플 비교만 지원 · 실판매처 조회 어댑터 미연동',
        },
    ])
    return items
