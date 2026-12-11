"""AI-First tool orchestration prompt builder, action allowlist validator, and response parser."""
from __future__ import annotations

import json
import re

from free_chat import contains_sensitive_text
from harness_constitution import CONSTITUTION_COMPACT_LINE, CONSTITUTION_CLAUSES, get_work_style_spec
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
    'kakao_map',
    'kakao_booking',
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
    'ai_mcp_hub',
    'mcp_approval',
    'ceo_delegate',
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
    'tab': 24,
    'preset': 32,
    'call_id': 48,
    'summary': 160,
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
    'ktx': 'korail',
    '기차': 'korail',
    '기차표': 'korail',
    '열차': 'korail',
    '고속열차': 'korail',
    '무궁화호': 'korail',
    '새마을호': 'korail',
    'itx': 'korail',
    'srt': 'srt',
    '에스알티': 'srt',
    '에스알티좌석': 'srt',
    '수서고속열차': 'srt',
    '고속버스': 'kobus',
    '우등버스': 'kobus',
    '프리미엄버스': 'kobus',
    '고속버스터미널': 'kobus',
    '버스터미널': 'kobus',
    '코버스': 'kobus',
    'kobus': 'kobus',
    '식당예약': 'catchtable',
    '파인다이닝': 'catchtable',
    '오마카세': 'catchtable',
    '미용실': 'naver_booking',
    '헤어샵': 'naver_booking',
    '병원': 'naver_booking',
    '치과': 'naver_booking',
    '피부과': 'naver_booking',
    '한의원': 'naver_booking',
    '네일': 'naver_booking',
    '네일샵': 'naver_booking',
    '숙소': 'naver_booking',
    '호텔': 'naver_booking',
    '펜션': 'naver_booking',
    '리조트': 'naver_booking',
    '최저가': 'naver_shopping',
    '시외버스': 'tmoney_bus',
    '시외버스터미널': 'tmoney_bus',
    '티머니': 'tmoney_bus',
    '티머니고': 'tmoney_bus',
    '티머니go': 'tmoney_bus',
    '쿠팡': 'coupang',
    '쿠팡로켓': 'coupang',
    '로켓배송': 'coupang',
    '11번가': '11st',
    '십일번가': '11st',
    '11st': '11st',
    '지마켓': 'gmarket',
    'g마켓': 'gmarket',
    'gmarket': 'gmarket',
    '컬리': 'kurly',
    '마켓컬리': 'kurly',
    '뷰티컬리': 'kurly',
    '다이소': 'daisomall',
    '다이소몰': 'daisomall',
    '올리브영': 'oliveyoung',
    '올영': 'oliveyoung',
    '무신사': 'musinsa',
    '무신사스토어': 'musinsa',
    '오늘의집': 'ohouse',
    'cgv': 'cgv',
    '씨지브이': 'cgv',
    '영화관': 'cgv',
    'yes24': 'yes24_ticket',
    '예스24': 'yes24_ticket',
    '예스24티켓': 'yes24_ticket',
    '인터파크': 'interpark_ticket',
    '인터파크티켓': 'interpark_ticket',
    '놀티켓': 'interpark_ticket',
    '정부24': 'gov24',
    '민원24': 'gov24',
    '서울시예약': 'yeyak_seoul',
    '서울시': 'yeyak_seoul',
    '테이블링': 'tabling',
    '카카오맵': 'kakao_map',
    '카카오지도': 'kakao_map',
    '카카오예약': 'kakao_booking',
    '카카오예약하기': 'kakao_booking',
}


