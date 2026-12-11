"""Structured Layer-3 site navigation recipes (Teacher-distilled -> local student execution)."""
from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re

_KST = timezone(timedelta(hours=9))
_WD_MAP = {'월': 0, '화': 1, '수': 2, '목': 3, '금': 4, '토': 5, '일': 6}

_RECIPES_PATH = Path(__file__).resolve().with_name('site_recipes.json')
_CACHE: dict[str, dict] | None = None

_KNOWN_RAIL_STATIONS = (
    '광주송정', '부산사상', '동대구', '서대전', '천안아산', '오송', '수서', '서울', '용산',
    '광명', '수원', '평택지제', '대전', '김천구미', '울산', '포항', '신경주', '경주',
    '부산', '강릉', '전주', '익산', '여수엑스포', '순천', '목포', '마산', '창원중앙',
)

_KR_COUNT_MAP = {
    '한': '1', '두': '2', '세': '3', '네': '4',
    '다섯': '5', '여섯': '6', '일곱': '7', '여덟': '8',
}

_KNOWN_BUS_TERMINALS = (
    '센트럴시티(서울)', '광주(유·스퀘어)', '성남(분당)', '서울경부', '센트럴시티',
    '동서울', '부산사상', '대전복합', '동대구', '서울', '부산', '대전', '광주',
    '대구', '천안', '유성', '전주', '강릉', '경주', '울산', '포항', '수원',
    '인천', '청주', '속초', '여수', '순천', '목포', '마산', '창원', '김해', '통영',
)

_KOBUS_TERMINAL_ALIASES = {
    '서울': '서울경부',
    '강남': '서울경부',
    '고속터미널': '서울경부',
    '센트럴': '센트럴시티(서울)',
    '센트럴시티': '센트럴시티(서울)',
    '대전': '대전복합',
    '광주': '광주(유·스퀘어)',
    '대구': '동대구',
    '성남': '성남(분당)',
    '분당': '성남(분당)',
    '사상': '부산사상',
}

_TMONEY_TERMINAL_ALIASES = {
    '서울': '동서울',
    '강변': '동서울',
    '남부': '서울남부',
    '남부터미널': '서울남부',
    '강릉': '강릉시외터미널',
    '경주': '경주시외',
    '광주': '광주(유·스퀘어)',
    '대전': '대전복합',
    '대구': '대구서부',
    '인천공항': '인천공항1터미널',
}

_KOBUS_MULTI_TERMINAL_DEFAULTS = {
    '서울경부': ('서울', ('서울경부', '센트럴시티', '동서울', '강남', '고속터미널')),
    '대전복합': ('대전', ('대전복합', '유성', '대전청사')),
    '동대구': ('대구', ('동대구', '서대구', '대구서부')),
}
_TMONEY_MULTI_TERMINAL_DEFAULTS = {
    '동서울': ('서울', ('동서울', '서울남부', '남부터미널', '서울경부', '센트럴시티')),
    '대전복합': ('대전', ('대전복합', '유성', '대전서부')),
    '대구서부': ('대구', ('대구서부', '동대구', '북부정류장')),
}

_TIME_OF_DAY_NEXT = r'(?:새벽|아침|오전|점심|오후|저녁|밤|첫차|막차|\d{1,2}\s*시)'
_TRANSIT_PERIOD_DEFAULTS = (
    ('새벽', '05:00'),
    ('아침', '06:00'),
    ('오전', '09:00'),
    ('점심', '12:00'),
    ('오후', '14:00'),
    ('저녁', '18:00'),
    ('밤', '21:00'),
)

