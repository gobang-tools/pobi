"""Build chat questions from closed choices and verified public sources."""
from datetime import date, datetime
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import time
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

import railway
from ledger import LedgerError


ROOT = Path(__file__).resolve().parent.parent
MOBILE = ROOT / 'mobile'
PACKAGE_CONFIG = MOBILE / '.dart_tool' / 'package_config.json'
TOPICS = {
    'naver': '네이버 스마트스토어 인기 상품',
    'coupang': '쿠팡 베스트 어워즈 상품',
    'contests': 'AI 공모전',
    'rail': '열차 시간표',
    'phone': '휴대폰에서 할 수 있는 부탁',
}
INTENTS = {
    'find': '조회 결과를 알려 주세요.',
    'first': '가장 먼저 볼 항목과 그 이유를 알려 주세요.',
    'compare': '확인할 수 있는 항목의 차이를 비교해 주세요.',
    'explain': '확인 기준과 이용 방법을 설명해 주세요.',
}
HELPER_TIMEOUT = 25
MAX_HELPER_BYTES = 16 * 1024
KST = ZoneInfo('Asia/Seoul')
RAIL_GUIDE = (
    '포비의 기차표 예매에서 서울·대전·동대구·부산 중 출발역과 도착역, '
    '탑승 날짜와 출발 시간대를 고르면 국토교통부 TAGO 운행 시간표를 조회할 수 있어요. '
    '당일에는 현재 한국 시각 이후 출발편을 찾아요. 잔여 좌석과 구매는 코레일에서 확인해요. '
    'https://www.korail.com/ticket/search/general'
)
PHONE_GUIDE = (
    '포비의 새 부탁에서 대상 휴대폰과 내용을 확인한 뒤 작업을 접수할 수 있어요. '
    '지정한 안드로이드폰에서는 Google 지도로 장소를 검색하거나, 쿠팡·토스쇼핑의 '
    '오늘 상품 구역을 읽을 수 있어요. 맥 근처 아이폰에서는 Apple 지도 결과나 쇼핑 앱의 '
    '표시 상품을 직접 확인해요. 지금 연결된 기기와 작업 상태는 앱의 내 기기와 작업함에서 확인해요.'
)


class ChatSourceError(LedgerError):
    """A user-visible error with a safe HTTP status and explanation."""


def _command(topic):
    compiled = ROOT / 'server' / '.build' / 'chat_facts'
    if compiled.is_file() and os.access(compiled, os.X_OK):
        return [str(compiled), topic]

    if not PACKAGE_CONFIG.is_file():
        raise ChatSourceError(503, '맥에서 포비의 공개 자료 조회 도구를 먼저 준비해 주세요.')
    # Flutter records its actual installation even when the service starts via launchd.
    configured = urlsplit(json.loads(PACKAGE_CONFIG.read_text()).get('flutterRoot', ''))
    candidates = []
    if configured.scheme == 'file' and configured.netloc in ('', 'localhost'):
        root = Path(unquote(configured.path))
        candidates.append(root / 'bin' / 'cache' / 'dart-sdk' / 'bin' / 'dart')
    dart = shutil.which('dart')
    flutter = shutil.which('flutter')
    if dart:
        candidates.append(Path(dart))
    if flutter:
        candidates.append(Path(flutter).resolve().parent / 'dart')
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate), f'--packages={PACKAGE_CONFIG}', 'bin/chat_facts.dart', topic]
    raise ChatSourceError(503, '맥에서 포비의 공개 자료 조회 도구를 먼저 준비해 주세요.')


