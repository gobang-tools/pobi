"""Declarative Zero-Network Mini-App schema, 0600 Vault (max 32), live local read-only bindings,
and sanitized .remedyapp/.pobiapp template sharing."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import inspect
import json
import logging
import math
from pathlib import Path
import re
import threading
import uuid

from agent_memory import KST, AgentMemory, _atomic_write_json_0600
from ledger import LedgerError
from reservation_ledger import ReservationLedger
from subscription_chat import SubscriptionChat

MAX_MINI_APPS = 32
MAX_PINNED = 2
MAX_BLOCKS = 12
MAX_PAYLOAD_BYTES = 32768
MAX_PERSONAL_MUTATION_HISTORY = 64
MINIAPP_FORMAT = 'pobi-miniapp-v1'
_ACCEPTED_FORMATS = frozenset({'remedy-miniapp-v1', 'pobi-miniapp-v1'})

ALLOWED_SCOPES = frozenset({'personal'})
ALLOWED_PATCH_OPS = frozenset({'append_item', 'toggle_check', 'update_item'})
_MUTATION_ID_RE = re.compile(r'^[A-Za-z0-9._:-]{1,128}$')

ALLOWED_BLOCK_TYPES = frozenset({
    'checklist',
    'decision_picker',
    'split_calc',
    'tracker_log',
    'comparison_table',
    'live_source_bind',
})
ALLOWED_CATEGORIES = frozenset({'naver', 'travel', 'money', 'daily'})
ALLOWED_THEMES = frozenset({'mint', 'peach', 'lavender', 'butter', 'sky', 'rose'})
ALLOWED_LIVE_SOURCES = frozenset({'briefing', 'watches', 'favorite_bus', 'reservation_ledger'})

_DEFAULT_CATEGORY_THEME = {
    'naver': 'mint',
    'travel': 'sky',
    'money': 'butter',
    'daily': 'lavender',
}
_DEFAULT_CATEGORY_EMOJI = {
    'naver': '🌿',
    'travel': '🧳',
    'money': '💸',
    'daily': '✨',
}

_FORBIDDEN_CONTENT_RE = re.compile(
    r'<\s*/?\s*[A-Za-z!][^>]*>|on[a-z]+\s*=|(?:javascript|vbscript|file|ftp|data)\s*:|'
    r'https?://|www\.|\b[A-Za-z0-9-]+\.(?:com|net|org|kr|co\.kr|io|ai)\b',
    re.IGNORECASE,
)

_MINIAPP_SENSITIVE_PATTERNS = (
    re.compile(
        r'비밀번호|패스워드|(?<!예|장|수)비번|주민번호|주민등록|인증번호|보안카드|카드번호|계좌번호|통장번호|'
        r'여권번호|계좌\s*잔액|(?<![A-Za-z0-9])(?:cvv|cvc|otp)(?![A-Za-z0-9])',
        re.IGNORECASE,
    ),
    re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'),
    re.compile(r'(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    re.compile(r'(?<!\d)0(?:2|[3-6]\d)[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    re.compile(r'(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)'),
    re.compile(r'(?<!\d)(?:\d[- ]?){13,}(?!\d)'),
    re.compile(
        r'(?:sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|gh[po]_[A-Za-z0-9]{20,}|'
        r'xox[baprs]-[A-Za-z0-9-]{10,}|BEGIN [A-Z ]*PRIVATE KEY)'
    ),
)


def contains_miniapp_sensitive_text(text: str) -> str | None:
    if not isinstance(text, str):
        return '민감 정보나 금융 정보는 미니앱에 저장할 수 없어요.'
    for pattern in _MINIAPP_SENSITIVE_PATTERNS:
        if pattern.search(text):
            return '민감 정보나 금융 정보는 미니앱에 저장할 수 없어요.'
    return None


def _clean_text(value, *, max_len: int, field: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        if allow_empty and value is None:
            return ''
        raise LedgerError(400, f'{field} 형식을 확인해 주세요.')
    cleaned = ' '.join(value.split()).strip()
    if not cleaned:
        if allow_empty:
            return ''
        raise LedgerError(400, f'{field} 내용을 입력해 주세요.')
    if len(cleaned) > max_len or any(ord(ch) < 32 for ch in cleaned):
        raise LedgerError(400, f'{field} 길이나 문자를 확인해 주세요.')
    if _FORBIDDEN_CONTENT_RE.search(cleaned):
        raise LedgerError(400, f'{field}에는 스크립트나 외부 인터넷 주소를 넣을 수 없어요.')
    if contains_miniapp_sensitive_text(cleaned):
        raise LedgerError(400, '민감 정보나 금융 정보는 미니앱에 저장할 수 없어요.')
    return cleaned


def _clean_emoji(value, default: str = '') -> str:
    if not isinstance(value, str):
        return default
    cleaned = ''.join(value.split()).strip()
    if not cleaned or len(cleaned) > 8 or any(ord(ch) < 32 for ch in cleaned):
        return default
    if _FORBIDDEN_CONTENT_RE.search(cleaned) or contains_miniapp_sensitive_text(cleaned):
        return default
    if re.search(r'[A-Za-z0-9]', cleaned):
        return default
    return cleaned


def _validate_block(raw_blk: dict, idx: int) -> dict:
    if not isinstance(raw_blk, dict):
        raise LedgerError(400, '미니앱 블록 형식을 확인해 주세요.')
    btype = raw_blk.get('type')
    if btype not in ALLOWED_BLOCK_TYPES:
        raise LedgerError(400, '허용된 선언형 블록 종류만 사용할 수 있어요.')
    bid_raw = str(raw_blk.get('id') or f'blk_{idx + 1}').strip()
    if contains_miniapp_sensitive_text(bid_raw) or _FORBIDDEN_CONTENT_RE.search(bid_raw):
        raise LedgerError(400, '민감 정보나 금지된 문자열을 블록 ID에 넣을 수 없어요.')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,24}', bid_raw):
        bid_raw = f'blk_{idx + 1}'
    title = _clean_text(raw_blk.get('title') or btype, max_len=48, field='블록 제목')
    blk: dict = {'id': bid_raw, 'type': btype, 'title': title}
    subtitle = _clean_text(raw_blk.get('subtitle'), max_len=80, field='블록 보조 설명', allow_empty=True)
    if subtitle:
        blk['subtitle'] = subtitle
    icon = _clean_emoji(raw_blk.get('icon'))
    if icon:
        blk['icon'] = icon

    if btype == 'checklist':
        items_raw = raw_blk.get('items')
        if not isinstance(items_raw, list) or not items_raw or not all(isinstance(it, str) for it in items_raw):
            raise LedgerError(400, '체크리스트에는 1개 이상의 문자열 항목이 필요해요.')
        blk['items'] = [
            _clean_text(item, max_len=60, field='체크리스트 항목')
            for item in items_raw[:20]
        ]
    elif btype == 'decision_picker':
        opts_raw = raw_blk.get('options')
        if not isinstance(opts_raw, list) or len(opts_raw) < 2 or not all(isinstance(opt, str) for opt in opts_raw):
            raise LedgerError(400, '랜덤/결정 고르기에는 2개 이상 문자열 선택지가 필요해요.')
        blk['options'] = [
            _clean_text(opt, max_len=40, field='선택지')
            for opt in opts_raw[:12]
        ]
    elif btype == 'split_calc':
        total = raw_blk.get('total_krw', 0)
        people = raw_blk.get('people', 2)
        if type(total) is not int or total < 0 or total > 100_000_000:
            total = 0
        if type(people) is not int or people < 1 or people > 50:
            people = 2
        blk['total_krw'] = total
        blk['people'] = people
        labels_raw = raw_blk.get('labels') or []
        if not isinstance(labels_raw, list) or not all(isinstance(l, str) for l in labels_raw):
            raise LedgerError(400, '참여자 이름 형식을 확인해 주세요.')
        blk['labels'] = [_clean_text(l, max_len=24, field='참여자') for l in labels_raw[:12]]
    elif btype == 'tracker_log':
        blk['unit'] = _clean_text(raw_blk.get('unit') or '회', max_len=16, field='단위')
        target = raw_blk.get('target')
        blk['target'] = target if type(target) is int and 1 <= target <= 1_000_000 else None
    elif btype == 'comparison_table':
        cols_raw = raw_blk.get('columns') or []
        rows_raw = raw_blk.get('rows') or []
        if not isinstance(cols_raw, list) or not cols_raw or not all(isinstance(c, str) for c in cols_raw):
            raise LedgerError(400, '비교표에는 1개 이상의 문자열 열 이름이 필요해요.')
        cols = [_clean_text(c, max_len=24, field='표 열') for c in cols_raw[:5]]
        rows: list[list[str]] = []
        if isinstance(rows_raw, list):
            for r in rows_raw[:12]:
                if isinstance(r, list) and all(isinstance(cell, str) for cell in r):
                    rows.append([
                        _clean_text(cell, max_len=40, field='표 셀', allow_empty=True)
                        for cell in r[: len(cols)]
                    ])
        blk['columns'] = cols
        blk['rows'] = rows
    elif btype == 'live_source_bind':
        source = raw_blk.get('source')
        if source not in ALLOWED_LIVE_SOURCES:
            raise LedgerError(400, '허용된 로컬 읽기 전용 데이터 소스만 연결할 수 있어요.')
        blk['source'] = source
    return blk


def validate_mini_app_spec(raw: dict) -> dict:
    """Validate and normalize a declarative Zero-Network Mini-App specification."""
    if not isinstance(raw, dict):
        raise LedgerError(400, '미니앱 정의 형식을 확인해 주세요.')
    raw_bytes = len(json.dumps(raw, ensure_ascii=False).encode('utf-8'))
    if raw_bytes > MAX_PAYLOAD_BYTES:
        raise LedgerError(413, '미니앱 데이터 크기는 32KB 이하만 지원해요.')

    title = _clean_text(raw.get('title'), max_len=48, field='미니앱 이름')
    desc = _clean_text(raw.get('description') or '', max_len=140, field='설명', allow_empty=True)
    cat = str(raw.get('category') or 'daily').strip().lower()
    if cat not in ALLOWED_CATEGORIES:
        cat = 'daily'
    theme = str(raw.get('theme') or '').strip().lower()
    if theme not in ALLOWED_THEMES:
        theme = _DEFAULT_CATEGORY_THEME[cat]
    icon_emoji = _clean_emoji(raw.get('icon_emoji'), _DEFAULT_CATEGORY_EMOJI[cat])

    blocks_raw = raw.get('blocks')
    if not isinstance(blocks_raw, list) or not blocks_raw:
        raise LedgerError(400, '미니앱에는 최소 1개 블록이 필요해요.')
    if len(blocks_raw) > MAX_BLOCKS:
        raise LedgerError(400, f'미니앱 블록은 최대 {MAX_BLOCKS}개까지 넣을 수 있어요.')

    blocks = [_validate_block(blk, idx) for idx, blk in enumerate(blocks_raw)]
    return {
        'title': title,
        'description': desc,
        'category': cat,
        'theme': theme,
        'icon_emoji': icon_emoji,
        'blocks': blocks,
    }


def _check_state_node(node, depth: int = 0) -> None:
    if depth > 16:
        raise LedgerError(400, '상태 구조가 너무 깊어요.')
    if isinstance(node, bool) or node is None:
        return
    if isinstance(node, (int, float)):
        if not math.isfinite(node):
            raise LedgerError(400, '유효하지 않은 숫자 값이에요.')
        if contains_miniapp_sensitive_text(str(node)):
            raise LedgerError(400, '민감 정보나 금융 정보는 저장할 수 없어요.')
        return
    if isinstance(node, str):
        if any(ord(ch) < 32 for ch in node):
            raise LedgerError(400, '상태 값에 제어 문자를 넣을 수 없어요.')
        if _FORBIDDEN_CONTENT_RE.search(node):
            raise LedgerError(400, '상태 값에 스크립트나 외부 인터넷 주소를 넣을 수 없어요.')
        if contains_miniapp_sensitive_text(node):
            raise LedgerError(400, '민감 정보나 금융 정보는 저장할 수 없어요.')
        return
    if isinstance(node, dict):
        for k, v in node.items():
            _check_state_node(str(k), depth + 1)
            _check_state_node(v, depth + 1)
        return
    if isinstance(node, list):
        for item in node:
            _check_state_node(item, depth + 1)


def _sanitize_state(raw_state) -> dict:
    if not isinstance(raw_state, dict):
        raise LedgerError(400, '미니앱 상태 형식을 확인해 주세요.')
    _check_state_node(raw_state)
    try:
        encoded = json.dumps(raw_state, ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (TypeError, ValueError):
        raise LedgerError(400, '미니앱 상태 형식을 확인해 주세요.')
    if len(encoded) > 16384:
        raise LedgerError(413, '미니앱 상태 데이터가 너무 커요.')
    return deepcopy(raw_state)


_STARTER_TEMPLATES = (
    {
        'template_id': 'naver_outing_pack',
        'title': '네이버 예약·쇼핑 외출 보드',
        'description': '오늘 예약한 일정과 외출 준비물, 귀가 수단 결정을 한 화면에서 확인해요.',
        'category': 'naver',
        'theme': 'mint',
        'icon_emoji': '🌿',
        'blocks': [
            {'id': 'live_sched', 'type': 'live_source_bind', 'title': '다가오는 예약·브리핑', 'icon': '📅', 'source': 'reservation_ledger'},
            {
                'id': 'prep_list',
                'type': 'checklist',
                'title': '외출 전 챙기기',
                'icon': '🎒',
                'subtitle': '현관 나서기 전 30초 점검',
                'items': ['🪪 교통카드·모바일 티켓 확인', '🔋 보조배터리 챙기기', '⏰ 예약 시간 10분 전 도착'],
            },
            {
                'id': 'pick_move',
                'type': 'decision_picker',
                'title': '오늘 귀가·저녁 정하기',
                'icon': '🎲',
                'options': ['🚇 지하철 이동', '🚕 택시 타기', '☕ 근처 카페 들르기'],
            },
        ],
    },
    {
        'template_id': 'dutch_pay_calc',
        'title': '모임 정산·N빵 계산기',
        'description': '총액과 인원수만 넣으면 1인당 부담액과 자투리를 바로 계산해요.',
        'category': 'money',
        'theme': 'butter',
        'icon_emoji': '💸',
        'blocks': [
            {'id': 'split_main', 'type': 'split_calc', 'title': '더치페이 계산', 'icon': '🧾', 'total_krw': 60000, 'people': 3, 'labels': ['1번', '2번', '3번']},
            {'id': 'pay_checks', 'type': 'checklist', 'title': '정산 확인 목록', 'icon': '✅', 'items': ['🧾 영수증 합계 확인', '💬 각자 송금 여부 표시']},
            {'id': 'expense_log', 'type': 'tracker_log', 'title': '차수별 지출 기록', 'icon': '📝', 'unit': '원'},
        ],
    },
    {
        'template_id': 'trip_seat_checklist',
        'title': '기차·버스 출장 체크리스트',
        'description': '단골 노선·감시 현황 연동과 출발 전 점검표, 수단별 비교표를 묶었어요.',
        'category': 'travel',
        'theme': 'sky',
        'icon_emoji': '🚄',
        'blocks': [
            {'id': 'bus_bind', 'type': 'live_source_bind', 'title': '내 단골 버스 연동', 'icon': '🚌', 'source': 'favorite_bus'},
            {'id': 'watch_bind', 'type': 'live_source_bind', 'title': '빈자리 감시 현황', 'icon': '👀', 'source': 'watches'},
            {'id': 'pack_list', 'type': 'checklist', 'title': '출발 체크리스트', 'icon': '🧳', 'items': ['🎫 코레일·티머니 예매 시간 확인', '🔋 모바일 승차권 배터리 확인', '☂️ 우산·외투 챙기기']},
            {
                'id': 'mode_cmp',
                'type': 'comparison_table',
                'title': '이동 수단 빠른 비교',
                'icon': '📊',
                'columns': ['수단', '소요', '장점'],
                'rows': [['KTX', '2시간 33분', '가장 빠름'], ['고속버스', '3시간 25분', '직통 좌석']],
            },
        ],
    },
)


def starter_templates() -> list[dict]:
    return [deepcopy(t) for t in _STARTER_TEMPLATES]


def _parse_prompt_items(prompt: str) -> list[str]:
    cleaned = re.sub(r'(?:체크리스트|미니앱|만들어\s*줘|만들어|제작해\s*줘|보드|루틴|용)$', '', prompt).strip()
    parts = [p.strip(' -•·0123456789.)') for p in re.split(r'[,/\n+·]+', cleaned)]
    items = [p for p in parts if 2 <= len(p) <= 36 and p not in {'만들기', '보여줘', '추천'}]
    return items[:8]


_DOMESTIC_RAIL_TOKENS = ('기차', '버스', 'ktx', 'srt', '코레일', '고속버스', '시외버스', '열차', '출장')
_TRIP_KEYWORDS = (
    '여행', '일정', '방콕', '태국', '도쿄', '오사카', '일본', '다낭', '베트남',
    '발리', '유럽', '해외', '제주', '휴가', '트립', '항공', '비행기',
)
_OVERSEAS_TRIP_TOKENS = (
    '방콕', '태국', '도쿄', '오사카', '일본', '다낭', '베트남', '발리',
    '유럽', '미국', '싱가포르', '대만', '해외', '항공', '비행기', '여권',
)


def _build_offline_trip_board(prompt: str, low: str) -> dict:
    parsed = _parse_prompt_items(prompt)
    is_overseas = any(tok in low for tok in _OVERSEAS_TRIP_TOKENS)
    return {
        'title': prompt[:32].strip() if len(prompt.strip()) <= 32 else '여행 일정 · 준비 체크리스트',
        'description': '일정과 준비물을 자유롭게 추가하고 완료 표시를 남기는 편집형 여행 보드예요.',
        'category': 'travel',
        'theme': 'peach' if any(t in low for t in ('제주', '방콕', '휴가', '발리', '다낭')) else 'sky',
        'icon_emoji': '✈️' if is_overseas else ('🏝️' if '제주' in low else '🧳'),
        'blocks': [
            {
                'id': 'trip_schedule',
                'type': 'checklist',
                'title': '여행 일정표',
                'icon': '🗓️',
                'subtitle': '가고 싶은 장소나 일정을 추가하고 체크해 보세요',
                'items': parsed or [
                    '✈️ 항공·숙소 예약 내역 확인',
                    '🗓️ 1일차 도착 및 숙소 체크인',
                    '🍽️ 가고 싶은 맛집·명소 추가하기',
                ],
            },
            {
                'id': 'trip_packing',
                'type': 'checklist',
                'title': '출발 전 준비물',
                'icon': '🧳',
                'items': [
                    '🛂 여권·신분증 및 결제 수단 챙기기' if is_overseas else '🪪 신분증·결제 수단 챙기기',
                    '🔋 보조배터리·충전기·어댑터 챙기기',
                    '💊 상비약·우산·여벌 옷 챙기기',
                ],
            },
            {
                'id': 'trip_budget',
                'type': 'split_calc',
                'title': '여행 경비 정산',
                'icon': '💸',
                'total_krw': 0,
                'people': 2,
                'labels': [],
            },
        ],
    }


def _strip_live_bind_blocks(spec: dict) -> dict:
    blocks = [b for b in (spec.get('blocks') or []) if not (isinstance(b, dict) and b.get('type') == 'live_source_bind')]
    if blocks:
        spec['blocks'] = blocks
    return spec


def _compose_offline_from_prompt(prompt: str, *, allow_live_bind: bool = True) -> dict:
    low = prompt.lower()
    if any(tok in low for tok in ('더치', 'n빵', '정산', '나누', '계산')):
        base = deepcopy(_STARTER_TEMPLATES[1])
        base['title'] = prompt[:32].strip() if len(prompt.strip()) <= 32 else '모임 정산·N빵 계산기'
        return base
    if any(tok in low for tok in _OVERSEAS_TRIP_TOKENS):
        return _build_offline_trip_board(prompt, low)
    if any(tok in low for tok in _DOMESTIC_RAIL_TOKENS):
        base = deepcopy(_STARTER_TEMPLATES[2])
        base['title'] = prompt[:32].strip() if len(prompt.strip()) <= 32 else base['title']
        base['theme'] = 'peach' if '제주' in prompt or '여행' in prompt else 'sky'
        base['icon_emoji'] = '🏝️' if '제주' in prompt else '🧳'
        return base if allow_live_bind else _strip_live_bind_blocks(base)
    if any(tok in low for tok in _TRIP_KEYWORDS):
        return _build_offline_trip_board(prompt, low)
    if any(tok in low for tok in ('네이버', '외출', '예약', '쇼핑', '비교')):
        base = deepcopy(_STARTER_TEMPLATES[0])
        base['title'] = prompt[:32].strip() if len(prompt.strip()) <= 32 else base['title']
        return base if allow_live_bind else _strip_live_bind_blocks(base)
    if any(tok in low for tok in ('물', '운동', '습관', '루틴', '기록', '트래커', '공부', '독서')):
        parsed = _parse_prompt_items(prompt)
        return {
            'title': prompt[:28].strip() or '매일 감성 루틴 트래커',
            'description': '도장 찍듯 하나씩 채워가는 나만의 오프라인 데일리 보드예요.',
            'category': 'daily',
            'theme': 'mint',
            'icon_emoji': '💧' if '물' in low else '🌱',
            'blocks': [
                {'id': 'day_track', 'type': 'tracker_log', 'title': '오늘 실천 스탬프', 'icon': '🎯', 'unit': '잔' if '물' in low else '회', 'target': 8 if '물' in low else 5},
                {'id': 'day_checks', 'type': 'checklist', 'title': '함께 지킬 루틴', 'icon': '✨', 'items': parsed or ['🌱 오늘 목표 1회 시작하기', '💧 가벼운 물 한 잔 마시기', '🌙 자기 전 완료 표시하기']},
            ],
        }
    parsed = _parse_prompt_items(prompt)
    return {
        'title': prompt[:28].strip() or '맞춤 체크리스트 보드',
        'description': '대화 요청을 바탕으로 깔끔하고 아기자기하게 구성한 오프라인 미니앱이에요.',
        'category': 'daily',
        'theme': 'peach' if any(t in low for t in ('메뉴', '점심', '저녁', '카페', '데이트')) else 'lavender',
        'icon_emoji': '🍽️' if any(t in low for t in ('메뉴', '점심', '저녁')) else '✨',
        'blocks': [
            {'id': 'chk_1', 'type': 'checklist', 'title': '차근차근 할 일', 'icon': '📝', 'items': parsed or ['🌟 1단계 핵심 준비하기', '🫧 2단계 빠진 것 점검하기']},
            {'id': 'pick_1', 'type': 'decision_picker', 'title': '고민 덜어주는 선택 도우미', 'icon': '🎲', 'options': parsed[:4] if len(parsed) >= 2 else ['✨ 가볍게 먼저 시작', '🍵 잠깐 정리 후 진행']},
        ],
    }


def build_mini_app_reply_schema(*, allow_live_bind: bool = True) -> dict:
    """JSON schema for declarative mini-app synthesis (Ollama structured decoding)."""
    allowed_types = ALLOWED_BLOCK_TYPES if allow_live_bind else (ALLOWED_BLOCK_TYPES - {'live_source_bind'})
    block_props: dict = {
        'id': {'type': 'string'},
        'type': {'type': 'string', 'enum': sorted(allowed_types)},
        'title': {'type': 'string'},
        'subtitle': {'type': 'string'},
        'icon': {'type': 'string'},
        'items': {'type': 'array', 'items': {'type': 'string'}},
        'options': {'type': 'array', 'items': {'type': 'string'}},
        'total_krw': {'type': 'integer'},
        'people': {'type': 'integer'},
        'labels': {'type': 'array', 'items': {'type': 'string'}},
        'unit': {'type': 'string'},
        'target': {'anyOf': [{'type': 'integer'}, {'type': 'null'}]},
        'columns': {'type': 'array', 'items': {'type': 'string'}},
        'rows': {'type': 'array', 'items': {'type': 'array', 'items': {'type': 'string'}}},
    }
    if allow_live_bind:
        block_props['source'] = {'type': 'string', 'enum': sorted(ALLOWED_LIVE_SOURCES)}
    block_schema = {
        'type': 'object',
        'properties': block_props,
        'required': ['type', 'title'],
    }
    return {
        'type': 'object',
        'properties': {
            'title': {'type': 'string'},
            'description': {'type': 'string'},
            'category': {'type': 'string', 'enum': sorted(ALLOWED_CATEGORIES)},
            'theme': {'type': 'string', 'enum': sorted(ALLOWED_THEMES)},
            'icon_emoji': {'type': 'string'},
            'blocks': {'type': 'array', 'items': block_schema},
        },
        'required': ['title', 'blocks'],
    }


def _build_mini_app_llm_instructions(*, allow_live_bind: bool = True) -> str:
    live_line = (
        '- "live_source_bind": {"id":"b6","type":"live_source_bind","icon":"📅","title":"...","source":"briefing"|"watches"|"favorite_bus"|"reservation_ledger"}\n'
        if allow_live_bind
        else '함께 쓰는 보드이므로 개인 실시간 연동 블록은 포함하지 마세요.\n'
    )
    return (
        '당신은 소유자의 개인 비서 내부에서 오프라인으로 동작하는 "아기자기하고 실용적인 선언형 미니앱" 디자이너입니다.\n'
        '절대로 HTML, <script>, <tag>, URL(https://), 도메인(.com 등), 개인정보, 외부 네트워크 코드를 출력하지 마세요.\n'
        '사용자의 요청 의도에 맞춰 보기 좋게 이모지(🎯, 🌿, 🧳, 🍰 등)를 곁들인 2~4개의 블록을 조합하세요.\n'
        '각 block.type 과 필수 키 규약:\n'
        '- "checklist": {"id":"b1","type":"checklist","icon":"🎒","title":"...","subtitle":"...","items":["🪥 항목1","🔋 항목2"]}\n'
        '- "decision_picker": {"id":"b2","type":"decision_picker","icon":"🎲","title":"...","options":["🍜 후보1","🍣 후보2"]}\n'
        '- "split_calc": {"id":"b3","type":"split_calc","icon":"💸","title":"...","total_krw":60000,"people":3,"labels":["민수","지우","서연"]}\n'
        '- "tracker_log": {"id":"b4","type":"tracker_log","icon":"🌱","title":"...","unit":"회","target":5}\n'
        '- "comparison_table": {"id":"b5","type":"comparison_table","icon":"📊","title":"...","columns":["항목","장점","메모"],"rows":[["A","빠름","추천"],["B","여유","저렴"]]}\n'
        + live_line +
        '출력 형식 (JSON 객체 하나만 출력, 설명 문장 금지):\n'
        '{"title":"<48자 이내>","description":"<140자 이내>","category":"naver|travel|money|daily","theme":"mint|peach|lavender|butter|sky|rose","icon_emoji":"🌸","blocks":[...]}'
    )


_MINIAPP_LLM_INSTRUCTIONS = _build_mini_app_llm_instructions(allow_live_bind=True)


def _extract_string_list(val) -> list[str]:
    if not isinstance(val, list):
        return []
    out: list[str] = []
    for item in val:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            for k in ('label', 'text', 'title', 'name', 'value'):
                v = item.get(k)
                if isinstance(v, str) and v.strip():
                    out.append(v.strip())
                    break
    return out


def _coerce_int(val, default: int) -> int:
    if type(val) is int:
        return val
    if isinstance(val, float):
        return int(round(val)) if math.isfinite(val) else default
    if isinstance(val, str):
        m = re.search(r'-?\d[\d,]*(?:\.\d+)?', val)
        if m:
            try:
                num = float(m.group(0).replace(',', ''))
                if math.isfinite(num):
                    return int(round(num))
            except (ValueError, OverflowError):
                return default
    return default


def _normalize_live_source(raw_source) -> str:
    src = str(raw_source or '').strip().lower()
    if src in ALLOWED_LIVE_SOURCES:
        return src
    if any(k in src for k in ('calendar', 'schedule', 'reservation', '캘린더', '일정', '예약')):
        return 'reservation_ledger'
    if any(k in src for k in ('bus', '버스', '단골')):
        return 'favorite_bus'
    if any(k in src for k in ('watch', '감시', '알림')):
        return 'watches'
    if any(k in src for k in ('brief', '브리핑', '오늘')):
        return 'briefing'
    return 'briefing'


def _clamp_str(val, limit: int) -> str:
    raw = '' if val is None else str(val)
    return ' '.join(raw.split()).strip()[:limit]


def _sanitize_llm_text(val, limit: int, *, fallback: str = '') -> str:
    """Strip LLM-generated URLs/domains/tags cleanly; drop if sensitive keywords remain."""
    raw = '' if val is None else str(val)
    cleaned = _FORBIDDEN_CONTENT_RE.sub(' ', raw)
    cleaned = re.sub(r'[<>]', ' ', cleaned)
    cleaned = ' '.join(cleaned.split()).strip()[:limit]
    if not cleaned or _FORBIDDEN_CONTENT_RE.search(cleaned) or contains_miniapp_sensitive_text(cleaned):
        return fallback
    return cleaned


def _coerce_llm_candidate(raw: dict, prompt: str) -> dict:
    """Normalize minor Gemini JSON shape drift while preserving schema guarantees."""
    if not isinstance(raw, dict):
        raise ValueError('not a dict')
    title = _sanitize_llm_text(raw.get('title') or raw.get('name') or prompt[:36], 48, fallback='맞춤 미니앱')
    desc = _sanitize_llm_text(raw.get('description') or raw.get('summary') or '', 140, fallback='')
    cat = str(raw.get('category') or 'daily').strip().lower()
    if cat not in ALLOWED_CATEGORIES:
        cat = 'daily'
    theme = str(raw.get('theme') or '').strip().lower()
    if theme not in ALLOWED_THEMES:
        theme = _DEFAULT_CATEGORY_THEME[cat]
    icon_emoji = _clean_emoji(raw.get('icon_emoji') or raw.get('emoji'), _DEFAULT_CATEGORY_EMOJI[cat])

    raw_blocks = raw.get('blocks') or raw.get('widgets') or raw.get('cards') or []
    if not isinstance(raw_blocks, list):
        raise ValueError('blocks missing')

    valid_blocks: list[dict] = []
    for idx, rb in enumerate(raw_blocks):
        if not isinstance(rb, dict):
            continue
        b = deepcopy(rb)
        b['title'] = _sanitize_llm_text(b.get('title') or b.get('name'), 48, fallback='맞춤 블록')
        if b.get('subtitle') is not None:
            sub_txt = _sanitize_llm_text(b.get('subtitle'), 80, fallback='')
            if sub_txt:
                b['subtitle'] = sub_txt
            else:
                b.pop('subtitle', None)
        btype = str(b.get('type') or '').strip().lower()
        if not btype:
            if any(k in b for k in ('items', 'tasks', 'steps', 'list', 'todos')):
                btype = 'checklist'
            elif any(k in b for k in ('options', 'choices', 'candidates')):
                btype = 'decision_picker'
            elif any(k in b for k in ('total_krw', 'total', 'amount', 'people')):
                btype = 'split_calc'
            elif any(k in b for k in ('columns', 'headers', 'cols')):
                btype = 'comparison_table'
            elif any(k in b for k in ('unit', 'target', 'daily_target', 'goal')):
                btype = 'tracker_log'
            elif 'source' in b:
                btype = 'live_source_bind'
        b['type'] = btype

        if btype == 'checklist':
            raw_items = b.get('items') or b.get('tasks') or b.get('steps') or b.get('list') or b.get('todos')
            b['items'] = [t for t in (_sanitize_llm_text(s, 60) for s in _extract_string_list(raw_items)) if t]
        elif btype == 'decision_picker':
            raw_opts = b.get('options') or b.get('choices') or b.get('candidates')
            b['options'] = [t for t in (_sanitize_llm_text(s, 40) for s in _extract_string_list(raw_opts)) if t]
        elif btype == 'split_calc':
            b['total_krw'] = _coerce_int(b.get('total_krw', b.get('total', b.get('amount', 0))), 0)
            b['people'] = _coerce_int(b.get('people', b.get('default_people', b.get('headcount', 2))), 2)
            b['labels'] = [t for t in (_sanitize_llm_text(s, 24) for s in _extract_string_list(b.get('labels') or b.get('members') or [])) if t]
        elif btype == 'tracker_log':
            b['unit'] = _sanitize_llm_text(b.get('unit') or '회', 16, fallback='회')
            raw_tgt = b.get('target', b.get('daily_target', b.get('goal')))
            if raw_tgt is not None:
                tgt = _coerce_int(raw_tgt, 0)
                b['target'] = tgt if tgt >= 1 else None
        elif btype == 'comparison_table':
            b['columns'] = [t for t in (_sanitize_llm_text(s, 24) for s in _extract_string_list(b.get('columns') or b.get('headers') or b.get('cols') or [])) if t]
            rows_in = b.get('rows') or []
            norm_rows = []
            if isinstance(rows_in, list):
                for row in rows_in:
                    if isinstance(row, list):
                        norm_rows.append([_sanitize_llm_text(c, 40, fallback='') for c in row])
            b['rows'] = norm_rows
        elif btype == 'live_source_bind':
            b['source'] = _normalize_live_source(b.get('source'))

        try:
            valid_blocks.append(_validate_block(b, len(valid_blocks)))
        except LedgerError:
            continue

    if not valid_blocks:
        raise ValueError('no valid blocks produced')
    return validate_mini_app_spec({
        'title': title,
        'description': desc,
        'category': cat,
        'theme': theme,
        'icon_emoji': icon_emoji,
        'blocks': valid_blocks[:MAX_BLOCKS],
    })


def _validate_patch_shape(patch) -> dict:
    if not isinstance(patch, dict):
        raise LedgerError(400, '부분 수정(patch) 형식을 확인해 주세요.')
    op = patch.get('op')
    if op not in ALLOWED_PATCH_OPS:
        raise LedgerError(400, '지원하지 않는 부분 수정 작업이에요.')
    block_id = patch.get('block_id')
    if not isinstance(block_id, str) or not block_id.strip():
        raise LedgerError(400, '수정할 블록 ID를 확인해 주세요.')
    return patch


def _resolve_patch_index(patch: dict, block_id: str, total: int, err_msg: str) -> int:
    idx = None
    if 'index' in patch:
        if type(patch['index']) is not int:
            raise LedgerError(400, err_msg)
        idx = patch['index']
    elif 'item_index' in patch:
        if type(patch['item_index']) is not int:
            raise LedgerError(400, err_msg)
        idx = patch['item_index']
    elif isinstance(
        raw_key := (patch.get('key') if 'key' in patch else patch.get('item_key')),
        str,
    ) and raw_key.startswith(f'{block_id}:'):
        suffix = raw_key.removeprefix(f'{block_id}:')
        if suffix.isascii() and suffix.isdigit():
            idx = int(suffix)
    if idx is None or not (0 <= idx < total):
        raise LedgerError(400, err_msg)
    return idx


def _extract_patch_text(patch: dict, keys: tuple[str, ...]) -> tuple[bool, object]:
    for key in keys:
        if key in patch:
            return True, patch[key]
    return False, None


def _apply_patch(app: dict, patch: dict) -> tuple[list[dict], dict]:
    _validate_patch_shape(patch)
    op = patch['op']
    block_id = patch['block_id'].strip()
    blocks = deepcopy(app.get('blocks') or [])
    blk_idx = next((i for i, b in enumerate(blocks) if isinstance(b, dict) and b.get('id') == block_id), None)
    if blk_idx is None:
        raise LedgerError(404, '수정할 미니앱 블록을 찾지 못했어요.')
    blk = blocks[blk_idx]
    btype = blk.get('type')
    if btype == 'live_source_bind':
        raise LedgerError(400, '읽기 전용 실시간 연동 블록은 직접 수정할 수 없어요.')
    state = deepcopy(app.get('state') or {})
    if not isinstance(state, dict):
        state = {}

    if op == 'toggle_check':
        if btype != 'checklist':
            raise LedgerError(400, '체크 표시 전환은 체크리스트 블록에서만 사용할 수 있어요.')
        base_items = list(blk.get('items') or [])
        custom_map = dict(state.get('custom_items') or {}) if isinstance(state.get('custom_items'), dict) else {}
        custom_list = list(custom_map.get(block_id) or []) if isinstance(custom_map.get(block_id), list) else []
        idx = _resolve_patch_index(
            patch,
            block_id,
            len(base_items) + len(custom_list),
            '체크할 항목 위치를 확인해 주세요.',
        )
        checked = dict(state.get('checked') or {}) if isinstance(state.get('checked'), dict) else {}
        chk_key = f'{block_id}:{idx}'
        if 'checked' in patch and patch['checked'] is not None:
            if type(patch['checked']) is not bool:
                raise LedgerError(400, '체크 상태는 참/거짓이어야 해요.')
            checked[chk_key] = patch['checked']
        else:
            checked[chk_key] = not (checked.get(chk_key) is True)
        state['checked'] = checked
    elif op == 'append_item':
        if btype == 'checklist':
            found, raw_text = _extract_patch_text(patch, ('text', 'item', 'value'))
            if not found:
                raise LedgerError(400, '추가할 항목 내용을 입력해 주세요.')
            item_text = _clean_text(raw_text, max_len=60, field='체크리스트 항목')
            custom_map = dict(state.get('custom_items') or {}) if isinstance(state.get('custom_items'), dict) else {}
            custom_list = list(custom_map.get(block_id) or []) if isinstance(custom_map.get(block_id), list) else []
            custom_list.append(item_text)
            custom_map[block_id] = custom_list
            state['custom_items'] = custom_map
            if patch.get('checked') is True:
                checked = dict(state.get('checked') or {}) if isinstance(state.get('checked'), dict) else {}
                new_idx = len(blk.get('items') or []) + len(custom_list) - 1
                checked[f'{block_id}:{new_idx}'] = True
                state['checked'] = checked
        elif btype == 'tracker_log':
            found, raw_note = _extract_patch_text(patch, ('note', 'text', 'item', 'value'))
            if not found:
                raise LedgerError(400, '추가할 기록 내용을 입력해 주세요.')
            note_text = _clean_text(raw_note, max_len=60, field='기록 내용')
            by_id = dict(state.get('logs_by_id') or {}) if isinstance(state.get('logs_by_id'), dict) else {}
            logs = list(by_id.get(block_id) or []) if isinstance(by_id.get(block_id), list) else []
            logs.append({'note': note_text, 'unit': str(blk.get('unit') or '회')})
            by_id[block_id] = logs
            state['logs_by_id'] = by_id
        elif btype == 'comparison_table':
            cols = list(blk.get('columns') or [])
            rows = list(blk.get('rows') or [])
            raw_row = patch.get('row', patch.get('values', patch.get('item')))
            if not isinstance(raw_row, list) or not raw_row or not all(isinstance(c, str) for c in raw_row):
                raise LedgerError(400, '추가할 표 행은 문자열 목록이어야 해요.')
            if len(rows) >= 30:
                raise LedgerError(409, '비교표 행은 최대 30개까지 추가할 수 있어요.')
            rows.append([_clean_text(cell, max_len=40, field='표 셀', allow_empty=True) for cell in raw_row[: len(cols)]])
            blk['rows'] = rows
        else:
            raise LedgerError(400, '이 블록에는 항목을 추가할 수 없어요.')
    elif op == 'update_item':
        if btype == 'checklist':
            base_items = list(blk.get('items') or [])
            custom_map = dict(state.get('custom_items') or {}) if isinstance(state.get('custom_items'), dict) else {}
            custom_list = list(custom_map.get(block_id) or []) if isinstance(custom_map.get(block_id), list) else []
            idx = _resolve_patch_index(
                patch,
                block_id,
                len(base_items) + len(custom_list),
                '수정할 항목 위치를 확인해 주세요.',
            )
            found_txt, raw_text = _extract_patch_text(patch, ('text', 'item', 'value'))
            has_checked = 'checked' in patch and patch['checked'] is not None
            if not found_txt and not has_checked:
                raise LedgerError(400, '수정할 내용이나 체크 상태를 입력해 주세요.')
            if found_txt:
                clean_txt = _clean_text(raw_text, max_len=60, field='체크리스트 항목')
                if idx < len(base_items):
                    base_items[idx] = clean_txt
                    blk['items'] = base_items
                else:
                    custom_list[idx - len(base_items)] = clean_txt
                    custom_map[block_id] = custom_list
                    state['custom_items'] = custom_map
            if has_checked:
                if type(patch['checked']) is not bool:
                    raise LedgerError(400, '체크 상태는 참/거짓이어야 해요.')
                checked = dict(state.get('checked') or {}) if isinstance(state.get('checked'), dict) else {}
                checked[f'{block_id}:{idx}'] = patch['checked']
                state['checked'] = checked
        elif btype == 'split_calc':
            split_by_id = dict(state.get('split_by_id') or {}) if isinstance(state.get('split_by_id'), dict) else {}
            cur_split = dict(split_by_id.get(block_id) or {}) if isinstance(split_by_id.get(block_id), dict) else {}
            if 'total_krw' not in patch and 'people' not in patch:
                raise LedgerError(400, '수정할 금액이나 인원수를 입력해 주세요.')
            total = cur_split.get('total_krw', blk.get('total_krw', 0))
            people = cur_split.get('people', blk.get('people', 2))
            if 'total_krw' in patch:
                if type(patch['total_krw']) is not int or not (0 <= patch['total_krw'] <= 100_000_000):
                    raise LedgerError(400, '정산 금액은 0원~1억원 사이 정수여야 해요.')
                total = patch['total_krw']
            if 'people' in patch:
                if type(patch['people']) is not int or not (1 <= patch['people'] <= 50):
                    raise LedgerError(400, '정산 인원은 1~50명 사이 정수여야 해요.')
                people = patch['people']
            split_by_id[block_id] = {'total_krw': total, 'people': people}
            state['split_by_id'] = split_by_id
        elif btype == 'decision_picker':
            options = list(blk.get('options') or [])
            picked_map = dict(state.get('picked') or {}) if isinstance(state.get('picked'), dict) else {}
            if 'index' in patch:
                if type(patch['index']) is not int or not (0 <= patch['index'] < len(options)):
                    raise LedgerError(400, '선택지 번호를 확인해 주세요.')
                picked_map[block_id] = patch['index']
            else:
                found_opt, raw_opt = _extract_patch_text(patch, ('option', 'value', 'text'))
                if not found_opt or not isinstance(raw_opt, str) or raw_opt.strip() not in options:
                    raise LedgerError(400, '허용된 선택지 중에서 골라 주세요.')
                picked_map[block_id] = options.index(raw_opt.strip())
            state['picked'] = picked_map
        elif btype == 'tracker_log':
            by_id = dict(state.get('logs_by_id') or {}) if isinstance(state.get('logs_by_id'), dict) else {}
            logs = list(by_id.get(block_id) or []) if isinstance(by_id.get(block_id), list) else []
            idx = _resolve_patch_index(patch, block_id, len(logs), '수정할 기록 위치를 확인해 주세요.')
            found_note, raw_note = _extract_patch_text(patch, ('note', 'text', 'item', 'value'))
            if not found_note:
                raise LedgerError(400, '수정할 기록 내용을 입력해 주세요.')
            note_text = _clean_text(raw_note, max_len=60, field='기록 내용')
            entry = dict(logs[idx]) if isinstance(logs[idx], dict) else {}
            entry['note'] = note_text
            entry.setdefault('unit', str(blk.get('unit') or '회'))
            logs[idx] = entry
            by_id[block_id] = logs
            state['logs_by_id'] = by_id
        else:
            raise LedgerError(400, '이 블록은 부분 수정을 지원하지 않아요.')

    return blocks, _sanitize_state(state)


class MiniAppManager:
    """Thread-safe 0600 Vault for declarative Mini-Apps (max 32) and home-screen pins.

    Subclasses may add more scopes through the small ``_*_other_scope`` hooks.
    """

    allowed_scopes = ALLOWED_SCOPES

    def __init__(
        self,
        root: Path,
        *,
        chat=None,
        gemini=None,
        openclaw=None,
        model_hub=None,
        memory: AgentMemory | None = None,
        watches=None,
        briefings=None,
        ledger: ReservationLedger | None = None,
    ):
        self.root = Path(root)
        self.path = self.root / 'mini_apps.json'
        self.pinned_path = self.root / 'pinned_apps.json'
        self.chat = chat
        self.gemini = gemini
        self.openclaw = openclaw
        self.model_hub = model_hub
        self.memory = memory or AgentMemory(self.root)
        self.watches = watches
        self.briefings = briefings
        self.ledger = ledger if ledger is not None else ReservationLedger(self.root)
        self._lock = threading.Lock()

    def _normalize_personal_entry(self, entry: dict) -> dict:
        norm = deepcopy(entry)
        norm['scope'] = 'personal'
        rev = norm.get('revision')
        norm['revision'] = rev if type(rev) is int and rev >= 1 else 1
        return norm

    def _load_locked(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            text = self.path.read_text(encoding='utf-8')
        except OSError as exc:
            logging.warning('Mini-app store read failed (%s)', type(exc).__name__)
            raise LedgerError(503, '미니앱 보관함을 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.')
        try:
            raw = json.loads(text)
        except ValueError as exc:
            logging.warning('Mini-app store JSON corrupt; backing up (%s)', type(exc).__name__)
            try:
                self.path.replace(self.path.with_suffix('.json.corrupt'))
            except OSError:
                pass
            return []
        if not isinstance(raw, list):
            return []
        return [
            self._normalize_personal_entry(r)
            for r in raw
            if isinstance(r, dict) and r.get('id') and self._owns_row(r)
        ]

    def _owns_row(self, row: dict) -> bool:
        return True

    def _save_locked(self, apps: list[dict]) -> None:
        _atomic_write_json_0600(self.path, apps[:MAX_MINI_APPS])

    def _other_scope_ids(self) -> set[str]:
        """App ids kept outside the personal vault (none here)."""
        return set()

    def _load_pins_locked(self, *, personal_rows: list[dict], other_ids: set[str] | None = None) -> list[str]:
        if self.pinned_path.is_symlink():
            raise LedgerError(500, '고정 앱 설정 경로가 심볼릭 링크일 수 없습니다.')
        raw_pins: list[str] = []
        if self.pinned_path.is_file():
            try:
                parsed = json.loads(self.pinned_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                try:
                    self.pinned_path.replace(self.pinned_path.with_suffix('.json.corrupt'))
                except OSError:
                    pass
                parsed = []
            items = parsed.get('pinned_ids') if isinstance(parsed, dict) else parsed
            if isinstance(items, list):
                raw_pins = [x for x in items if isinstance(x, str) and x.strip()]
        else:
            raw_pins = [r['id'] for r in personal_rows if r.get('pinned') and isinstance(r.get('id'), str)]

        known_ids = {r['id'] for r in personal_rows}
        known_ids |= other_ids if other_ids is not None else self._other_scope_ids()

        deduped: list[str] = []
        for aid in raw_pins:
            if aid in known_ids and aid not in deduped:
                deduped.append(aid)
            if len(deduped) >= MAX_PINNED:
                break
        return deduped

    def _save_pins_locked(self, pinned_ids: list[str]) -> list[str]:
        deduped: list[str] = []
        for aid in pinned_ids:
            if isinstance(aid, str) and aid and aid not in deduped:
                deduped.append(aid)
            if len(deduped) >= MAX_PINNED:
                break
        _atomic_write_json_0600(self.pinned_path, {'pinned_ids': deduped})
        return deduped

    def _read_live_source(self, source: str) -> dict:
        if source == 'favorite_bus':
            try:
                bus = self.memory.next_favorite_bus()
                return {
                    'summary': f"{bus.get('date', '')}({bus.get('weekday', '')}) {bus.get('time', '')} {bus.get('origin', '')}→{bus.get('destination', '')}".strip(),
                    'items': [bus],
                }
            except Exception:
                return {'summary': '단골 버스 정보 없음', 'items': []}
        if source == 'watches':
            if self.watches is None:
                return {'summary': '감시 0건', 'items': []}
            try:
                rows = list(self.watches.list_watches())
                summary = f'총 {len(rows)}건 · 승인 대기 {sum(1 for r in rows if r.get("state") == "ready_for_approval")}건'
                return {
                    'summary': summary,
                    'items': [
                        {'title': str(r.get('title') or r.get('label') or r.get('goal') or r.get('site') or '감시')[:48], 'state': str(r.get('state') or '')}
                        for r in rows[:5]
                    ],
                }
            except Exception:
                return {'summary': '감시 조회 불가', 'items': []}
        if source == 'reservation_ledger':
            try:
                slots = self.ledger.upcoming_slots()
                return {
                    'summary': f'다가오는 일정 {len(slots)}건' if slots else '등록된 일정 없음',
                    'items': [
                        {'title': str(s.get('title') or ''), 'start_at': str(s.get('start_at') or ''), 'kind': str(s.get('kind') or '')}
                        for s in slots[:5]
                    ],
                }
            except Exception:
                return {'summary': '일정 원장 없음', 'items': []}
        # briefing
        if self.briefings is not None:
            try:
                digest = self.briefings.build_today()
                return {'summary': ' / '.join(digest.get('lines') or [])[:140], 'items': digest.get('conflicts') or []}
            except Exception:
                pass
        return {'summary': '오늘 브리핑 준비 중', 'items': []}

    def _hydrate_app(self, app: dict, *, pinned: bool | None = None) -> dict:
        copy_app = deepcopy(app)
        copy_app.pop('_mutation_ids', None)
        copy_app['scope'] = copy_app.get('scope') if copy_app.get('scope') in self.allowed_scopes else 'personal'
        rev = copy_app.get('revision')
        copy_app['revision'] = rev if type(rev) is int and rev >= 1 else 1
        if pinned is not None:
            copy_app['pinned'] = bool(pinned)
        else:
            copy_app['pinned'] = bool(copy_app.get('pinned'))
        for blk in copy_app.get('blocks') or []:
            if isinstance(blk, dict) and blk.get('type') == 'live_source_bind':
                blk['live_data'] = self._read_live_source(str(blk.get('source') or ''))
        return copy_app

    def list_apps(self) -> dict:
        with self._lock:
            personal_rows = self._load_locked()
            pins = set(self._load_pins_locked(personal_rows=personal_rows))
        hydrated = [self._hydrate_app(row, pinned=(row['id'] in pins)) for row in personal_rows]
        return self._list_payload(hydrated)

    @staticmethod
    def _list_payload(hydrated: list[dict]) -> dict:
        return {
            'apps': hydrated,
            'templates': starter_templates(),
            'count': len(hydrated),
            'max_apps': MAX_MINI_APPS,
            'max_pinned': MAX_PINNED,
        }

    def _pick_chat_providers(self, preferred: str | None) -> list[tuple[str, object]]:
        if self.model_hub is not None and (preferred == 'hub' or self.model_hub.is_zero_cost_locked()):
            if not self.model_hub.has_usable_model():
                if self.model_hub.is_zero_cost_locked():
                    raise LedgerError(403, '무과금 보호 잠금이 켜져 있어 무료 또는 로컬 AI 모델을 먼저 연결해 주세요.')
                return []
            return [('hub', self.model_hub)]
        if preferred == 'openclaw':
            order = ('openclaw', 'gemini', 'chatgpt')
        elif preferred == 'chatgpt':
            order = ('chatgpt', 'gemini', 'openclaw')
        else:
            order = ('gemini', 'chatgpt', 'openclaw')
        out = []
        for name in order:
            sub = {'gemini': self.gemini, 'chatgpt': self.chat, 'openclaw': self.openclaw}.get(name)
            if sub is not None:
                out.append((name, sub))
        if self.model_hub is not None and self.model_hub.has_usable_model():
            out.append(('hub', self.model_hub))
        return out

    def _synthesize_spec(
        self,
        prompt: str,
        preferred: str | None,
        *,
        allow_live_bind: bool = True,
    ) -> tuple[dict, str]:
        instructions = _build_mini_app_llm_instructions(allow_live_bind=allow_live_bind)
        reply_schema = build_mini_app_reply_schema(allow_live_bind=allow_live_bind)
        for name, sub in self._pick_chat_providers(preferred):
            try:
                if sub is self.model_hub:
                    sig = inspect.signature(sub.generate_structured)
                    if 'reply_schema' in sig.parameters:
                        raw_text = sub.generate_structured(
                            instructions,
                            prompt,
                            reply_schema=reply_schema,
                        )
                    else:
                        raw_text = sub.generate_structured(instructions, prompt)
                elif isinstance(sub, SubscriptionChat):
                    raw_text = sub.generate_structured(instructions, prompt)
                else:
                    client = sub._client()
                    if not client.status().get('connected'):
                        continue
                    raw_text = client.answer_with_instructions(instructions, prompt)
                stripped = str(raw_text or '').strip()
                if stripped.startswith('```'):
                    lines = stripped.splitlines()
                    if lines and lines[0].startswith('```'):
                        lines = lines[1:]
                    if lines and lines[-1].strip() == '```':
                        lines = lines[:-1]
                    stripped = '\n'.join(lines).strip()
                start, end = stripped.find('{'), stripped.rfind('}')
                if 0 <= start < end:
                    candidate = json.loads(stripped[start : end + 1])
                    return _coerce_llm_candidate(candidate, prompt), name
            except Exception as exc:
                logging.warning('Mini-app synthesis skipped (%s: %s: %s)', name, type(exc).__name__, str(exc)[:80])
                continue
        return validate_mini_app_spec(_compose_offline_from_prompt(prompt, allow_live_bind=allow_live_bind)), 'offline'

    def _validate_scope(self, raw_scope) -> str:
        if raw_scope is None:
            return 'personal'
        if not isinstance(raw_scope, str) or raw_scope not in self.allowed_scopes:
            raise LedgerError(400, '미니앱 공개 범위를 확인해 주세요.')
        return raw_scope

    def _check_scope_allowed(self, scope: str) -> None:
        """Refuse a scope this caller may not create in, before any model call."""
        return None

    @staticmethod
    def _sanitize_shareable_blocks(blocks: list[dict]) -> list[dict]:
        clean_blocks = []
        for blk in blocks:
            clean_b = deepcopy(blk)
            clean_b.pop('live_data', None)
            if clean_b.get('type') == 'split_calc':
                clean_b['total_krw'] = 0
                clean_b['labels'] = []
            clean_blocks.append(clean_b)
        return clean_blocks

    @staticmethod
    def _toggle_pin_list(pins: list[str], app_id: str, new_pin: bool) -> list[str]:
        currently_pinned = app_id in pins
        if new_pin and not currently_pinned:
            if len(pins) >= MAX_PINNED:
                raise LedgerError(409, f'홈 화면에는 최대 {MAX_PINNED}개까지만 고정할 수 있어요.')
            return [*pins, app_id]
        if not new_pin and currently_pinned:
            return [p for p in pins if p != app_id]
        return list(pins)

    @staticmethod
    def _assert_no_live_bind(blocks: list[dict], *, message: str) -> None:
        if any(isinstance(b, dict) and b.get('type') == 'live_source_bind' for b in blocks):
            raise LedgerError(400, message)

    def _create_entry(
        self,
        *,
        spec: dict,
        generated_by: str,
        scope: str,
        want_pinned: bool,
    ) -> dict:
        if scope != 'personal':
            return self._create_in_other_scope(spec=spec, generated_by=generated_by, scope=scope, want_pinned=want_pinned)
        now_iso = datetime.now(KST).isoformat()
        new_id = f'app_{uuid.uuid4().hex[:12]}'

        with self._lock:
            rows = self._load_locked()
            if len(rows) >= MAX_MINI_APPS:
                raise LedgerError(409, f'미니앱 보관함이 가득 찼어요(최대 {MAX_MINI_APPS}개). 사용하지 않는 미니앱을 삭제해 주세요.')
            pins = self._load_pins_locked(personal_rows=rows)
            if want_pinned and len(pins) >= MAX_PINNED:
                raise LedgerError(409, f'홈 화면에는 최대 {MAX_PINNED}개까지만 고정할 수 있어요.')
            entry = self._normalize_personal_entry({
                'id': new_id,
                'scope': 'personal',
                'revision': 1,
                'title': spec['title'],
                'description': spec['description'],
                'category': spec['category'],
                'theme': spec['theme'],
                'icon_emoji': spec['icon_emoji'],
                'generated_by': generated_by,
                'pinned': want_pinned,
                'blocks': spec['blocks'],
                'state': {},
                'created_at': now_iso,
                'updated_at': now_iso,
            })
            rows.insert(0, entry)
            self._save_locked(rows)
            if want_pinned:
                pins.append(new_id)
                self._save_pins_locked(pins)
        return self._hydrate_app(entry, pinned=want_pinned)

    def _create_in_other_scope(self, *, spec: dict, generated_by: str, scope: str, want_pinned: bool) -> dict:
        raise LedgerError(400, '미니앱 공개 범위를 확인해 주세요.')

    def generate(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict):
            raise LedgerError(400, '미니앱 생성 요청 형식을 확인해 주세요.')
        allowed = {'prompt', 'template_id', 'provider', 'pinned', 'strict_ai', 'scope'}
        if set(body) - allowed:
            raise LedgerError(400, '미니앱 생성 항목을 확인해 주세요.')
        scope = self._validate_scope(body.get('scope'))
        self._check_scope_allowed(scope)

        tpl_id = body.get('template_id')
        if tpl_id is not None:
            match = next((t for t in _STARTER_TEMPLATES if t['template_id'] == tpl_id), None)
            if match is None:
                raise LedgerError(404, '기본 미니앱 템플릿을 찾을 수 없어요.')
            spec = validate_mini_app_spec(match)
            generated_by = 'template'
        else:
            prompt = _clean_text(body.get('prompt'), max_len=200, field='미니앱 요청')
            spec, generated_by = self._synthesize_spec(
                prompt,
                body.get('provider') if isinstance(body.get('provider'), str) else None,
                allow_live_bind=(scope == 'personal'),
            )
            if body.get('strict_ai') is True and generated_by == 'offline':
                raise LedgerError(502, 'AI 맞춤 미니앱 설계에 실패했어요. 잠시 후 다시 시도해 주세요.')

        return self._create_entry(
            spec=spec,
            generated_by=generated_by,
            scope=scope,
            want_pinned=(body.get('pinned') is True),
        )

    def update_state(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict) or 'id' not in body:
            raise LedgerError(400, '미니앱 ID와 상태 값을 확인해 주세요.')
        allowed = {'id', 'state', 'pinned', 'expected_revision', 'mutation_id', 'patch'}
        if set(body) - allowed:
            raise LedgerError(400, '허용된 상태 변경 항목만 보낼 수 있어요.')
        app_id = str(body.get('id') or '').strip()
        if not app_id:
            raise LedgerError(400, '미니앱 ID를 확인해 주세요.')
        if 'state' in body and 'patch' in body and body['patch'] is not None:
            raise LedgerError(400, '상태 전체 저장과 부분 수정(patch)은 함께 보낼 수 없어요.')

        expected_revision = body.get('expected_revision')
        if 'expected_revision' in body and expected_revision is not None:
            if type(expected_revision) is not int or expected_revision < 1:
                raise LedgerError(400, '버전(expected_revision)은 1 이상의 정수여야 해요.')

        mutation_id = body.get('mutation_id')
        if 'mutation_id' in body and mutation_id is not None:
            if not isinstance(mutation_id, str) or not _MUTATION_ID_RE.fullmatch(mutation_id.strip()):
                raise LedgerError(400, '변경 식별자(mutation_id) 형식을 확인해 주세요.')
            mutation_id = mutation_id.strip()

        patch = body.get('patch')
        if 'patch' in body and patch is not None:
            _validate_patch_shape(patch)

        has_state = 'state' in body
        has_patch = patch is not None
        has_pinned = 'pinned' in body
        now_iso = datetime.now(KST).isoformat()

        with self._lock:
            rows = self._load_locked()
            idx = next((i for i, r in enumerate(rows) if r.get('id') == app_id), None)
            if idx is not None and self._moved_out_of_vault(app_id):
                rows = [r for r in rows if r.get('id') != app_id]
                self._save_locked(rows)
                idx = None
            if idx is not None:
                target = deepcopy(rows[idx])
                pins = self._load_pins_locked(personal_rows=rows)
                is_pinned = app_id in pins

                if mutation_id is not None:
                    for j, other in enumerate(rows):
                        if j != idx and mutation_id in (other.get('_mutation_ids') or ()):
                            raise LedgerError(409, '이미 사용된 변경 식별자예요.')
                    if mutation_id in (target.get('_mutation_ids') or ()):
                        return self._hydrate_app(target, pinned=is_pinned)

                if expected_revision is not None and target['revision'] != expected_revision:
                    msg = '다른 기기에서 먼저 바뀌었어요. 최신 내용을 확인해 주세요.'
                    raise LedgerError(
                        409,
                        msg,
                        payload={
                            'error': msg,
                            'code': 'revision_conflict',
                            'latest': self._hydrate_app(target, pinned=is_pinned),
                        },
                    )

                if has_pinned:
                    new_pin = body.get('pinned') is True
                    pins = self._toggle_pin_list(pins, app_id, new_pin)
                    is_pinned = new_pin
                    target['pinned'] = new_pin

                if has_patch:
                    next_blocks, next_state = _apply_patch(target, patch)
                    target['blocks'] = next_blocks
                    target['state'] = next_state
                    target['revision'] += 1
                elif has_state:
                    target['state'] = _sanitize_state(body['state'])
                    target['revision'] += 1

                if mutation_id is not None and (has_patch or has_state):
                    muts = list(target.get('_mutation_ids') or [])
                    muts.append(mutation_id)
                    target['_mutation_ids'] = muts[-MAX_PERSONAL_MUTATION_HISTORY:]

                target['updated_at'] = now_iso
                rows[idx] = target
                self._save_locked(rows)
                if has_pinned:
                    self._save_pins_locked(pins)
                return self._hydrate_app(target, pinned=is_pinned)

            return self._update_other_scope(
                app_id=app_id,
                rows=rows,
                body=body,
                patch=patch,
                has_state=has_state,
                has_patch=has_patch,
                has_pinned=has_pinned,
                expected_revision=expected_revision,
                mutation_id=mutation_id,
                now_iso=now_iso,
            )

    def _moved_out_of_vault(self, app_id: str) -> bool:
        """True when a personal row now lives in another scope and should be dropped."""
        return False

    def _update_other_scope(self, *, app_id: str, rows: list[dict], **_kw) -> dict:
        """Called with the vault lock held when ``app_id`` is not in the personal vault."""
        raise LedgerError(404, '해당 미니앱을 찾을 수 없어요.')

    def delete(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict) or set(body) != {'id'}:
            raise LedgerError(400, '삭제할 미니앱 ID를 확인해 주세요.')
        app_id = str(body.get('id') or '').strip()
        with self._lock:
            rows = self._load_locked()
            filtered = [r for r in rows if r.get('id') != app_id]
            if len(filtered) < len(rows):
                self._save_locked(filtered)
                if self.pinned_path.is_file() or any(r.get('pinned') for r in filtered):
                    pins = self._load_pins_locked(personal_rows=filtered)
                    self._save_pins_locked([p for p in pins if p != app_id])
                return {'deleted': True, 'id': app_id, 'count': len(filtered) + self._other_scope_count()}

            if self._delete_other_scope(app_id):
                if self.pinned_path.is_file():
                    pins = self._load_pins_locked(personal_rows=rows)
                    self._save_pins_locked([p for p in pins if p != app_id])
                return {'deleted': True, 'id': app_id, 'count': len(rows) + self._other_scope_count()}

        raise LedgerError(404, '해당 미니앱을 찾을 수 없어요.')

    def _other_scope_count(self) -> int:
        return 0

    def _delete_other_scope(self, app_id: str) -> bool:
        return False

    def _find_other_scope_app(self, app_id: str) -> dict | None:
        return None

    def export_template(self, body: dict, device: str = 'owner') -> dict:
        """Export a privacy-zero shareable template, stripping all personal state, logs, id, and live_data."""
        if not isinstance(body, dict) or set(body) != {'id'}:
            raise LedgerError(400, '내보낼 미니앱 ID를 확인해 주세요.')
        app_id = str(body.get('id') or '').strip()
        with self._lock:
            rows = self._load_locked()
            target = next((r for r in rows if r.get('id') == app_id), None)
        if target is None:
            target = self._find_other_scope_app(app_id)
        if target is None:
            raise LedgerError(404, '해당 미니앱을 찾을 수 없어요.')
        spec = validate_mini_app_spec({
            'title': target.get('title'),
            'description': target.get('description'),
            'category': target.get('category'),
            'theme': target.get('theme'),
            'icon_emoji': target.get('icon_emoji'),
            'blocks': target.get('blocks'),
        })
        # Explicitly sanitize split_calc numbers back to starter defaults if customized? Keep declarative structure without personal logs/state/ids.
        clean_blocks = self._sanitize_shareable_blocks(spec['blocks'])
        template = {
            'format': MINIAPP_FORMAT,
            'title': spec['title'],
            'description': spec['description'],
            'category': spec['category'],
            'theme': spec['theme'],
            'icon_emoji': spec['icon_emoji'],
            'blocks': clean_blocks,
        }
        if contains_miniapp_sensitive_text(json.dumps(template, ensure_ascii=False)):
            raise LedgerError(400, '민감 정보가 포함되어 내보낼 수 없어요.')
        return {'format': MINIAPP_FORMAT, 'template': template}

    def import_template(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict) or 'template' not in body or set(body) - {'template', 'pinned', 'scope'}:
            raise LedgerError(400, '가져올 미니앱 템플릿 형식을 확인해 주세요.')
        scope = self._validate_scope(body.get('scope'))
        self._check_scope_allowed(scope)
        tpl = body.get('template')
        if not isinstance(tpl, dict) or tpl.get('format') not in _ACCEPTED_FORMATS:
            raise LedgerError(400, '지원하는 .pobiapp 템플릿 형식이 아니에요.')
        spec = validate_mini_app_spec(tpl)
        return self._create_entry(
            spec=spec,
            generated_by='import',
            scope=scope,
            want_pinned=(body.get('pinned') is True),
        )

    def run(self, operation: str, body: dict, device: str = 'owner') -> dict:
        if operation == 'list':
            return self.list_apps()
        if operation == 'generate':
            return self.generate(body, device)
        if operation == 'state':
            return self.update_state(body, device)
        if operation == 'delete':
            return self.delete(body, device)
        if operation == 'export-template':
            return self.export_template(body, device)
        if operation == 'import-template':
            return self.import_template(body, device)
        return self._run_extra(operation, body, device)

    def _run_extra(self, operation: str, body: dict, device: str) -> dict:
        raise LedgerError(404, '미니앱 요청을 찾을 수 없어요.')