_HOMOGRAPH_COMMERCE_PATTERNS = (
    r'(?<![가-힣])당근(?:(?:\s*(?:마켓|페이|알바|앱|어플|채팅|에서|으로\s*(?:사|팔|거|보)|로\s*(?:사|팔|올|거|보)|에다|에\s*(?:올|사|팔)))|'
    r'(?:\s+\S+){0,3}\s*(?:직거래|중고|네고|끌올|나눔|매너온도)|[·,/]\s*(?:번개장터|중고나라))|'
    r'(?:번개장터|중고나라)\s*[·,/]\s*당근|'
    r'(?<![a-z0-9])kream(?![a-z0-9])|'
    r'(?<![가-힣])크림(?!\s*(?:파스타|치즈|케이크|빵|스프|우동|리조또|소스|라떼))'
    r'(?:(?:\s*(?:앱|어플|에서|으로\s*(?:사|팔|시|주|결|보)|일반배송|빠른배송|보관판매|일반판매))|'
    r'(?:\s+\S+){0,4}\s*(?:검수|체결|입찰|리셀|드로우|시세|발매|보관판매|일반판매))|'
    r'알리\s*익스프레스|(?<![a-z0-9])aliexpress(?![a-z0-9])|'
    r'(?<![가-힣])알리(?!오|고|려|는|지|자|기|면|니|던|셨|시|다|바바|샤)'
    r'(?:(?:\s*(?:에서|으로\s*(?:사|시|주|결|직|배)|로\s*(?:사|시|주|결|직|배)|직구|천원마트|초이스|주문|배송|결제|장바구니|쿠폰|할인|특가|세일|앱|어플|쇼핑|케이블))|'
    r'(?:\s+\S+){0,3}\s*(?:직구|천원마트|초이스|장바구니|쿠폰|특가))|'
    r'(?:테무|아마존|직구)\s*(?:랑|이랑|하고|와|과|[·,/])\s*알리(?!오)|'
    r'(?<![가-힣])알리(?!오)\s*(?:랑|이랑|하고|와|과|[·,/])\s*(?:테무|아마존)|'
    r'(?<![a-z0-9])temu(?![a-z0-9])|'
    r'(?<![가-힣])테무(?!진)(?:(?:\s*(?:에서|으로\s*(?:사|시|주|결|직|배)|로\s*(?:사|시|주|결|직|배)|직구|쇼핑|주문|배송|결제|장바구니|쿠폰|할인|특가|세일|앱|어플|알리))|'
    r'(?:\s+\S+){0,3}\s*(?:직구|장바구니|쿠폰|특가)|(?=[·,/]|\s*$))|'
    r'(?<![가-힣])옥션(?:(?:\s*(?:에서|으로\s*(?:사|시|주|결|배)|로\s*(?:사|시|주|결|배)|장바구니|주문|결제|배송|쿠폰|할인|특가|세일|최저가|앱|어플|지마켓|g마켓|11번가))|'
    r'(?:\s+\S+){0,3}\s*(?:장바구니|최저가|특가)|(?=[·,/]|\s*$))|'
    r'(?:지마켓|g마켓|11번가)\s*(?:이랑|랑|하고|과|와|[·,/])\s*옥션|'
    r'(?<![a-z0-9])amazon(?![a-z0-9])|'
    r'(?<![가-힣])아마존(?:(?:\s*(?:에서|으로\s*(?:사|시|주|결|직|배)|로\s*(?:사|시|주|결|직|배)|직구|프라임|재팬|장바구니|주문|결제|배송|쿠폰|할인|특가|세일|최저가|앱|어플))|'
    r'(?:\s+\S+){0,3}\s*(?:직구|프라임|장바구니)|(?=[·,/]|\s*$))'
)

_COSMETIC_NON_GROCERY_RE = re.compile(
    r'수분\s*크림|선\s*크림|핸드\s*크림|아이\s*크림|클렌징\s*(?:크림|오일|폼|워터)|'
    r'나이트\s*크림|비비\s*크림|톤업\s*크림|립밤|틴트|파운데이션|쿠션\s*팩트|마스카라|앰플|세럼|토너\s*패드',
    re.IGNORECASE,
)

_FOOD_GROCERY_STAPLE_RE = re.compile(
    r'(?:우유|계란|달걀|두부|콩나물|삼겹살|소고기|돼지고기|닭가슴살|식빵|베이글|양파|대파|감자|'
    r'당근(?=\s*(?:이랑|랑|하고|과|와|으로\s*(?:주스|요리|만들)|\d|한\s*봉))|'
    r'생크림|크림치즈|아이스크림|딸기|사과|바나나|생수|쌀|라면|두유)'
    r'(?!\s*(?:향\s*)?(?:립밤|선\s*크림|수분\s*크림|핸드\s*크림|아이\s*크림|클렌징|틴트|세럼|앰플|토너|팩|마스크\s*팩|로션))',
    re.IGNORECASE,
)

_UNSUPPORTED_OTA_OR_DELIVERY_RE = re.compile(
    r'쿠팡\s*이츠|배달의\s*민족|(?<![가-힣])배민|요기요|땡겨요|'
    r'야놀자|여기어때|아고다|트립닷컴|에어비앤비|스카이스캐너',
    re.IGNORECASE,
)

_UNSUPPORTED_COMMERCE_RE = re.compile(
    rf'{_HOMOGRAPH_COMMERCE_PATTERNS}|'
    r'번개장터|중고나라|아이허브|(?<![a-z0-9])iherb(?![a-z0-9])|'
    r'롯데\s*하이마트|하이마트|애플\s*스토어|삼성\s*닷컴|엘지전자|'
    r'(?<![가-힣])이케아|(?<![a-z0-9])ikea(?![a-z0-9])|지그재그|에이블리|'
    r'(?<![a-z0-9])29cm(?![a-z0-9])|(?<![a-z0-9])ssg(?![a-z0-9])|쓱닷컴|'
    rf'전자랜드|롯데온|트레이더스|{_UNSUPPORTED_OTA_OR_DELIVERY_RE.pattern}',
    re.IGNORECASE,
)

_NON_GROCERY_STORE_RE = re.compile(
    rf'{_UNSUPPORTED_COMMERCE_RE.pattern}|'
    r'오늘의\s*집|무신사|올리브영|올영|다이소|11번가|십일번가|'
    r'지마켓|g마켓|(?<![a-z0-9])gmarket(?![a-z0-9])|'
    r'교보문고|예스24|(?<![a-z0-9])yes24(?![a-z0-9])|인터파크',
    re.IGNORECASE,
)

_PLACE_BOOKING_SITES = frozenset({
    'catchtable',
    'naver_booking',
    'tabling',
    'kakao_booking',
})