def _read_public_feed(topic, selection):
    try:
        command = _command(topic)
        # Scope the public-feed child environment to the Dart runtime.
        env = {k: os.environ[k] for k in ('HOME', 'PATH', 'TMPDIR', 'LANG') if k in os.environ}
        env['DART_SUPPRESS_ANALYTICS'] = 'true'
        if topic == 'contests' and selection:
            # Search the entire active directory if a previously shown event moved down.
            env['POBI_CHAT_SELECTION'] = ','.join(selection)
        with subprocess.Popen(command, cwd=MOBILE, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            deadline = time.monotonic() + HELPER_TIMEOUT
            output = bytearray()
            try:
                with selectors.DefaultSelector() as poll:
                    poll.register(proc.stdout, selectors.EVENT_READ)
                    while True:
                        if not poll.select(max(0, deadline - time.monotonic())):
                            raise TimeoutError()
                        chunk = os.read(proc.stdout.fileno(), 4096)
                        if not chunk:
                            break
                        output.extend(chunk)
                        if len(output) > MAX_HELPER_BYTES or time.monotonic() >= deadline:
                            raise ValueError('feed exceeded budget')
                if proc.wait(timeout=max(0, deadline - time.monotonic())):
                    raise ValueError('feed unavailable')
            finally:
                if proc.poll() is None:
                    proc.kill()
        facts = json.loads(output)
        if (not isinstance(facts, dict) or not isinstance(facts.get('items'), list)
                or any(not isinstance(row, dict) for row in facts['items'])):
            raise ValueError('invalid feed')
        return facts
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        raise ChatSourceError(502, '공식 목록을 확인하지 못했어요. 잠시 후 다시 시도해 주세요.') from None


def lookup_trains(journey, *, allow_env_keys: bool = True):
    if not isinstance(journey, dict) or set(journey) != {'origin', 'destination', 'day', 'start', 'end'}:
        raise ChatSourceError(400, '출발·도착역, 날짜와 시간대를 확인해 주세요.')
    origin, destination = journey['origin'], journey['destination']
    start, end = journey['start'], journey['end']
    now = datetime.now(KST)
    try:
        day = date.fromisoformat(journey['day'])
        if (day.isoformat() != journey['day'] or day < now.date() or
                origin not in railway.STATIONS or destination not in railway.STATIONS or origin == destination or
                type(start) is not int or type(end) is not int or not 0 <= start <= end < 1440):
            raise ValueError()
    except (ValueError, TypeError):
        raise ChatSourceError(400, '출발·도착역, 날짜와 시간대를 확인해 주세요.') from None
    key = os.environ.get('POBI_TAGO_SERVICE_KEY') if allow_env_keys else None
    if not key:
        raise ChatSourceError(503, railway.NO_KEY[2])
    first = max(start, now.hour * 60 + now.minute + 1) if day == now.date() else start
    try:
        page = railway.fetch_page(day, key, origin, destination)
        return railway.train_options(day, first, end, page, origin, destination)
    except (OSError, http.client.HTTPException, ValueError, KeyError, AttributeError, TypeError, OverflowError):
        raise ChatSourceError(502, railway.UNAVAILABLE[2]) from None


def _selected(rows, selection):
    chosen = []
    for ref in selection:
        matches = [row for row in rows if row.get('ref') == ref]
        if len(matches) != 1:
            raise ChatSourceError(409, '앞서 본 항목을 공식 목록에서 다시 확인할 수 없어요. 목록을 새로 조회해 주세요.')
        chosen.append(matches[0])
    return chosen


def public_request(data: dict, *, allow_env_keys: bool = True) -> tuple[str, str]:
    if not isinstance(data, dict):
        raise ChatSourceError(400, '요청한 대화 주제와 항목을 확인해 주세요.')
    topic, intent = data.get('topic'), data.get('intent')
    fields = {'topic', 'intent'}
    selection = data.get('selection', [])
    if 'selection' in data:
        if (not isinstance(selection, list) or not 1 <= len(selection) <= 3 or topic == 'phone' or
                (topic == 'rail' and 'journey' not in data) or
                any(not isinstance(ref, str) or not re.fullmatch('[a-f0-9]{64}', ref) for ref in selection)
                or len(set(selection)) != len(selection)):
            raise ChatSourceError(400, '선택한 대화 항목을 확인해 주세요.')
        fields.add('selection')
    if topic == 'rail' and 'journey' in data:
        fields.add('journey')
    if (set(data) != fields or not isinstance(topic, str) or topic not in TOPICS or
            not isinstance(intent, str) or intent not in INTENTS):
        raise ChatSourceError(400, '요청한 대화 주제와 항목을 확인해 주세요.')
    question = f'{TOPICS[topic]}에 대해 {INTENTS[intent]}'
    if selection:
        instruction = ('선택한 항목을 주어진 순서로 비교해 주세요.' if intent == 'compare'
                       else '선택한 항목을 자료에 근거해 설명해 주세요.')
        question = f'{TOPICS[topic]}에서 {instruction}'
    if topic == 'rail' and 'journey' in data:
        journey = data['journey']
        trains = lookup_trains(journey) if allow_env_keys else lookup_trains(journey, allow_env_keys=False)
        result = {
            **journey, 'timeZone': 'Asia/Seoul', 'trainCount': len(trains),
            'source': railway.SOURCE, 'scope': '운행 시간표. 좌석 잔여 여부는 코레일에서 별도 확인.',
        }
        if selection:
            for row in trains:
                identity = '|'.join(row[key] for key in ('grade', 'number', 'departure', 'arrival', 'arrival_day'))
                row['ref'] = hashlib.sha256(identity.encode('utf-8')).hexdigest()
            trains = _selected(trains, selection)
        rows, key = trains[:10], 'trains'
    elif topic == 'rail':
        return question, RAIL_GUIDE
    elif topic == 'phone':
        return question, PHONE_GUIDE
    else:
        result = _read_public_feed(topic, selection)
        key = 'items'
        rows = _selected(result[key], selection) if selection else result[key]
    result[key] = [{k:v for k,v in row.items() if k != 'ref'} for row in rows]
    return question, json.dumps(result, ensure_ascii=False, separators=(',', ':'))