_LEADING_DISCOURSE_RE = re.compile(
    r'^(?:아\s*그리고|아|그리고|근데|그런데|혹시|저기|어|음)\s*[,!?]?\s+'
)
_BOOKING_POLICY_INQUIRY_RE = re.compile(
    r'(?:예약\s*(?:시간\s*)?(?:변경|취소)(?!\s*없이)|변경\s*[·/]?\s*취소|취소\s*[·/]?\s*변경|'
    r'(?:변경|취소)\s*수수료|수수료\s*(?:물어야|내야|확인|규정|[·/]\s*환불)|환불\s*규정|'
    r'예약금\s*차감|위약금|노쇼|당일\s*취소|미루려면|미루면|예약\s*시간.{0,12}바꿀|'
    r'변경하거나\s*취소하지\s*않기)'
)
_NON_BRANCH_JEOM_RE = re.compile(
    r'(?:음식점|전문점|백화점|편의점|할인점|대형점|직영점|판매점|취급점|가맹점|면세점|서점|문구점|제과점|정육점|주점|반점|식료품점)$'
)
_BRANCH_SUFFIX_RE = re.compile(r'[가-힣A-Za-z0-9]{2,}점(?=\s|$)')
_NON_STATION_TOKENS = frozenset({
    '코레일', '레츠코레일', '에스알티', '케텍스', '기차', '열차', '고속버스', '시외버스',
    '코버스', '티머니', '네이버', '카카오', '포비', '앱', '사이트', '웹',
})
_NEGATION_FOLLOW_RE = re.compile(r'^\s*(?:은|는|이|가)?\s*(?:말고|아니|제외)')
_GENERIC_PLACE_MODIFIERS = frozenset({
    '맛집', '유명한', '유명', '인기', '근처', '주변', '추천', '핫플', '가볼만한',
    '예약', '가능', '좋은', '맛있는', '조용한', '분위기', '탐색',
})
_GENERIC_PLACE_CATEGORIES = frozenset({
    '식당', '음식점', '레스토랑', '카페', '베이커리', '빵집', '디저트',
    '미용실', '헤어샵', '헤어', '병원', '치과', '피부과', '한의원',
    '네일', '네일샵', '숙소', '펜션', '호텔', '이자카야', '고깃집',
    '고기집', '술집', '포차', '바', '브런치', '오마카세', '파스타집',
    '국밥집', '분식집', '케이크집', '카페거리',
})
_GENERIC_FOOD_WORDS = frozenset({
    '파스타', '알리오올리오', '크림파스타', '토마토파스타', '로제파스타',
    '봉골레', '까르보나라', '케이크', '생크림', '당근케이크', '초코케이크',
    '치즈케이크', '딸기케이크', '티라미수', '피자', '초밥', '스시', '라멘',
    '우동', '돈까스', '돈가스', '삼겹살', '갈비', '한우', '스테이크', '치킨',
    '국밥', '냉면', '칼국수', '김밥', '떡볶이', '마라탕', '쌀국수', '타코',
    '버거', '햄버거', '샌드위치', '샐러드', '커리', '카레', '물회', '회',
    '해산물', '중식', '한식', '일식', '양식', '분식', '커피', '와인', '맥주',
})
_GENERIC_AREA_LANDMARKS = frozenset({
    '서울', '강남', '강남역', '성수', '성수동', '홍대', '홍대입구', '연남', '연남동',
    '이태원', '한남', '한남동', '잠실', '여의도', '광명', '이케아', '판교', '분당',
    '수원', '인천', '부산', '해운대', '광안리', '서면', '대전', '대구', '광주',
    '제주', '강릉', '속초', '경주', '전주', '압구정', '청담', '신사', '가로수길',
    '명동', '종로', '을지로', '익선동', '망원', '합정', '상수', '신촌', '건대',
    '혜화', '대학로', '삼성', '코엑스', '선릉', '역삼', '교대', '서초', '반포',
    '용산', '송리단길', '샤로수길',
})

_WEEKDAY_RE = re.compile(r'(?:(?:이번|다음)\s*주\s*)?([월화수목금토일])요일')
_ISO_DATE_RE = re.compile(r'\b(20\d{2}-\d{2}-\d{2})\b')
_KR_MONTH_DAY_RE = re.compile(r'(\d{1,2})\s*월\s*(\d{1,2})\s*일')
_HHMM_RE = re.compile(r'(?:(오전|오후|새벽|아침|점심|저녁|밤)\s*)?\b([01]?\d|2[0-3]):([0-5]\d)\b')
_KR_TIME_RE = re.compile(
    r'(오전|오후|새벽|아침|점심|저녁|밤)?\s*(\d{1,2})\s*시(?!간)(?:\s*(\d{1,2})\s*분|\s*(반))?'
)
# Digits only match 명|인 (never 30분); Korean count words may use 명|분.
_PARTY_RE = re.compile(
    r'(?:(\d{1,2})\s*(명|인)|(한|두|세|네|다섯|여섯|일곱|여덟)\s*(명|분))(?=\s|$|[,.)])'
)