_NAMED_SHOPPING_SITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r'올리브영|올영', re.IGNORECASE), 'oliveyoung'),
    (re.compile(r'무신사', re.IGNORECASE), 'musinsa'),
    (re.compile(r'오늘의\s*집', re.IGNORECASE), 'ohouse'),
    (re.compile(r'다이소', re.IGNORECASE), 'daisomall'),
    (re.compile(r'11번가|십일번가|\b11st\b', re.IGNORECASE), '11st'),
    (re.compile(r'지마켓|g마켓|\bgmarket\b', re.IGNORECASE), 'gmarket'),
    (re.compile(r'마켓\s*컬리|뷰티\s*컬리|컬리', re.IGNORECASE), 'kurly'),
    (re.compile(r'쿠팡(?!\s*이츠)', re.IGNORECASE), 'coupang'),
    (re.compile(r'네이버\s*쇼핑|스마트\s*스토어', re.IGNORECASE), 'naver_shopping'),
)

_PARTY_COUNT_TOKEN = r'(?:[0-9]+\s*(?:명|인)|(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:명|분))'
_ACTIVE_RESERVATION_ACTION_RE = re.compile(
    r'예약(?!했|한\s*거|취소)|웨이팅|원격\s*줄\s*서|줄\s*서기|빈\s*자리',
    re.IGNORECASE,
)
_EXPLICIT_DINING_OR_SALON_TARGET_RE = re.compile(
    r'캐치테이블|테이블링|네이버\s*예약|네이버\s*플레이스|카카오\s*예약|헤이유미|heyyumi|'
    r'식당|맛집|레스토랑|오마카세|파인다이닝|다이닝|이자카야|고깃집|횟집|파스타집|초밥집|스시집|'
    r'(?<![가-힣])(?<!네이버\s)(?<!다음\s)카페(?!인)|베이커리|디저트\s*샵|미용실|헤어샵|바버샵|네일샵|'
    r'(?:(?:병원|치과|피부과|한의원|안과|의원|정형외과|내과|소아과)(?!\s*(?:갔다|다녀|비(?![가-힣]))))|'
    rf'(?:{_PARTY_COUNT_TOKEN}.*(?:저녁|점심|식사|자리))|(?:(?:저녁|점심|식사|자리).*{_PARTY_COUNT_TOKEN})',
    re.IGNORECASE,
)

_STRONG_PLACE_BOOKING_RE = re.compile(
    r'캐치테이블|테이블링|네이버\s*예약|네이버\s*플레이스|카카오\s*예약|헤이유미|heyyumi|'
    r'식당|맛집|레스토랑|오마카세|파인다이닝|다이닝|이자카야|고깃집|횟집|파스타집|초밥집|스시집|'
    r'미용실|헤어샵|바버샵|네일샵|'
    r'(?:(?:병원|치과|피부과|한의원|안과|의원|정형외과|내과|소아과|검진)(?!\s*(?:갔다|다녀|비(?![가-힣]))))|'
    r'(?:(?:(?<![가-힣])(?<!네이버\s)(?<!다음\s)카페(?!인)|베이커리).*(?:예약|접수|웨이팅|줄\s*서|플레이스|빈\s*자리))|'
    r'(?:(?:예약|접수|웨이팅|줄\s*서|플레이스|빈\s*자리).*(?:(?<![가-힣])(?<!네이버\s)(?<!다음\s)카페(?!인)|베이커리))|'
    r'펜션|풀빌라|리조트|게스트하우스|캠핑장|글램핑|원데이\s*클래스|사진관|'
    r'방문\s*예약|웨이팅|원격\s*줄\s*서|빈\s*자리|'
    rf'(?:{_PARTY_COUNT_TOKEN}.*(?:저녁|점심|예약|자리))|(?:(?:예약|자리).*{_PARTY_COUNT_TOKEN})',
    re.IGNORECASE,
)

_AMBIGUOUS_PLACE_OR_PRODUCT_RE = re.compile(
    r'브런치|파스타|초밥|스시|네일|숙소|호텔|공방|스튜디오',
    re.IGNORECASE,
)

_RETAIL_OVERRIDE_RE = re.compile(
    r'로켓\s*배송|새벽\s*배송|한\s*박스|장바구니|최저가|가격\s*비교|재구매|택배|반품|교환|'
    r'재고|세일|소스|스티커|밀키트|면\s*한|시켜야|시키려|사야|살까|사려|사고\s*싶',
    re.IGNORECASE,
)

_NON_PLACE_BOOKING_RE = re.compile(
    r'배달|배달팁|예약\s*주문|야식|편의점|택배|반품|교환|환불|송금|이체|더치페이|정산|'
    r'공공서비스|테니스장|키즈카페|공모전|데이콘|항공|비행기|렌터카|시내버스|지하철|'
    r'매장\s*픽업|스마트\s*픽|매직\s*픽업|수리|배터리|애플케어|'
    r'예외\s*취소|무료\s*취소|위약금|고객\s*센터|'
    # A booking already made, being moved or asked about (T11-11): not a new booking to open.
    r'수수료|예약\s*변경|(?:미루|미뤄|옮기|옮겨|당기|당겨)(?:려면|면|도\s*(?:돼|되))|'
    r'예약(?:창|은|도)?\s*(?:말고|보류|나중에)|잡지\s*말고|미리\s*승인',
    re.IGNORECASE,
)

