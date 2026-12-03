"""AI-First tool orchestration prompt builder, action allowlist validator, and response parser."""
from __future__ import annotations

import json

from free_chat import contains_sensitive_text
from ledger import LedgerError

ALLOWED_SITES = frozenset({
    'catchtable',
    'naver_booking',
    'naver_shopping',
    'naver_search',
    'korail',
    'srt',
    'kobus',
    'tmoney_bus',
    'coupang',
    '11st',
    'gmarket',
    'kurly',
    'daisomall',
    'oliveyoung',
    'musinsa',
    'ohouse',
    'cgv',
    'yes24_ticket',
    'interpark_ticket',
    'gov24',
    'yeyak_seoul',
    'tabling',
})

ALLOWED_TOOLS = frozenset({
    'web_session',
    'mini_app',
    'bus_booking',
    'watch_create',
    'dining_heyyumi',
    'dining_catchtable',
    'rail_korail',
    'grocery',
    'events',
    'dacon',
    'product_search',
    'readiness',
})

_STRING_FIELDS = {
    'site': 32,
    'query': 80,
    'goal': 160,
    'prompt': 200,
    'venue': 80,
    'origin': 24,
    'destination': 24,
    'date': 24,
    'weekday': 12,
    'time': 24,
    'label': 40,
}

_SITE_ALIASES = {
    '캐치테이블': 'catchtable',
    '네이버예약': 'naver_booking',
    '네이버플레이스': 'naver_booking',
    '네이버': 'naver_booking',
    '네이버쇼핑': 'naver_shopping',
    '스마트스토어': 'naver_shopping',
    '네이버검색': 'naver_search',
    '지식인': 'naver_search',
    '지식in': 'naver_search',
    '코레일': 'korail',
    '코레일+': 'korail',
    'srt': 'srt',
    '에스알티': 'srt',
    '고속버스': 'kobus',
    '코버스': 'kobus',
    'kobus': 'kobus',
    '시외버스': 'tmoney_bus',
    '티머니': 'tmoney_bus',
    '티머니고': 'tmoney_bus',
    '티머니go': 'tmoney_bus',
    '쿠팡': 'coupang',
    '11번가': '11st',
    '십일번가': '11st',
    '11st': '11st',
    '지마켓': 'gmarket',
    'g마켓': 'gmarket',
    'gmarket': 'gmarket',
    '컬리': 'kurly',
    '다이소': 'daisomall',
    '다이소몰': 'daisomall',
    '올리브영': 'oliveyoung',
    '무신사': 'musinsa',
    '오늘의집': 'ohouse',
    'cgv': 'cgv',
    '씨지브이': 'cgv',
    'yes24': 'yes24_ticket',
    '예스24': 'yes24_ticket',
    '인터파크': 'interpark_ticket',
    '정부24': 'gov24',
    '서울시예약': 'yeyak_seoul',
    '서울시': 'yeyak_seoul',
    '테이블링': 'tabling',
}