_PLACE_SCHEDULE_NOISE_RES = (
    re.compile(r'\b20\d{2}-\d{2}-\d{2}\b'),
    re.compile(r'\d{1,2}\s*월\s*\d{1,2}\s*일'),
    re.compile(r'(?:(?:이번|다음)\s*주\s*)?[월화수목금토일]요일(?:\s*에)?'),
    re.compile(r'(?<![가-힣])(?:오늘|내일|모레)(?=(?![가-힣])|\s*(?:오전|오후|새벽|아침|점심|저녁|밤))(?:\s*(?:오전|오후|새벽|아침|점심|저녁|밤))?'),
    re.compile(r'(?:오전|오후|새벽|아침|점심|저녁|밤)\s*\d{1,2}\s*시(?!간)(?:\s*(?:\d{1,2}\s*분|반))?(?:\s*(?:쯤|이후|전후|에|경))?'),
    re.compile(r'(?:(?:오전|오후|새벽|아침|점심|저녁|밤)\s*)?\b\d{1,2}:\d{2}\b(?:\s*(?:이후|쯤|전후|에|경))?'),
    re.compile(r'(?<!\d)(?!24\s*시)(?:1?\d|2[0-3])\s*시(?!간)(?:\s*(?:\d{1,2}\s*분|반))(?:\s*(?:쯤|이후|전후|에|경))?'),
    re.compile(r'(?<!\d)(?!24\s*시)(?:1?\d|2[0-3])\s*시(?!간)(?:\s*(?:쯤|이후|전후|에|경))(?=\s|$)'),
    re.compile(r'(?<!\d)(?!24\s*시)(?:1?\d|2[0-3])\s*시(?!간)(?=\s*(?:\d+\s*(?:명|인)|(?:한|두|세|네|다섯|여섯|일곱|여덟)\s*(?:명|분)|예약|$))'),
    re.compile(r'(?:^|\s)(?:오전|오후|새벽|아침|점심|저녁|밤)(?=\s|$)'),
    re.compile(r'(?:\d{1,2}\s*(?:명|인)|(?:한|두|세|네|다섯|여섯|일곱|여덟)\s*(?:명|분))(?=\s|$)'),
    re.compile(r'네이버\s*(?:예약|플레이스)(?:에서|으로|로)?'),
    re.compile(r'네이버\s*(?=(?:미용실|헤어|식당|맛집|카페|병원|치과|피부과|네일|숙소|호텔|펜션))'),
    re.compile(r'캐치테이블(?:에서|으로|로)?|테이블링(?:에서|으로|로)?'),
    re.compile(r'(?:방문\s*)?예약(?:해\s*줘|해줘|하기|좀|해|잡아줘|잡아\s*줘|진행해줘)?'),
    re.compile(r'웨이팅(?:해\s*줘|해줘|걸어줘|걸어\s*줘)?'),
    re.compile(r'(?:^|\s)(?:추천해\s*줘|추천해줘|찾아\s*줘|찾아줘|알려\s*줘|알려줘|해\s*줘|해줘|좀)(?=\s|$)'),
)

_STATION_SUFFIX_RE = re.compile(r'(?:에서|으로|까지|역|발|행|로)+$')