# Terms of a booking that people mention on the way to asking for it ("no refund is fine, just book it").
_BOOKING_TERMS_TOPIC_RE = re.compile(r'환불|예외\s*취소|무료\s*취소|위약금|고객\s*센터|(?:변경|취소)?\s*수수료', re.IGNORECASE)
_BOOKING_REQUEST_RE = re.compile(
    r'예약(?:좀|만|도|으로|\s)*(?:(?:해|잡아|걸어|넣어)\s*(?:줘|주세요|주라|줄래|줘요)|부탁|하고\s*싶|할래|할게)|웨이팅\s*걸어\s*(?:줘|주)|자리\s*(?:좀\s*)?잡아\s*(?:줘|주)',
    re.IGNORECASE,
)


def _vetoes_place_booking(prompt: str) -> bool:
    """True when the sentence is about something other than booking a place.

    A sentence that asks to book a named kind of place ("...예약해줘") keeps its booking even if it mentions
    refund or cancel terms in passing. A question about a booking already made ("예약해뒀는데 위약금...") does
    not ask, so the terms still veto it. Every other veto word (delivery, flights, "not now") always counts.
    """
    if not _NON_PLACE_BOOKING_RE.search(prompt):
        return False
    if _BOOKING_REQUEST_RE.search(prompt) and _EXPLICIT_DINING_OR_SALON_TARGET_RE.search(prompt):
        return bool(_NON_PLACE_BOOKING_RE.search(_BOOKING_TERMS_TOPIC_RE.sub(' ', prompt)))
    return True


# Backwards-compatible alias kept for callers/tests inspecting combined place vocabulary.
_PLACE_BOOKING_TEXT_RE = re.compile(
    f'{_STRONG_PLACE_BOOKING_RE.pattern}|{_AMBIGUOUS_PLACE_OR_PRODUCT_RE.pattern}',
    re.IGNORECASE,
)

_GOODS_SHOPPING_TEXT_RE = re.compile(
    r'시켜야|시키려|사야|살까|사려|사고\s*싶|사줘|사줄|구매|주문|재구매|재고|세일|'
    r'최저가|가격\s*비교|장바구니|새벽\s*배송|로켓\s*배송|한\s*박스',
    re.IGNORECASE,
)

_TRANSIT_INQUIRY_RE = re.compile(
    r'교통편|기차|열차|승차권|코레일|\bktx\b|\bsrt\b|고속버스|시외버스|코버스',
    re.IGNORECASE,
)


def _has_explicit_place_reservation(prompt: str) -> bool:
    if _vetoes_place_booking(prompt) or _UNSUPPORTED_OTA_OR_DELIVERY_RE.search(prompt):
        return False
    if re.search(r'장바구니|로켓\s*배송|새벽\s*배송|택배|재구매', prompt):
        return False
    return bool(
        _EXPLICIT_DINING_OR_SALON_TARGET_RE.search(prompt)
        and _ACTIVE_RESERVATION_ACTION_RE.search(prompt)
    )


def _has_place_booking_intent(prompt: str, *, history: list[dict] | None = None) -> bool:
    if _vetoes_place_booking(prompt):
        return False
    if _has_explicit_place_reservation(prompt):
        return True
    if _UNSUPPORTED_COMMERCE_RE.search(prompt):
        return False
    has_named_shop = any(pattern.search(prompt) for pattern, _ in _NAMED_SHOPPING_SITES)
    if _STRONG_PLACE_BOOKING_RE.search(prompt):
        return not has_named_shop or bool(re.search(r'식당|맛집|미용실|병원|예약', prompt) and not _RETAIL_OVERRIDE_RE.search(prompt))
    if _AMBIGUOUS_PLACE_OR_PRODUCT_RE.search(prompt):
        if has_named_shop or _RETAIL_OVERRIDE_RE.search(prompt):
            return bool(re.search(r'방문\s*예약|웨이팅|원격\s*줄\s*서|빈\s*자리', prompt))
        return True
    if history and not has_named_shop and not _TRANSIT_INQUIRY_RE.search(prompt) and not _GOODS_SHOPPING_TEXT_RE.search(prompt):
        if any(
            isinstance(turn, dict) and _STRONG_PLACE_BOOKING_RE.search(str(turn.get('text') or ''))
            for turn in history[-4:]
        ):
            return True
    return False


_COMPARE_SHOPS_RE = re.compile(r'네이버\s*쇼핑|스마트\s*스토어|가격\s*비교|최저가|비교', re.IGNORECASE)


def _shopping_site_for_prompt(prompt: str) -> tuple[bool, str | None]:
    has_place = _has_place_booking_intent(prompt)
    for pattern, site_id in _NAMED_SHOPPING_SITES:
        if pattern.search(prompt) and not has_place:
            return True, site_id
    if _UNSUPPORTED_COMMERCE_RE.search(prompt) and not has_place:
        return True, None
    if (
        not has_place
        and not _TRANSIT_INQUIRY_RE.search(prompt)
        and not _NON_PLACE_BOOKING_RE.search(prompt)
        and _GOODS_SHOPPING_TEXT_RE.search(prompt)
    ):
        return True, 'naver_shopping'
    return False, None


