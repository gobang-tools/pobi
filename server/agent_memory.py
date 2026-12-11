"""Hermes-style dual memory (USER_PREFS + selective site playbooks) and sanitized session memory flush."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import threading

from free_chat import contains_sensitive_text
from harness_constitution import ALLOWED_WORK_STYLES
from ledger import LedgerError

KST = timezone(timedelta(hours=9))
MAX_SESSION_FACTS = 24
RECENCY_DAYS = 30

WEEKDAYS = {
    '월요일': 0, '월': 0,
    '화요일': 1, '화': 1,
    '수요일': 2, '수': 2,
    '목요일': 3, '목': 3,
    '금요일': 4, '금': 4,
    '토요일': 5, '토': 5,
    '일요일': 6, '일': 6,
}

DEFAULT_FAVORITE_BUS = {
    'origin': '강릉',
    'destination': '서울',
    'weekday': '금요일',
    'time': '18:00',
    'party': 1,
    'site': 'kobus',
}

DEFAULT_PREFS = {
    'favorite_bus': dict(DEFAULT_FAVORITE_BUS),
    'dining_party': 2,
    'preferred_areas': ['서울', '합정'],
    'rail_origin': '서울',
    'assistant_tone': 'polite',
    'assistant_name': '포비',
    'work_style': 'ceo_delegate',
    'session_ttl_days': 14,
    'briefing_enabled': True,
    'briefing_hour_kst': 8,
    'preferred_pay': 'naver_pay',
    'notify_channel': 'kakao',
}

_COMMERCE_PRESERVE_HINT = (
    '원래 장바구니에 있던 기존 품목은 절대 삭제하거나 수량을 바꾸지 말고, '
    '조건·예산에 맞는 후보만 담아 “결제하기” 버튼 앞에서 멈추세요.'
)

SITE_PLAYBOOKS = {
    'kobus': (
        '[고속버스 예매(KOBUS) DOM 탐색 요령] '
        '출발지(예: 강릉) → 도착지(예: 서울경부) → 가는날 선택 → 조회하기 → '
        '18:00 전후 배차 행 선택 후 좌석 선택까지 진행하고, 최종 결제·예매 확정 버튼 앞에서 멈추세요.'
    ),
    'tmoney_bus': (
        '[시외버스 티머니 DOM 탐색 요령] '
        '출발 터미널/도착 터미널, 날짜, 시각(18:00)을 순서대로 고른 뒤 배차 조회 결과에서 '
        '좌석 선택 직전까지만 진행하고 결제·확정 앞에서는 사용자 승인을 요청하세요.'
    ),
    'catchtable': (
        '[캐치테이블 탐색 요령] '
        '매장 검색 후 날짜·인원·시간 슬롯을 고르고, 예약금 결제/본인인증/예약 확정 버튼 앞에서 멈춰 승인을 받으세요.'
    ),
    'naver_booking': (
        '[네이버 예약·플레이스 탐색 요령] '
        '매장(식당·미용실·병원·네일·숙소) 선택 후 예약 탭에서 날짜·시간·시술/옵션·인원 선택까지만 진행하고, '
        '최종 예약 확정하기 또는 네이버페이 결제 버튼 앞에서 반드시 멈춰 승인을 받으세요.'
    ),
    'kakao_booking': (
        '[카카오 예약하기 탐색 요령] '
        '매장·일정·인원/옵션을 고른 뒤 카카오 로그인, 카카오페이 결제, 최종 예약 확정 버튼 앞에서 반드시 멈추세요.'
    ),
    'naver_shopping': (
        '[네이버 쇼핑 가격비교 탐색 요령] '
        '광고/파워링크 배지가 붙은 상품은 건너뛰고(사용자 명시 요청 시 제외), 상품명·가격·배송비 합산 최저가와 네이버페이 적립을 비교하세요. '
        '연결된 몰(스마트스토어·쿠팡·11번가·G마켓)로 이동하면 기존 장바구니 품목은 유지하고 조건에 맞는 상품만 담아 결제하기 앞에서 멈추세요.'
    ),
    'naver_search': (
        '[네이버 통합검색 탐색 요령] '
        '파워링크·스폰서·광고 영역은 제외하고 지식iN·블로그·카페·플레이스 정보 카드의 날짜와 핵심 내용을 요약해 주세요.'
    ),
    '11st': f'[11번가 쇼핑 탐색 요령] {_COMMERCE_PRESERVE_HINT}',
    'gmarket': f'[G마켓 쇼핑 탐색 요령] {_COMMERCE_PRESERVE_HINT}',
    'korail': (
        '[코레일 웹 탐색 요령] '
        '출발역·도착역·일시·인원을 입력해 열차 목록을 조회하세요. '
        '1) 소요시간과 경유지(구포정차·수원정차 등 3시간대 우회편)를 확인해 2시간대 고속선 열차를 우선 추천하세요. '
        '2) 전 구간 좌석(일반실 운임 표시·매진임박, 입석 0분)을 최우선으로 확보하고, 전 구간 좌석이 매진이어서 입석+좌석을 비교할 때는 '
        '실제 입석 구간(분)이 가장 짧고 착석 구간(분)이 가장 긴 열차 1건만 결제대기로 남기며 비교용 임시 예약은 즉시 예약취소하세요(조회 중 전 구간 좌석 취소표가 열리면 즉시 전환). '
        '3) 이미 결제·발권된 승차권 확인(/ticket/myticket/list) 화면의 티켓이나 반환/환불 버튼은 절대 건드리지 마세요. '
        '4) 예약승차권(결제대기) 확보 후 좌석·입석 구간과 결제기한을 안내하고, 결제하기·결제/발권 직전에서 반드시 멈춰 코레일톡 또는 맥 Chrome 직접 결제로 인계하세요.'
    ),
    'srt': (
        '[SRT 웹 탐색 요령] '
        '출발역·도착역·날짜·시각·인원을 입력해 잔여석과 소요시간을 조회하세요. '
        '요청 열차가 매진이면 일반실·특실·예약대기 상태와 소요시간이 짧은 다음 가능 열차를 안내하고, '
        '발권된 승차권 반환/환불은 절대 누르지 말며 결제·확정 직전(결제기한 안내 포함)에서 반드시 멈추세요.'
    ),
    'yeyak_seoul': (
        '[서울시 공공예약 탐색 요령] '
        '검색 결과에서 접수 중인 항목을 열어 일정 선택까지 확인하고 로그인/신청 제출 버튼 앞에서는 멈추세요.'
    ),
    'tabling': (
        '[테이블링 탐색 요령] '
        '매장 조회 후 대기 가능 여부를 확인하고, 원격 줄서기/예약 확정 버튼 앞에서 멈춰 승인을 받으세요.'
    ),
    'cgv': (
        '[CGV 예매 탐색 요령] '
        '극장·영화·상영 시간표와 잔여 좌석 현황까지만 확인하고 좌석 확정·결제 단계에서는 멈추세요.'
    ),
    'yes24_ticket': (
        '[YES24 티켓 탐색 요령] '
        '공연·회차·잔여석 확인까지만 진행하고 대기열/CAPTCHA/결제·예매 확정 앞에서는 즉시 멈추세요.'
    ),
    'interpark_ticket': (
        '[인터파크 티켓 탐색 요령] '
        '공연 일정과 잔여 좌석 확인까지만 진행하고 본인인증/CAPTCHA/결제 버튼 앞에서는 즉시 멈추세요.'
    ),
    'gov24': (
        '[정부24 탐색 요령] '
        '필요한 민원 안내와 준비 서류·신청 페이지 확인까지만 진행하고, 간편인증·공동인증서·CAPTCHA 앞에서는 즉시 멈추세요.'
    ),
    'coupang': f'[쿠팡 쇼핑 탐색 요령] {_COMMERCE_PRESERVE_HINT}',
    'kurly': f'[컬리 쇼핑 탐색 요령] {_COMMERCE_PRESERVE_HINT}',
    'daisomall': f'[다이소몰 쇼핑 탐색 요령] {_COMMERCE_PRESERVE_HINT}',
    'oliveyoung': f'[올리브영 쇼핑 탐색 요령] {_COMMERCE_PRESERVE_HINT}',
    'musinsa': f'[무신사 쇼핑 탐색 요령] {_COMMERCE_PRESERVE_HINT}',
    'ohouse': f'[오늘의집 쇼핑 탐색 요령] {_COMMERCE_PRESERVE_HINT}',
}

_TIME_RE = re.compile(r'^(?:[01]\d|2[0-3]):[0-5]\d$')
_ALLOWED_BUS_SITES = frozenset({'kobus', 'tmoney_bus'})
_ALLOWED_TONES = frozenset({'polite', 'friendly'})
_ALLOWED_TTL_DAYS = frozenset({7, 14, 30})
_ALLOWED_PAY_METHODS = frozenset({'naver_pay', 'kakao_pay', 'toss_pay', 'card_direct'})
_ALLOWED_NOTIFY_CHANNELS = frozenset({'kakao', 'local', 'discord'})


def get_site_playbook(site_id: str | None) -> str:
    """Return concise selective DOM navigation hints only for the active site."""
    if not isinstance(site_id, str):
        return ''
    cleaned = site_id.strip()
    if cleaned.startswith('custom_'):
        return f'[사용자 추가 사이트 탐색 요령] {_COMMERCE_PRESERVE_HINT}'
    try:
        from site_recipes import format_recipe_playbook_hint
        recipe_hint = format_recipe_playbook_hint(cleaned)
    except Exception:
        recipe_hint = ''
    base_hint = SITE_PLAYBOOKS.get(cleaned, '')
    if recipe_hint and base_hint:
        return f'{recipe_hint} {base_hint}'
    return recipe_hint or base_hint


def compute_next_weekday_date(weekday_label: str = '금요일', target_time: str = '18:00', *, now: datetime | None = None) -> str:
    """Return YYYY-MM-DD in KST for the upcoming occurrence of weekday_label at target_time."""
    ref = now.astimezone(KST) if now is not None else datetime.now(KST)
    target_wd = WEEKDAYS.get((weekday_label or '금요일').strip(), 4)
    days_ahead = (target_wd - ref.weekday()) % 7

    hh, mm = 18, 0
    if isinstance(target_time, str) and _TIME_RE.match(target_time.strip()):
        hh, mm = (int(part) for part in target_time.strip().split(':'))
    if days_ahead == 0 and (ref.hour, ref.minute) >= (hh, mm):
        days_ahead = 7
    target_day = (ref + timedelta(days=days_ahead)).date()
    return target_day.isoformat()


def _clean_safe_str(value, *, max_len: int, field: str) -> str:
    if not isinstance(value, str):
        raise LedgerError(400, f'{field} 형식을 확인해 주세요.')
    cleaned = ' '.join(value.split()).strip()
    if not cleaned or len(cleaned) > max_len or not cleaned.isprintable():
        raise LedgerError(400, f'{field} 길이나 문자를 확인해 주세요.')
    if contains_sensitive_text(cleaned):
        raise LedgerError(400, '민감 정보나 금융 정보는 저장할 수 없어요.')
    return cleaned


def _atomic_write_json_0600(path: Path, payload) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.tmp.{os.getpid()}.{threading.get_ident()}')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class AgentMemory:
    """Owner-only Hermes user preferences + sanitized OpenClaw-style session memory store."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.prefs_path = self.root / 'user_prefs.json'
        self.session_path = self.root / 'session_memory.json'
        self.archive_db_path = self.root / 'memory_archive.sqlite'
        self.audit_path = self.root / 'memory_audit.jsonl'
        self.dream_state_path = self.root / 'dream_state.json'
        self._lock = threading.Lock()
        self._fts5_available: bool | None = None

    def _load_prefs_locked(self) -> dict:
        if not self.prefs_path.is_file():
            seeded = deepcopy(DEFAULT_PREFS)
            _atomic_write_json_0600(self.prefs_path, seeded)
            return seeded
        try:
            raw = json.loads(self.prefs_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        prefs = deepcopy(DEFAULT_PREFS)
        raw_bus = raw.get('favorite_bus')
        if isinstance(raw_bus, dict):
            for k in ('origin', 'destination', 'weekday', 'time', 'site'):
                v = raw_bus.get(k)
                if isinstance(v, str) and v.strip() and not contains_sensitive_text(v):
                    prefs['favorite_bus'][k] = v.strip()
            p_val = raw_bus.get('party')
            if type(p_val) is int and 1 <= p_val <= 10:
                prefs['favorite_bus']['party'] = p_val
        if type(raw.get('dining_party')) is int and 1 <= raw['dining_party'] <= 20:
            prefs['dining_party'] = raw['dining_party']
        if isinstance(raw.get('preferred_areas'), list):
            areas = [
                ' '.join(str(a).split()).strip()
                for a in raw['preferred_areas']
                if isinstance(a, str) and a.strip() and not contains_sensitive_text(a)
            ][:8]
            prefs['preferred_areas'] = areas
        if isinstance(raw.get('rail_origin'), str) and raw['rail_origin'].strip():
            if not contains_sensitive_text(raw['rail_origin']):
                prefs['rail_origin'] = raw['rail_origin'].strip()[:24]
        if isinstance(raw.get('assistant_tone'), str) and raw['assistant_tone'] in _ALLOWED_TONES:
            prefs['assistant_tone'] = raw['assistant_tone']
        if isinstance(raw.get('assistant_name'), str) and raw['assistant_name'].strip():
            if not contains_sensitive_text(raw['assistant_name']):
                prefs['assistant_name'] = raw['assistant_name'].strip()[:16]
        if isinstance(raw.get('work_style'), str) and raw['work_style'] in ALLOWED_WORK_STYLES:
            prefs['work_style'] = raw['work_style']
        if type(raw.get('session_ttl_days')) is int and raw['session_ttl_days'] in _ALLOWED_TTL_DAYS:
            prefs['session_ttl_days'] = raw['session_ttl_days']
        if type(raw.get('briefing_enabled')) is bool:
            prefs['briefing_enabled'] = raw['briefing_enabled']
        if type(raw.get('briefing_hour_kst')) is int and 0 <= raw['briefing_hour_kst'] <= 23:
            prefs['briefing_hour_kst'] = raw['briefing_hour_kst']
        if isinstance(raw.get('preferred_pay'), str) and raw['preferred_pay'] in _ALLOWED_PAY_METHODS:
            prefs['preferred_pay'] = raw['preferred_pay']
        if isinstance(raw.get('notify_channel'), str) and raw['notify_channel'] in _ALLOWED_NOTIFY_CHANNELS:
            prefs['notify_channel'] = raw['notify_channel']
        return prefs

    def get_prefs(self) -> dict:
        with self._lock:
            return self._load_prefs_locked()

    def update_prefs(self, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise LedgerError(400, '단골 설정 형식을 확인해 주세요.')
        with self._lock:
            prefs = self._load_prefs_locked()
            if 'favorite_bus' in patch:
                raw_bus = patch['favorite_bus']
                if not isinstance(raw_bus, dict):
                    raise LedgerError(400, '단골 버스 설정 형식을 확인해 주세요.')
                bus = dict(prefs['favorite_bus'])
                if 'origin' in raw_bus:
                    bus['origin'] = _clean_safe_str(raw_bus['origin'], max_len=24, field='출발지')
                if 'destination' in raw_bus:
                    bus['destination'] = _clean_safe_str(raw_bus['destination'], max_len=24, field='도착지')
                if 'weekday' in raw_bus:
                    wd = _clean_safe_str(raw_bus['weekday'], max_len=12, field='요일')
                    if wd not in WEEKDAYS:
                        raise LedgerError(400, '단골 요일은 월요일~일요일 중 하나여야 해요.')
                    bus['weekday'] = wd if wd.endswith('요일') else f'{wd}요일'
                if 'time' in raw_bus:
                    tm = _clean_safe_str(raw_bus['time'], max_len=8, field='출발 시각')
                    if not _TIME_RE.match(tm):
                        raise LedgerError(400, '출발 시각은 HH:MM 형식으로 적어 주세요.')
                    bus['time'] = tm
                if 'party' in raw_bus:
                    party = raw_bus['party']
                    if type(party) is not int or not (1 <= party <= 10):
                        raise LedgerError(400, '인원은 1~10명 사이여야 해요.')
                    bus['party'] = party
                if 'site' in raw_bus:
                    site = _clean_safe_str(raw_bus['site'], max_len=24, field='버스 예매 사이트')
                    if site not in _ALLOWED_BUS_SITES:
                        raise LedgerError(400, '지원하는 버스 사이트(kobus, tmoney_bus)를 선택해 주세요.')
                    bus['site'] = site
                prefs['favorite_bus'] = bus

            if 'dining_party' in patch:
                dp = patch['dining_party']
                if type(dp) is not int or not (1 <= dp <= 20):
                    raise LedgerError(400, '기본 식당 인원은 1~20명 사이여야 해요.')
                prefs['dining_party'] = dp

            if 'preferred_areas' in patch:
                raw_areas = patch['preferred_areas']
                if not isinstance(raw_areas, list) or len(raw_areas) > 8:
                    raise LedgerError(400, '선호 지역 목록을 확인해 주세요.')
                prefs['preferred_areas'] = [
                    _clean_safe_str(a, max_len=24, field='선호 지역')
                    for a in raw_areas
                ]

            if 'rail_origin' in patch:
                prefs['rail_origin'] = _clean_safe_str(patch['rail_origin'], max_len=24, field='기본 열차 출발역')

            if 'assistant_tone' in patch:
                tone = _clean_safe_str(patch['assistant_tone'], max_len=16, field='비서 말투')
                if tone not in _ALLOWED_TONES:
                    raise LedgerError(400, '비서 말투는 polite(존댓말) 또는 friendly(친근한 말투) 중 하나여야 해요.')
                prefs['assistant_tone'] = tone

            if 'assistant_name' in patch:
                prefs['assistant_name'] = _clean_safe_str(patch['assistant_name'], max_len=16, field='비서 이름')

            if 'work_style' in patch:
                ws = _clean_safe_str(patch['work_style'], max_len=24, field='작업 호흡')
                if ws not in ALLOWED_WORK_STYLES:
                    raise LedgerError(400, '작업 호흡은 ceo_delegate, warm_partner, concise_exec 중 하나여야 해요.')
                prefs['work_style'] = ws

            if 'session_ttl_days' in patch:
                ttl = patch['session_ttl_days']
                if type(ttl) is not int or ttl not in _ALLOWED_TTL_DAYS:
                    raise LedgerError(400, '세션 보관 기한은 7일, 14일, 30일 중 하나를 선택해 주세요.')
                prefs['session_ttl_days'] = ttl

            if 'briefing_enabled' in patch:
                if type(patch['briefing_enabled']) is not bool:
                    raise LedgerError(400, '아침 브리핑 설정 형식을 확인해 주세요.')
                prefs['briefing_enabled'] = patch['briefing_enabled']

            if 'briefing_hour_kst' in patch:
                hour = patch['briefing_hour_kst']
                if type(hour) is not int or not (0 <= hour <= 23):
                    raise LedgerError(400, '아침 브리핑 시각은 0~23시 사이여야 해요.')
                prefs['briefing_hour_kst'] = hour

            if 'preferred_pay' in patch:
                pay = _clean_safe_str(patch['preferred_pay'], max_len=24, field='선호 결제 수단')
                if pay not in _ALLOWED_PAY_METHODS:
                    raise LedgerError(400, '선호 결제 수단은 naver_pay, kakao_pay, toss_pay, card_direct 중 하나여야 해요.')
                prefs['preferred_pay'] = pay

            if 'notify_channel' in patch:
                ch = _clean_safe_str(patch['notify_channel'], max_len=16, field='알림 채널')
                if ch not in _ALLOWED_NOTIFY_CHANNELS:
                    raise LedgerError(400, '알림 채널은 kakao, local, discord 중 하나여야 해요.')
                prefs['notify_channel'] = ch

            _atomic_write_json_0600(self.prefs_path, prefs)
            return prefs

    def next_favorite_bus(self, *, now: datetime | None = None) -> dict:
        bus = dict(self.get_prefs()['favorite_bus'])
        bus['date'] = compute_next_weekday_date(bus['weekday'], bus['time'], now=now)
        return bus

    def _load_facts_locked(self, *, now: datetime) -> list[dict]:
        if not self.session_path.is_file():
            return []
        try:
            rows = json.loads(self.session_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        if not isinstance(rows, list):
            return []
        cutoff = now - timedelta(days=RECENCY_DAYS)
        kept: list[dict] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            fact = ' '.join(str(row.get('fact') or '').split()).strip()
            ts_raw = str(row.get('ts') or '').strip()
            if not fact or contains_sensitive_text(fact) or not ts_raw:
                continue
            try:
                parsed_ts = datetime.fromisoformat(ts_raw)
                if parsed_ts.tzinfo is None:
                    parsed_ts = parsed_ts.replace(tzinfo=KST)
            except ValueError:
                continue
            if parsed_ts < cutoff:
                continue
            kept.append({
                'fact': fact[:180],
                'ts': parsed_ts.isoformat(),
                'tool': str(row.get('tool') or '')[:32],
            })
        return kept[-MAX_SESSION_FACTS:]

    def flush_turn(
        self,
        prompt: str,
        answer: str,
        action: dict | None = None,
        *,
        now: datetime | None = None,
    ) -> dict | None:
        """Persist a single sanitized memory digest line without storing sensitive payloads."""
        if not isinstance(prompt, str) or not isinstance(answer, str):
            return None
        if contains_sensitive_text(prompt) or contains_sensitive_text(answer):
            return None
        clean_prompt = ' '.join(prompt.split()).strip()
        if not clean_prompt:
            return None
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)

        tool = str(action.get('tool') or '').strip() if isinstance(action, dict) else ''
        summary_parts = [clean_prompt[:90]]
        if isinstance(action, dict):
            details = []
            for key in ('origin', 'destination', 'date', 'time', 'venue', 'query', 'site'):
                val = action.get(key)
                if isinstance(val, str) and val.strip() and not contains_sensitive_text(val):
                    details.append(f'{key}={val.strip()[:24]}')
            if details:
                summary_parts.append(', '.join(details))
        fact = ' · '.join(summary_parts)[:180]
        if contains_sensitive_text(fact):
            return None

        entry = {'fact': fact, 'ts': ref_now.isoformat(), 'tool': tool[:32]}
        with self._lock:
            rows = self._load_facts_locked(now=ref_now)
            rows = [r for r in rows if r['fact'] != fact]
            rows.append(entry)
            rows = rows[-MAX_SESSION_FACTS:]
            _atomic_write_json_0600(self.session_path, rows)
            self._archive_fact_locked(fact=fact, tool=tool[:32], ts=ref_now)
        return entry

    def recent_facts(self, limit: int = 5, *, now: datetime | None = None) -> list[str]:
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        with self._lock:
            rows = self._load_facts_locked(now=ref_now)
        capped = max(1, min(int(limit), MAX_SESSION_FACTS))
        return [r['fact'] for r in reversed(rows[-capped:])]

    def _open_archive_locked(self) -> sqlite3.Connection:
        self.archive_db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.archive_db_path), timeout=5.0)
        try:
            os.chmod(self.archive_db_path, 0o600)
        except OSError:
            pass
        conn.execute(
            'CREATE TABLE IF NOT EXISTS memory_entries ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'fact TEXT NOT NULL, '
            'tool TEXT NOT NULL DEFAULT "", '
            'ts TEXT NOT NULL)'
        )
        if self._fts5_available is None:
            try:
                conn.execute('CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(fact, tool, content="memory_entries", content_rowid="id")')
                self._fts5_available = True
            except sqlite3.OperationalError:
                self._fts5_available = False
        return conn

    def _archive_fact_locked(self, *, fact: str, tool: str, ts: datetime) -> None:
        if not fact or contains_sensitive_text(fact):
            return
        try:
            with self._open_archive_locked() as conn:
                conn.execute('DELETE FROM memory_entries WHERE fact = ?', (fact,))
                cur = conn.execute('INSERT INTO memory_entries (fact, tool, ts) VALUES (?, ?, ?)', (fact, tool, ts.isoformat()))
                if self._fts5_available:
                    conn.execute('INSERT INTO memory_fts(rowid, fact, tool) VALUES (?, ?, ?)', (cur.lastrowid, fact, tool))
        except sqlite3.Error:
            pass

    def search_archive(self, query: str, *, limit: int = 10) -> list[dict]:
        """Search sanitized episodic history via SQLite FTS5 with automatic LIKE fallback."""
        clean_q = ' '.join(str(query or '').split()).strip()[:80]
        if not clean_q or contains_sensitive_text(clean_q):
            return []
        capped = max(1, min(int(limit), 30))
        with self._lock:
            try:
                with self._open_archive_locked() as conn:
                    rows = []
                    if self._fts5_available:
                        tokens = [f'"{tok}"' for tok in re.findall(r'[A-Za-z0-9가-힣]+', clean_q)[:5]]
                        if tokens:
                            try:
                                rows = conn.execute(
                                    'SELECT m.fact, m.tool, m.ts FROM memory_fts f '
                                    'JOIN memory_entries m ON m.id = f.rowid '
                                    'WHERE memory_fts MATCH ? ORDER BY m.id DESC LIMIT ?',
                                    (' AND '.join(tokens), capped),
                                ).fetchall()
                            except sqlite3.OperationalError:
                                rows = []
                    if not rows:
                        rows = conn.execute(
                            'SELECT fact, tool, ts FROM memory_entries WHERE fact LIKE ? ORDER BY id DESC LIMIT ?',
                            (f'%{clean_q}%', capped),
                        ).fetchall()
                    return [{'fact': r[0], 'tool': r[1], 'ts': r[2]} for r in rows if not contains_sensitive_text(r[0])]
            except sqlite3.Error:
                return []

    def dream_consolidate(self, *, now: datetime | None = None, max_entries: int = 150) -> dict:
        """Nightly lightweight consolidation: prune expired archive (>90d), deduplicate, enforce cap, log audit."""
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        cutoff = (ref_now - timedelta(days=90)).isoformat()
        cap = max(10, min(int(max_entries), 300))
        pruned_expired = 0
        pruned_cap = 0
        kept_count = 0

        with self._lock:
            # 1) Prune expired facts in session_memory.json too.
            session_rows = self._load_facts_locked(now=ref_now)
            _atomic_write_json_0600(self.session_path, session_rows)

            # 2) Consolidate SQLite archive.
            try:
                with self._open_archive_locked() as conn:
                    cur_exp = conn.execute('DELETE FROM memory_entries WHERE ts < ?', (cutoff,))
                    pruned_expired = cur_exp.rowcount or 0
                    all_rows = conn.execute('SELECT id, fact, tool, ts FROM memory_entries ORDER BY id DESC').fetchall()
                    seen: set[str] = set()
                    keep_ids: list[int] = []
                    for row_id, fact, _tool, _ts in all_rows:
                        if fact in seen or contains_sensitive_text(fact):
                            continue
                        seen.add(fact)
                        if len(keep_ids) < cap:
                            keep_ids.append(row_id)
                    if all_rows:
                        placeholders = ','.join('?' for _ in keep_ids) if keep_ids else ''
                        if keep_ids:
                            cur_cap = conn.execute(f'DELETE FROM memory_entries WHERE id NOT IN ({placeholders})', keep_ids)
                        else:
                            cur_cap = conn.execute('DELETE FROM memory_entries')
                        pruned_cap = cur_cap.rowcount or 0
                    kept_count = len(keep_ids)
                    if self._fts5_available:
                        conn.execute('INSERT INTO memory_fts(memory_fts) VALUES ("rebuild")')
            except sqlite3.Error:
                pass

            report = {
                'ts': ref_now.isoformat(),
                'date': ref_now.date().isoformat(),
                'pruned_expired': pruned_expired,
                'pruned_cap_or_dup': pruned_cap,
                'kept_entries': kept_count,
                'session_facts': len(session_rows),
            }
            _atomic_write_json_0600(self.dream_state_path, report)
            try:
                self.audit_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with self.audit_path.open('a', encoding='utf-8') as h:
                    h.write(json.dumps(report, ensure_ascii=False) + '\n')
                os.chmod(self.audit_path, 0o600)
            except OSError:
                pass
            return report

    def maybe_dream_daily(self, *, now: datetime | None = None) -> dict | None:
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        today_str = ref_now.date().isoformat()
        with self._lock:
            if self.dream_state_path.is_file():
                try:
                    raw = json.loads(self.dream_state_path.read_text(encoding='utf-8'))
                    if isinstance(raw, dict) and raw.get('date') == today_str:
                        return None
                except (OSError, ValueError):
                    pass
        return self.dream_consolidate(now=ref_now)