def load_site_recipes(path: Path | None = None) -> dict[str, dict]:
    """Load validated Layer-3 site recipes from disk."""
    global _CACHE
    if path is None and _CACHE is not None:
        return copy.deepcopy(_CACHE)
    target = path or _RECIPES_PATH
    data = json.loads(target.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('site_recipes.json must be a JSON object')
    out: dict[str, dict] = {}
    for site_id, rec in data.items():
        if not isinstance(rec, dict):
            continue
        if rec.get('schema') != 'pobi-site-recipe-v1':
            raise ValueError(f'invalid recipe schema for {site_id}')
        if rec.get('site_id') != site_id:
            raise ValueError(f'recipe site_id mismatch for {site_id}')
        if not isinstance(rec.get('steps'), list):
            raise ValueError(f'recipe steps must be a list for {site_id}')
        out[site_id] = rec
    if path is None:
        _CACHE = copy.deepcopy(out)
    return copy.deepcopy(out)


def get_site_recipe(site_id: str | None) -> dict | None:
    if not isinstance(site_id, str) or not site_id.strip():
        return None
    return load_site_recipes().get(site_id.strip().lower())


def format_recipe_playbook_hint(site_id: str | None) -> str:
    rec = get_site_recipe(site_id)
    if not rec:
        return ''
    return str(rec.get('playbook_summary') or '').strip()


def clean_place_search_query(raw: str) -> str:
    """Strip schedule/party/action noise from Naver Place query while preserving venue numbers."""
    original = ' '.join(str(raw or '').split()).strip()
    if not original:
        return ''
    cleaned = original
    for _ in range(3):
        next_cleaned = _LEADING_DISCOURSE_RE.sub('', cleaned).strip()
        if next_cleaned == cleaned:
            break
        cleaned = next_cleaned
    for pat in _PLACE_SCHEDULE_NOISE_RES:
        cleaned = pat.sub(' ', cleaned)
    cleaned = re.sub(r'[,·/]+', ' ', cleaned)
    cleaned = ' '.join(cleaned.split()).strip()
    return cleaned or original


def is_booking_policy_inquiry(goal: str) -> bool:
    """Return True when the goal asks about changing/canceling an existing booking or fee rules."""
    return bool(_BOOKING_POLICY_INQUIRY_RE.search(str(goal or '')))


def is_generic_place_discovery_query(venue: str) -> bool:
    """Return True when venue is only food/category/area discovery words rather than a store name."""
    cleaned = clean_place_search_query(venue)
    if not cleaned:
        return False
    for m in _BRANCH_SUFFIX_RE.finditer(cleaned):
        if not _NON_BRANCH_JEOM_RE.search(m.group(0)):
            return False
    tokens = [tok.strip('·,/()') for tok in cleaned.split() if tok.strip('·,/()')]
    if not tokens:
        return False
    all_generic = _GENERIC_PLACE_MODIFIERS | _GENERIC_PLACE_CATEGORIES | _GENERIC_FOOD_WORDS | _GENERIC_AREA_LANDMARKS
    core_discovery = _GENERIC_PLACE_MODIFIERS | _GENERIC_PLACE_CATEGORIES | _GENERIC_FOOD_WORDS
    has_core = False
    for tok in tokens:
        norm = re.sub(r'(?:근처|주변|역)$', '', tok) or tok
        food_stem = tok[:-1] if len(tok) >= 3 and tok.endswith('집') else ''
        if tok in core_discovery or norm in core_discovery or food_stem in _GENERIC_FOOD_WORDS:
            has_core = True
        if tok not in all_generic and norm not in all_generic and food_stem not in _GENERIC_FOOD_WORDS:
            return False
    return has_core


def describe_default_terminal_mappings(site_id: str, raw_text: str, slots: dict[str, str]) -> list[str]:
    """List multi-terminal city names that were auto-mapped to a default bus terminal."""
    table = (
        _KOBUS_MULTI_TERMINAL_DEFAULTS
        if site_id == 'kobus'
        else (_TMONEY_MULTI_TERMINAL_DEFAULTS if site_id == 'tmoney_bus' else {})
    )
    if not table:
        return []
    src = str(raw_text or '')
    notes: list[str] = []
    for key in ('origin', 'destination'):
        resolved = str(slots.get(key) or '').strip()
        spec = table.get(resolved)
        if not spec:
            continue
        city_name, explicit_tokens = spec
        if any(tok in src for tok in explicit_tokens):
            continue
        label = f'{city_name}→{resolved}'
        if label not in notes:
            notes.append(label)
    return notes


def _parse_transit_time_hint(text: str) -> str:
    """Infer departure-filter clock time for transit sites from spoken '첫차'/'막차' or period words."""
    if not text:
        return ''
    if re.search(r'첫차(?!\s*(?:은|는|이|가)?\s*(?:말고|아니|제외))', text):
        return '05:00'
    if re.search(r'막차(?!\s*(?:은|는|이|가)?\s*(?:말고|아니|제외))', text):
        return '21:00'
    for word, hhmm in _TRANSIT_PERIOD_DEFAULTS:
        trail = r'(?![가-힣])' if word == '밤' else ''
        if re.search(
            rf'(?:^|(?<![가-힣])|(?<=오늘)|(?<=내일)|(?<=낼)|(?<=모레)){word}{trail}(?!\s*(?:은|는|이|가)?\s*(?:말고|아니|제외))',
            text,
        ):
            return hhmm
    return ''


def _parse_time_24h(text: str) -> str:
    for m24 in _HHMM_RE.finditer(text):
        if _NEGATION_FOLLOW_RE.match(text[m24.end() :]):
            continue
        period, h, m = m24.group(1), int(m24.group(2)), int(m24.group(3))
        if period in ('오후', '저녁', '밤') and 1 <= h <= 11:
            h += 12
        elif period in ('오전', '새벽') and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f'{h:02d}:{m:02d}'
    for mkr in _KR_TIME_RE.finditer(text):
        if _NEGATION_FOLLOW_RE.match(text[mkr.end() :]):
            continue
        period, raw_h, raw_m, half = mkr.group(1), int(mkr.group(2)), mkr.group(3), mkr.group(4)
        if raw_h == 24 and not period:
            continue
        h = raw_h
        if period in ('오후', '저녁', '밤') and 1 <= h <= 11:
            h += 12
        elif period in ('오전', '새벽') and h == 12:
            h = 0
        if not (0 <= h <= 23):
            continue
        minute = 30 if half else (int(raw_m) if raw_m is not None else 0)
        if not (0 <= minute <= 59):
            continue
        return f'{h:02d}:{minute:02d}'
    return ''


def _clean_station_token(tok: str) -> str:
    cleaned = _STATION_SUFFIX_RE.sub('', tok.strip())
    return cleaned or tok.strip()


def _extract_rail_route(text: str) -> tuple[str, str]:
    arrow = re.search(r'([가-힣]{2,6}?)\s*(?:→|->)\s*([가-힣]{2,6}?)(?=[\s.,]|$)', text)
    if arrow:
        return _clean_station_token(arrow.group(1)), _clean_station_token(arrow.group(2))
    for from_to in re.finditer(
        r'([가-힣]{2,5}?)역?(?:에서|발)\s+([가-힣]{2,5}?)역?(?:행|으로|로|까지|가는|\s|$)',
        text,
    ):
        o = _clean_station_token(from_to.group(1))
        d = _clean_station_token(from_to.group(2))
        if o and d and o != d and o not in _NON_STATION_TOKENS and d not in _NON_STATION_TOKENS:
            return o, d
    found: list[tuple[int, str]] = []
    for st in _KNOWN_RAIL_STATIONS:
        for m in re.finditer(re.escape(st), text):
            found.append((m.start(), st))
    found.sort(key=lambda x: (x[0], -len(x[1])))
    dedup: list[str] = []
    for _, st in found:
        if st not in dedup and not any(st in prev for prev in dedup):
            dedup.append(st)
    if len(dedup) >= 2:
        return dedup[0], dedup[1]
    return '', ''


def _resolve_spoken_date_and_day(text: str, date_val: str, weekday_val: str, ref_today: date) -> tuple[str, str]:
    if date_val:
        parts = date_val.split('-')
        if parts and parts[-1].isdecimal():
            return date_val, str(int(parts[-1]))
    rel_tail = rf'(?=(?![가-힣])|(?:은|는|이|가|도)(?![가-힣])|{_TIME_OF_DAY_NEXT})'
    neg = r'(?!\s*(?:은|는|이|가)?\s*(?:말고|아니|제외))'
    if re.search(rf'(?<![가-힣])오늘{rel_tail}{neg}', text):
        return ref_today.isoformat(), str(ref_today.day)
    if re.search(rf'(?<![가-힣])내일{rel_tail}{neg}', text) or re.search(
        rf'(?<![가-힣])낼(?=\s*{_TIME_OF_DAY_NEXT}){neg}', text
    ):
        d = ref_today + timedelta(days=1)
        return d.isoformat(), str(d.day)
    if re.search(rf'(?<![가-힣])모레{rel_tail}{neg}', text):
        d = ref_today + timedelta(days=2)
        return d.isoformat(), str(d.day)
    if weekday_val and weekday_val[0] in _WD_MAP:
        target_wd = _WD_MAP[weekday_val[0]]
        if re.search(r'다음\s*주(?=\s|$|[월화수목금토일])', text):
            this_week_monday = ref_today - timedelta(days=ref_today.weekday())
            d = this_week_monday + timedelta(days=7 + target_wd)
            return d.isoformat(), str(d.day)
        delta = (target_wd - ref_today.weekday()) % 7
        d = ref_today + timedelta(days=delta)
        return d.isoformat(), str(d.day)
    return date_val, ''


def _to_12h_clock(hhmm: str) -> str:
    if not hhmm or ':' not in hhmm:
        return ''
    try:
        h, m = (int(x) for x in hhmm.split(':', 1))
    except ValueError:
        return ''
    h12 = h % 12 or 12
    return f'{h12}:{m:02d}'


def _to_kobus_odd_hour(hhmm: str) -> str:
    """Map HH:MM to KOBUS schedule sidebar odd-hour button ('1', '3', ..., '21')."""
    if not hhmm or ':' not in hhmm:
        return ''
    try:
        h = int(hhmm.split(':', 1)[0])
    except ValueError:
        return ''
    odd = h if h % 2 == 1 else h - 1
    return str(max(1, min(21, odd)))


def _to_hour_00(hhmm: str) -> str:
    """Map HH:MM to rounded hour label ('18:00') for T-money intercity bus time picker."""
    if not hhmm or ':' not in hhmm:
        return ''
    try:
        h = int(hhmm.split(':', 1)[0])
    except ValueError:
        return ''
    return f'{max(0, min(23, h)):02d}:00'


def _extract_bus_route(text: str, *, site_id: str = 'kobus') -> tuple[str, str]:
    aliases = _KOBUS_TERMINAL_ALIASES if site_id == 'kobus' else _TMONEY_TERMINAL_ALIASES

    def _norm(tok: str) -> str:
        base = re.sub(r'(?:고속버스터미널|버스터미널|터미널|고속버스|역|에서|으로|까지|발|행|로)+$', '', tok.strip()) or tok.strip()
        return aliases.get(base, base)

    arrow = re.search(r'([가-힣()·]{2,12}?)\s*(?:→|->)\s*([가-힣()·]{2,12}?)(?=[\s.,]|$)', text)
    if arrow:
        return _norm(arrow.group(1)), _norm(arrow.group(2))
    # Prefer explicit full-name terminals when present (e.g. '유성에서 서울 센트럴시티' -> 유성 -> 센트럴시티(서울))
    if re.search(r'센트럴시티|서울경부|동서울|대전복합|광주\(유·스퀘어\)|부산사상|남부터미널|서울남부', text):
        found_hi: list[tuple[int, str]] = []
        for st in _KNOWN_BUS_TERMINALS + ('남부터미널', '서울남부', '강남고속버스터미널'):
            for m in re.finditer(re.escape(st), text):
                found_hi.append((m.start(), st))
        found_hi.sort(key=lambda x: (x[0], -len(x[1])))
        filtered_hi: list[tuple[int, str]] = []
        for pos, st in found_hi:
            # Skip bare '서울' immediately before '센트럴시티'
            if st == '서울' and re.match(r'\s*센트럴시티', text[pos + len(st) :]):
                continue
            normed = _norm(st)
            if normed and all(normed != prev for _, prev in filtered_hi):
                filtered_hi.append((pos, normed))
        if len(filtered_hi) >= 2:
            return filtered_hi[0][1], filtered_hi[1][1]
    for from_to in re.finditer(
        r'([가-힣]{2,12}?)(?:고속버스터미널|버스터미널|터미널|역)?(?:에서|발)\s+([가-힣]{2,12}?)(?:고속버스터미널|버스터미널|터미널|역)?(?:행|으로|로|까지|가는|\s|$)',
        text,
    ):
        o, d = _norm(from_to.group(1)), _norm(from_to.group(2))
        if o and d and o != d and o not in _NON_STATION_TOKENS and d not in _NON_STATION_TOKENS:
            return o, d
    found: list[tuple[int, str]] = []
    for st in _KNOWN_BUS_TERMINALS:
        for m in re.finditer(re.escape(st), text):
            found.append((m.start(), st))
    found.sort(key=lambda x: (x[0], -len(x[1])))
    dedup: list[str] = []
    for _, st in found:
        if st not in dedup and not any(st in prev for prev in dedup):
            dedup.append(st)
    if len(dedup) >= 2:
        return _norm(dedup[0]), _norm(dedup[1])
    return '', ''


def extract_slots_from_goal(
    site_id: str,
    goal: str,
    *,
    query: str = '',
    today: date | None = None,
) -> dict[str, str]:
    """Extract only explicitly spoken slot values; unspoken fields stay empty strings."""
    ref_today = today if today is not None else datetime.now(_KST).date()
    text = f'{goal or ""} {query or ""}'.strip()
    date_m = _ISO_DATE_RE.search(text)
    kr_md = _KR_MONTH_DAY_RE.search(text)
    date_val = date_m.group(1) if date_m else (f'{int(kr_md.group(1)):02d}-{int(kr_md.group(2)):02d}' if kr_md else '')
    wd_m = _WEEKDAY_RE.search(text)
    weekday_val = f'{wd_m.group(1)}요일' if wd_m else ''
    time_val = _parse_time_24h(text)
    date_val, day_val = _resolve_spoken_date_and_day(text, date_val, weekday_val, ref_today)
    time_12h_val = _to_12h_clock(time_val)

    if site_id in ('korail', 'srt'):
        if not time_val:
            time_val = _parse_transit_time_hint(text)
            time_12h_val = _to_12h_clock(time_val)
        origin, dest = _extract_rail_route(text)
        return {
            'origin': origin,
            'destination': dest,
            'date': date_val,
            'day': day_val,
            'weekday': weekday_val,
            'time': time_val,
            'time_12h': time_12h_val,
        }
    if site_id in ('kobus', 'tmoney_bus'):
        if not time_val:
            time_val = _parse_transit_time_hint(text)
            time_12h_val = _to_12h_clock(time_val)
        origin, dest = _extract_bus_route(text, site_id=site_id)
        return {
            'origin': origin,
            'destination': dest,
            'date': date_val,
            'day': day_val,
            'weekday': weekday_val,
            'time': time_val,
            'time_12h': time_12h_val,
            'hour_odd': _to_kobus_odd_hour(time_val),
            'hour_00': _to_hour_00(time_val),
        }
    if site_id in ('naver_booking', 'catchtable', 'tabling'):
        goal_clean = clean_place_search_query(goal) if goal and goal.strip() else ''
        query_clean = clean_place_search_query(query) if query and query.strip() else ''
        venue = query_clean or goal_clean
        party_m = _PARTY_RE.search(text)
        raw_count = (party_m.group(1) or party_m.group(3)) if party_m else ''
        party_count = _KR_COUNT_MAP.get(raw_count, raw_count) if raw_count else ''
        party_val = f'{party_count}명' if party_count else ''
        return {
            'venue': venue,
            'date': date_val,
            'day': day_val,
            'weekday': weekday_val,
            'time': time_val,
            'time_12h': time_12h_val,
            'party': party_val,
        }
    return {
        'query': (query or goal or '').strip(),
    }


def render_slot_text(template: str, slots: dict[str, str]) -> str:
    """Substitute {key} placeholders with known slot values without KeyError."""
    def _rep(match: re.Match[str]) -> str:
        key = match.group(1)
        return str(slots.get(key) or '').strip()

    rendered = re.sub(r'\{([a-zA-Z0-9_]+)\}', _rep, str(template or ''))
    return ' '.join(rendered.split()).strip()


def _token_present(value: str, haystack: str) -> bool:
    if not value or not haystack:
        return False
    # Exact boundary match so '대전' does not match inside '서대전'
    pat = r'(?<![가-힣A-Za-z0-9])' + re.escape(value) + r'(?![가-힣A-Za-z0-9])'
    return bool(re.search(pat, haystack))


def screen_already_satisfies(
    trigger_hint: str,
    button_labels: list[str],
    excerpt: str,
    skip_template: str | list[str],
    slots: dict[str, str],
) -> bool:
    """Return True only when every spoken target slot value is already selected in its control."""
    templates = [skip_template] if isinstance(skip_template, str) else list(skip_template or [])
    wants = [render_slot_text(tpl, slots) for tpl in templates]
    wants = [w for w in wants if w]
    if not wants:
        return False
    trigger_prefix = trigger_hint.split(':', 1)[0].strip()
    field_boundary = re.compile(r'(?:출발역|도착역|출발지|도착지|출발일|가는날|인원|총\s*\d+명|[|\n])')
    if trigger_prefix:
        explicit_control_seen = False
        for lbl in button_labels:
            idx = lbl.find(trigger_prefix)
            if idx < 0:
                continue
            tail = lbl[idx + len(trigger_prefix) :].lstrip(' :')
            stop = field_boundary.search(tail)
            window = (tail[: stop.start()] if stop else tail).strip()
            if window and not re.fullmatch(r'선택(?:\s*달력)?', window):
                explicit_control_seen = True
            if all(_token_present(w, window) for w in wants):
                return True
        if explicit_control_seen:
            return False
        for m in re.finditer(re.escape(trigger_prefix), excerpt or ''):
            tail = (excerpt or '')[m.end() : m.end() + 40].lstrip(' :')
            stop = field_boundary.search(tail)
            window = tail[: stop.start()] if stop else tail
            if all(_token_present(w, window) for w in wants):
                return True
    return False