def _resolve_web_session_site(
    current_site: str | None,
    prompt: str | None,
    *,
    history: list[dict] | None = None,
) -> str | None:
    if not isinstance(prompt, str) or not prompt.strip():
        return current_site
    is_shop, shop_site = _shopping_site_for_prompt(prompt)
    has_place = _has_place_booking_intent(prompt, history=history)
    if current_site is None:
        if is_shop:
            return shop_site
        if '캐치테이블' in prompt and has_place:
            return 'catchtable'
        if '테이블링' in prompt and has_place:
            return 'tabling'
        if has_place:
            return 'naver_booking'
        return None
    if current_site == 'naver_shopping' and not has_place:
        # The owner named one store ("올리브영 ... 재고 봐줘"): open that store, not the price-comparison
        # hub a model picked (L2-07). Asking to compare keeps the hub.
        named = {site_id for pattern, site_id in _NAMED_SHOPPING_SITES if pattern.search(prompt)} - {'naver_shopping'}
        if len(named) == 1 and not _COMPARE_SHOPS_RE.search(prompt):
            return named.pop()
        return current_site
    if current_site in _PLACE_BOOKING_SITES:
        if not has_place:
            return shop_site if is_shop else None
        if '캐치테이블' in prompt and '네이버' not in prompt and '테이블링' not in prompt and '카카오' not in prompt:
            return 'catchtable'
        if '테이블링' in prompt and '네이버' not in prompt and '캐치테이블' not in prompt and '카카오' not in prompt:
            return 'tabling'
        if re.search(r'네이버\s*(?:예약|플레이스)', prompt) and '캐치테이블' not in prompt and '테이블링' not in prompt:
            return 'naver_booking'
    return current_site