def _clean_field(value, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = ' '.join(value.split()).strip()
    if not cleaned or len(cleaned) > limit or not cleaned.isprintable():
        return None
    if contains_sensitive_text(cleaned):
        return None
    return cleaned


def validate_agent_action(raw, *, extra_sites: dict | None = None) -> dict | None:
    """Validate and sanitize a model-proposed structured action against strict allowlists."""
    if not isinstance(raw, dict):
        return None
    tool = raw.get('tool')
    if not isinstance(tool, str) or tool not in ALLOWED_TOOLS:
        return None

    allowed_sites = set(ALLOWED_SITES)
    if isinstance(extra_sites, dict):
        allowed_sites.update(str(k).lower() for k in extra_sites if isinstance(k, str) and k.startswith('custom_'))

    action: dict[str, object] = {'tool': tool}
    for key, limit in _STRING_FIELDS.items():
        if key not in raw or raw[key] is None:
            continue
        cleaned = _clean_field(raw[key], limit)
        if cleaned is None:
            continue
        if key == 'site':
            normalized = _SITE_ALIASES.get(cleaned.replace(' ', '').lower(), cleaned.lower())
            if normalized in allowed_sites:
                action['site'] = normalized
        else:
            action[key] = cleaned

    party = raw.get('party')
    if type(party) is int and 1 <= party <= 20:
        action['party'] = party
    elif isinstance(party, str) and party.strip().isdigit():
        num = int(party.strip())
        if 1 <= num <= 20:
            action['party'] = num

    if tool == 'web_session' and 'site' not in action:
        action['site'] = 'naver_booking'
    return action


def build_agent_instructions(
    readiness_items: list[dict] | None = None,
    *,
    prefs: dict | None = None,
    next_bus: dict | None = None,
    recent_facts: list[str] | None = None,
    extra_sites: dict | None = None,
) -> str:
    """Build system instructions embedding live Mac readiness, owner USER_PREFS, recent memory, and tool catalog."""
    status_lines = []
    for item in readiness_items or []:
        if not isinstance(item, dict):
            continue
        ident = str(item.get('id') or '').strip()
        label = str(item.get('label') or ident).strip()
        ready = 'READY' if item.get('ready') else 'NEED'
        note = str(item.get('note') or '').strip()
        if ident:
            status_lines.append(f'- {ident} ({label}): [{ready}] {note}'.strip())
    readiness_block = '\n'.join(status_lines) if status_lines else '- 준비 상태 정보 없음'

    prefs_lines = []
    bus = next_bus if isinstance(next_bus, dict) else (prefs or {}).get('favorite_bus')
    if isinstance(bus, dict):
        origin = str(bus.get('origin') or '강릉')
        dest = str(bus.get('destination') or '서울')
        weekday = str(bus.get('weekday') or '금요일')
        time_str = str(bus.get('time') or '18:00')
        date_str = str(bus.get('date') or '').strip()
        date_note = f' (다가오는 날짜 {date_str})' if date_str else ''
        site = str(bus.get('site') or 'kobus')
        prefs_lines.append(
            f'- 단골 버스: {origin} → {dest} {weekday} {time_str}{date_note}, {bus.get("party", 1)}명, 사이트={site}'
        )
    if isinstance(prefs, dict):
        if prefs.get('dining_party'):
            prefs_lines.append(f'- 기본 식당 인원: {prefs["dining_party"]}명')
        if prefs.get('preferred_areas'):
            prefs_lines.append(f'- 선호 지역: {", ".join(str(a) for a in prefs["preferred_areas"])}')
        if prefs.get('rail_origin'):
            prefs_lines.append(f'- 기본 열차 출발역: {prefs["rail_origin"]}')
    prefs_block = '\n'.join(prefs_lines) if prefs_lines else '- 단골 버스: 강릉 → 서울 금요일 18:00 (kobus)'

    memory_lines = [f'- {fact}' for fact in (recent_facts or []) if isinstance(fact, str) and fact.strip()]
    memory_block = '\n'.join(memory_lines) if memory_lines else '- 최근 저장된 작업 기억 없음'

    assistant_name = str((prefs or {}).get('assistant_name') or '포비').strip()[:16] or '포비'
    tone = (prefs or {}).get('assistant_tone')
    tone_line = (
        '한국어로 친근하고 가볍고 다정한 반말 톤으로 답하세요.'
        if tone == 'friendly'
        else '한국어로 따뜻하고 자연스러우며 명확한 존댓말로 답하세요.'
    )
    custom_note = ''
    if isinstance(extra_sites, dict) and extra_sites:
        custom_list = ', '.join(f'{k}({v.get("label", k)})' for k, v in list(extra_sites.items())[:12] if isinstance(v, dict))
        if custom_list:
            custom_note = f' (사용자 추가 사이트: {custom_list})'

    return (
        f'당신은 소유자의 개인 비서 "{assistant_name}"입니다. {tone_line}\n'
        '사용자의 맥 스튜디오에 실제로 연결된 기능·단골 설정·최근 기억을 읽고, 일반 대화·질문 정리·포비 도구 선택을 수행합니다.\n\n'
        '[중요 원칙]\n'
        '1. 결코 외부 결제, 예약 확정, 제출, 전화, 타 앱(캐치테이블/코레일+/티머니GO 등) iOS 화면 직접 터치를 "이미 완료했다"고 말하지 마세요.\n'
        '2. iPhone 보안 정책상 아이폰 안의 다른 앱 버튼을 대신 누를 수는 없지만, 맥의 격리된 전용 Chrome 프로필(`web_session`)이나 헤이유미 실시간 좌석 API(`dining_heyyumi`), 단골 고속버스(`bus_booking`), 백그라운드 감시(`watch_create`), 코레일+ 조건 복사 열기(`rail_korail`)로 도울 수 있음을 정직하게 안내하세요.\n'
        '3. 사용자가 "단골 버스", "금요일 강릉 서울 버스" 등을 말하면 [소유자 단골 설정]의 값을 즉시 사용해 action을 제안하고 같은 조건을 다시 묻지 마세요. 날짜·인원 등 핵심 조건이 전혀 없을 때만 1~2문장으로 되물으세요.\n'
        '4. 개인정보·비밀번호·카드번호 입력이나 결제·CAPTCHA는 항상 사용자가 맥/폰에서 직접 확인·승인해야 합니다.\n\n'
        '[소유자 단골 설정 (USER_PREFS)]\n'
        f'{prefs_block}\n\n'
        '[최근 작업 기억 요약]\n'
        f'{memory_block}\n\n'
        '[현재 맥 서비스 준비 상태]\n'
        f'{readiness_block}\n\n'
        '[사용 가능한 action.tool 화이트리스트]\n'
        '- "bus_booking": 고속·시외버스 예매/단골 강릉→서울 금요일 18:00 버스 준비 (site: kobus|tmoney_bus, origin, destination, date, weekday, time, party, goal)\n'
        '- "watch_create": 버스 배차·식당·공연·쇼핑몰 백그라운드 감시 등록 (site, origin, destination, date, time, goal)\n'
        f'- "web_session": 맥 격리 Chrome 웹 에이전트 열기 (site: catchtable|naver_booking|naver_shopping|naver_search|korail|srt|kobus|tmoney_bus|coupang|11st|gmarket|kurly|daisomall|oliveyoung|musinsa|ohouse|cgv|yes24_ticket|interpark_ticket|gov24|yeyak_seoul|tabling{custom_note}, optional query, goal) · 미용실/네일/병원/숙소 예약은 naver_booking, 여러 쇼핑몰 가격비교는 naver_shopping, 일반 한국 정보/후기 검색은 naver_search를 선택하세요.\n'
        '- "mini_app": 대화형 오프라인 선언형 미니앱 생성·열기 (체크리스트, N빵 계산기, 결정 도우미, 일정 연동 보드 등; optional prompt)\n'
        '- "dining_heyyumi": 헤이유미 실시간 빈자리·예약 (optional query/venue, party)\n'
        '- "dining_catchtable": 캐치테이블 조건 복사·앱 열기 및 식당 기록 (optional venue, party, date, time)\n'
        '- "rail_korail": 코레일+ 조건 복사·열기 (optional origin, destination, date, time, party)\n'
        '- "grocery": 우리 집 장보기 쿠팡·컬리·네이버 비교\n'
        '- "events": 서울시 행사·공모전 예약/응모 카드 열기\n'
        '- "dacon": 데이콘 파일·코드 제출\n'
        '- "product_search": 맥 웹·안드로이드 최저가 상품 검색 (optional query)\n'
        '- "readiness": 맥 서비스 준비 상태 확인\n\n'
        '[응답 형식]\n'
        '반드시 아래 JSON 객체 하나만 출력하세요 (설명 추가 금지):\n'
        '{"answer": "<사용자에게 보여줄 자연스러운 한국어 답변>", "action": {"tool": "<도구명>", ...} | null}'
    )


def parse_agent_response(raw_text: str, *, extra_sites: dict | None = None) -> dict:
    """Parse model output into {'answer': str, 'action': dict | None}, failing safely to plain text."""
    if not isinstance(raw_text, str):
        raise LedgerError(502, 'AI 비서 응답을 확인하지 못했어요.')
    stripped = raw_text.strip()
    if not stripped:
        raise LedgerError(502, 'AI 비서 응답을 확인하지 못했어요.')

    candidate = stripped
    if candidate.startswith('```'):
        lines = candidate.splitlines()
        if lines and lines[0].startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip() == '```':
            lines = lines[:-1]
        candidate = '\n'.join(lines).strip()

    parsed = None
    for text in (candidate,):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                parsed = obj
                break
        except ValueError:
            start, end = text.find('{'), text.rfind('}')
            if 0 <= start < end:
                try:
                    obj = json.loads(text[start : end + 1])
                    if isinstance(obj, dict):
                        parsed = obj
                except ValueError:
                    pass

    if isinstance(parsed, dict) and isinstance(parsed.get('answer'), str) and parsed['answer'].strip():
        return {
            'answer': parsed['answer'].strip(),
            'action': validate_agent_action(parsed.get('action'), extra_sites=extra_sites),
        }

    return {'answer': stripped, 'action': None}