def _clean_field(value, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = ' '.join(value.split()).strip()
    if not cleaned or len(cleaned) > limit or not cleaned.isprintable():
        return None
    if contains_sensitive_text(cleaned):
        return None
    return cleaned


def validate_agent_action(
    raw,
    *,
    extra_sites: dict | None = None,
    prompt: str | None = None,
    history: list[dict] | None = None,
) -> dict | None:
    """Validate and sanitize a model-proposed structured action against strict allowlists."""
    if not isinstance(raw, dict):
        return None
    tool = raw.get('tool')
    if not isinstance(tool, str) or tool not in ALLOWED_TOOLS:
        return None
    if tool == 'grocery' and isinstance(prompt, str):
        if _NON_GROCERY_STORE_RE.search(prompt):
            return None
        if _COSMETIC_NON_GROCERY_RE.search(prompt) and not _FOOD_GROCERY_STAPLE_RE.search(prompt):
            return None

    allowed_sites = set(ALLOWED_SITES)
    if isinstance(extra_sites, dict):
        allowed_sites.update(str(k).lower() for k in extra_sites if isinstance(k, str) and k.startswith('custom_'))

    nested = None
    for sub_key in ('params', 'args', 'arguments'):
        cand = raw.get(sub_key)
        if isinstance(cand, dict):
            nested = cand
            break
    source = {**nested, **raw} if nested else raw

    if tool in ('dining_heyyumi', 'dining_catchtable') and isinstance(prompt, str) and prompt.strip():
        if not _has_place_booking_intent(prompt, history=history):
            return None

    action: dict[str, object] = {'tool': tool}
    for key, limit in _STRING_FIELDS.items():
        if key not in source or source[key] is None:
            continue
        cleaned = _clean_field(source[key], limit)
        if cleaned is None:
            continue
        if key == 'site':
            normalized = _SITE_ALIASES.get(cleaned.replace(' ', '').lower(), cleaned.lower())
            if normalized in allowed_sites:
                action['site'] = normalized
        else:
            action[key] = cleaned

    party = source.get('party')
    if type(party) is int and 1 <= party <= 20:
        action['party'] = party
    elif isinstance(party, str):
        p_clean = party.strip()
        if p_clean.isascii() and p_clean.isdecimal():
            num = int(p_clean)
            if 1 <= num <= 20:
                action['party'] = num

    if tool == 'web_session':
        if 'site' not in action:
            raw_site = source.get('site')
            if isinstance(raw_site, str) and raw_site.strip():
                return None
        resolved_site = _resolve_web_session_site(
            action.get('site') if isinstance(action.get('site'), str) else None,
            prompt,
            history=history,
        )
        if not resolved_site or resolved_site not in allowed_sites:
            return None
        action['site'] = resolved_site
    elif tool == 'watch_create' and action.get('site') in _PLACE_BOOKING_SITES:
        resolved_watch = _resolve_web_session_site(
            action.get('site') if isinstance(action.get('site'), str) else None,
            prompt,
            history=history,
        )
        if not resolved_watch or resolved_watch not in _PLACE_BOOKING_SITES:
            return None
        action['site'] = resolved_watch
    return action


def build_agent_instructions(
    readiness_items: list[dict] | None = None,
    *,
    prefs: dict | None = None,
    next_bus: dict | None = None,
    recent_facts: list[str] | None = None,
    extra_sites: dict | None = None,
    implicit_context: dict | None = None,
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
            prefs_lines.append(f'- 기본 식당 인원: {prefs["dining_party"]}명 (사용자가 인원을 말하지 않았으면 action에 넣지 않음)')
        if prefs.get('preferred_areas'):
            prefs_lines.append(f'- 선호 지역: {", ".join(str(a) for a in prefs["preferred_areas"])} (사용자가 지역을 말하지 않았으면 action에 넣지 않음)')
        if prefs.get('rail_origin'):
            prefs_lines.append(f'- 기본 열차 출발역: {prefs["rail_origin"]}')
    prefs_block = '\n'.join(prefs_lines) if prefs_lines else '- 단골 버스: 강릉 → 서울 금요일 18:00 (kobus)'

    memory_lines = [f'- {fact}' for fact in (recent_facts or []) if isinstance(fact, str) and fact.strip()]
    memory_block = '\n'.join(memory_lines) if memory_lines else '- 최근 저장된 작업 기억 없음'

    assistant_name = str((prefs or {}).get('assistant_name') or '포비').strip()[:16] or '포비'
    style_spec = get_work_style_spec((prefs or {}).get('work_style'))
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
    constitution_block = '\n'.join(f"- {c['title']}: {c['rule']}" for c in CONSTITUTION_CLAUSES)
    implicit_block = ''
    if isinstance(implicit_context, dict) and implicit_context.get('compact_hint'):
        implicit_block = f"\n[한국어 맥락·눈치 추론]\n- {implicit_context['compact_hint']}\n"

    return (
        f'당신은 소유자의 개인 비서 "{assistant_name}"입니다. {tone_line}\n'
        f"{style_spec['prompt_directive']}\n"
        '사용자의 맥 스튜디오에 실제로 연결된 기능·단골 설정·최근 기억을 읽고, 일반 대화·질문 정리·포비 도구 선택을 수행합니다.\n\n'
        '[행동 헌법]\n'
        f'{constitution_block}\n\n'
        '[중요 원칙]\n'
        '1. 결코 외부 결제, 예약 확정, 제출, 전화, 타 앱(캐치테이블/코레일+/티머니GO 등) iOS 화면 직접 터치를 "이미 완료했다"고 말하지 마세요.\n'
        '2. iPhone 보안 정책상 아이폰 안의 다른 앱 버튼을 대신 누를 수는 없지만, 맥의 격리된 전용 Chrome 프로필(`web_session`)이나 헤이유미 실시간 좌석 API(`dining_heyyumi`), 단골 고속버스(`bus_booking`), 백그라운드 감시(`watch_create`), 코레일+ 조건 복사 열기(`rail_korail`)로 도울 수 있음을 정직하게 안내하세요.\n'
        '3. 사용자가 "단골 버스", "금요일 강릉 서울 버스" 등을 말하면 [소유자 단골 설정]의 값을 즉시 사용해 action을 제안하고 같은 조건을 다시 묻지 마세요. 날짜·인원 등 핵심 조건이 전혀 없을 때만 1~2문장으로 되물으세요.\n'
        '4. 개인정보·비밀번호·카드번호 입력이나 결제·CAPTCHA는 항상 사용자가 맥/폰에서 직접 확인·승인해야 합니다.\n'
        '5. "grocery"(우리 집 장보기)는 식재료·생필품(쿠팡·컬리·네이버 장보기) 전용입니다. 하이마트·무신사·오늘의집·올리브영·다이소 등 다른 쇼핑몰이나 휴대폰 타 앱 장바구니·결제 요청에는 절대 "grocery"를 제안하지 말고, iOS 타 앱 자동 조작 및 자동 결제는 불가(Zero-Bypass)함을 명확히 안내하세요.\n'
        '6. action의 query·goal·date·time·party에는 사용자가 이번 대화에서 직접 말한 조건만 넣으세요. 말하지 않은 인원·날짜·시각·지역은 지어내거나 기본값·오늘 날짜로 채우지 말고 비워 두세요. [소유자 단골 설정]의 기본 식당 인원·선호 지역은 사용자가 "평소대로", "늘 가던 데"처럼 단골 값을 가리킬 때만 쓰고, 꼭 필요한 조건이 빠졌으면 answer에서 한 번만 물어보세요. (단골 버스는 3번 원칙을 따릅니다.)\n'
        '7. 미용실·네일·병원·숙소·카페처럼 식당이 아닌 곳 예약은 web_session site=naver_booking으로 보내고, catchtable이나 dining_* 도구는 식당 예약에만 쓰세요.\n\n'
        '[소유자 단골 설정 (USER_PREFS)]\n'
        f'{prefs_block}\n\n'
        '[최근 작업 기억 요약]\n'
        f'{memory_block}\n\n'
        '[현재 맥 서비스 준비 상태]\n'
        f'{readiness_block}\n{implicit_block}\n'
        '[사용 가능한 action.tool 화이트리스트]\n'
        '- "bus_booking": 고속·시외버스 예매/단골 강릉→서울 금요일 18:00 버스 준비 (site: kobus|tmoney_bus, origin, destination, date, weekday, time, party, goal)\n'
        '- "watch_create": 버스 배차·식당·공연·쇼핑몰 백그라운드 감시 등록 (site, origin, destination, date, time, goal)\n'
        f'- "web_session": 맥 격리 Chrome 웹 에이전트 열기 (site: catchtable|naver_booking|naver_shopping|naver_search|kakao_booking|kakao_map|korail|srt|kobus|tmoney_bus|coupang|11st|gmarket|kurly|daisomall|oliveyoung|musinsa|ohouse|cgv|yes24_ticket|interpark_ticket|gov24|yeyak_seoul|tabling{custom_note}, optional query, goal) · 미용실/네일/병원/숙소 예약은 naver_booking, 여러 쇼핑몰 가격비교는 naver_shopping, 일반 한국 정보/후기 검색은 naver_search를 선택하세요.\n'
        '- "mini_app": 대화형 오프라인 선언형 미니앱 생성·열기 (체크리스트, N빵 계산기, 결정 도우미, 일정 연동 보드 등; optional prompt)\n'
        '- "dining_heyyumi": 헤이유미 실시간 빈자리·예약 (optional query/venue, party)\n'
        '- "dining_catchtable": 캐치테이블 조건 복사·앱 열기 및 식당 기록 (optional venue, party, date, time)\n'
        '- "rail_korail": 코레일+ 조건 복사·열기 (optional origin, destination, date, time, party)\n'
        '- "grocery": 우리 집 장보기 쿠팡·컬리·네이버 비교\n'
        '- "events": 서울시 행사·공모전 예약/응모 카드 열기\n'
        '- "dacon": 데이콘 파일·코드 제출\n'
        '- "product_search": 맥 웹·안드로이드 최저가 상품 검색 (optional query)\n'
        '- "ceo_delegate": 복합 요청 병렬 실행 또는 자기 전 야간 예약 보드 열기\n'
        '- "readiness": 맥 서비스 준비 상태 확인\n\n'
        '[응답 형식]\n'
        '반드시 아래 JSON 객체 하나만 출력하세요 (설명 추가 금지):\n'
        '{"answer": "<사용자에게 보여줄 자연스러운 한국어 답변>", "action": {"tool": "<도구명>", ...} | null}'
    )


# Fields the model may not set by itself: they belong to the server-made MCP approval card.
_SERVER_ONLY_ACTION_FIELDS = frozenset({'call_id', 'summary'})


def build_agent_reply_schema(extra_sites: dict | None = None) -> dict:
    """JSON schema of an agent reply, for servers that can decode to a schema (Ollama).

    The tool and site are offered as closed lists, so a model cannot invent a name the validator would only drop.
    """
    sites = set(ALLOWED_SITES)
    if isinstance(extra_sites, dict):
        sites.update(str(k).lower() for k in extra_sites if isinstance(k, str) and k.startswith('custom_'))
    props: dict[str, dict] = {
        'tool': {'type': 'string', 'enum': sorted(ALLOWED_TOOLS - {'mcp_approval'})},
        'site': {'type': 'string', 'enum': sorted(sites)},
        'party': {'type': 'integer'},
    }
    for key in _STRING_FIELDS:
        if key != 'site' and key not in _SERVER_ONLY_ACTION_FIELDS:
            props[key] = {'type': 'string'}
    return {
        'type': 'object',
        'properties': {
            'answer': {'type': 'string'},
            'action': {'anyOf': [{'type': 'null'}, {'type': 'object', 'properties': props, 'required': ['tool']}]},
        },
        'required': ['answer', 'action'],
    }


_BROKEN_REPLY_HEAD_RE = re.compile(r'\{\s*"answer"\s*:\s*"')
_BROKEN_REPLY_ACTION_RE = re.compile(r'\s*:\s*(?P<action>null|\{.*\})\s*\}\s*$', re.DOTALL)


def _salvage_broken_reply(text: str) -> dict | None:
    """Read a reply that has the agent shape but is not valid JSON (the model left quotes or line breaks unescaped).

    The text is cut at its last "action" key instead of matched with one pattern, so a long reply stays cheap to read.
    """
    head = _BROKEN_REPLY_HEAD_RE.search(text)
    cut = text.rfind('"action"')
    if head is None or cut < head.end():
        return None
    before = text[head.end():cut].rstrip()
    if not before.endswith(','):
        return None
    before = before[:-1].rstrip()
    tail = _BROKEN_REPLY_ACTION_RE.match(text, cut + len('"action"'))
    if not before.endswith('"') or tail is None:
        return None
    body = re.sub(r'(?<!\\)"', r'\\"', before[:-1])
    try:
        answer = json.loads(f'"{body}"', strict=False)
    except ValueError:
        return None
    try:
        action = json.loads(tail.group('action'))
    except ValueError:
        action = None
    return {'answer': answer, 'action': action if isinstance(action, dict) else None}


def parse_agent_response(
    raw_text: str,
    *,
    extra_sites: dict | None = None,
    prompt: str | None = None,
    history: list[dict] | None = None,
) -> dict:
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

    if parsed is None:
        parsed = _salvage_broken_reply(candidate)

    if isinstance(parsed, dict) and isinstance(parsed.get('answer'), str) and parsed['answer'].strip():
        return {
            'answer': parsed['answer'].strip(),
            'action': validate_agent_action(
                parsed.get('action'),
                extra_sites=extra_sites,
                prompt=prompt,
                history=history,
            ),
        }

    return {'answer': stripped, 'action': None}


def build_compact_agent_instructions(
    *,
    prefs: dict | None = None,
    next_bus: dict | None = None,
    recent_facts: list[str] | None = None,
    extra_sites: dict | None = None,
    mcp_tools: list[dict] | None = None,
    implicit_context: dict | None = None,
) -> str:
    """Build token-frugal agent instructions (<900 tokens) for free-tier APIs (Groq/Gemini/OpenRouter) and local Gemma."""
    assistant_name = str((prefs or {}).get('assistant_name') or '포비').strip()[:16] or '포비'
    style_spec = get_work_style_spec((prefs or {}).get('work_style'))
    tone = (prefs or {}).get('assistant_tone')
    tone_hint = '친근한 반말' if tone == 'friendly' else '명확한 존댓말'
    bus = next_bus if isinstance(next_bus, dict) else (prefs or {}).get('favorite_bus')
    bus_txt = ''
    if isinstance(bus, dict):
        bus_txt = f"{bus.get('origin', '강릉')}→{bus.get('destination', '서울')} {bus.get('weekday', '금요일')} {bus.get('time', '18:00')}"
    facts_txt = ' / '.join(str(f)[:50] for f in (recent_facts or [])[:2]) or '없음'
    implicit_line = ''
    if isinstance(implicit_context, dict) and implicit_context.get('matched') and implicit_context.get('compact_hint'):
        implicit_line = f" | 눈치맥락: {str(implicit_context['compact_hint'])[:90]}"

    custom_ids = ''
    if isinstance(extra_sites, dict) and extra_sites:
        custom_ids = ' | ' + ' | '.join(list(extra_sites)[:6])

    mcp_lines = ''
    if mcp_tools:
        compact_tools = []
        for t in mcp_tools[:3]:
            if not isinstance(t, dict):
                continue
            sid = str(t.get('server_id') or '')[:24]
            name = str(t.get('name') or '')[:32]
            desc = str(t.get('description') or '')[:50]
            rw = 'R' if t.get('read_only', True) else 'W'
            if sid and name:
                compact_tools.append(f'  * {sid}.{name} [{rw}]: {desc}')
        if compact_tools:
            mcp_lines = '\n[연결된 MCP 도구 (필요 시 tool_call로 호출)]\n' + '\n'.join(compact_tools)

    return (
        f'당신은 소유자 개인 비서 "{assistant_name}"({tone_hint} · {style_spec["compact_directive"]})입니다.\n'
        f'{CONSTITUTION_COMPACT_LINE}\n'
        f'단골버스: {bus_txt or "없음"} | 최근기억: {facts_txt}{implicit_line}\n'
        '[action 고르기] 맡긴 일을 실제로 시작할 수 있을 때만 action을 붙인다. '
        '질문·상담·비교·의견·잡담, 그리고 아래 목록에 없는 앱(배달앱·숙박앱·가전 매장 앱 등) 안의 일은 action=null로 답만 한다.\n'
        '도구(action.tool):\n'
        '- grocery: 우리 집 장보기. 식재료·생필품을 담기·새벽배송 주문·장보기 기록 보기\n'
        '- bus_booking: 고속·시외버스 예매(site=kobus|tmoney_bus)\n'
        '- rail_korail: KTX·코레일 열차 조회·예매 (SRT는 web_session site=srt)\n'
        '- dining_catchtable, dining_heyyumi: 식당 예약·웨이팅·빈자리\n'
        '- 미용실·병원·카페처럼 식당이 아닌 곳 예약: web_session site=naver_booking\n'
        '- web_session: 아래 사이트를 맥 Chrome으로 열기(site=catchtable|naver_booking|naver_shopping|naver_search|korail|srt|kobus|tmoney_bus|coupang|11st|gmarket|kurly|daisomall|oliveyoung|musinsa|ohouse|gov24'
        f'{custom_ids})\n'
        '- product_search: 상품 최저가 검색\n'
        '- mini_app: 체크리스트·N빵 계산기·결정 도우미 같은 미니앱 만들기·열기\n'
        '- events: 서울시 공공서비스예약(체육시설·수영장·테니스장·체험 행사)·공모전 예약·응모\n'
        '- watch_create: 빈자리·배차 감시 등록\n'
        '- dacon, readiness, ai_mcp_hub, ceo_delegate\n'
        f'{mcp_lines}\n'
        '반드시 JSON 1개만 출력: '
        '{"answer":"한국어 답변","action":{"tool":"...","site":"...","query":"..."}|null}'
        + (' 또는 MCP 필요 시 {"tool_call":{"server_id":"...","tool":"...","arguments":{}}}' if mcp_lines else '')
    )
