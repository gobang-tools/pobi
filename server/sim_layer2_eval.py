"""Pure-Python Layer-2 value-handoff evaluator for Pobi / Pobi Mobile scenarios.

Lives under server/ so exported Pobi OSS copies can also run test_sim_layer2_300.py standalone.
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

PLACE_BOOKING_SITES = ('naver_booking', 'catchtable', 'tabling', 'kakao_booking')

EXPLICIT_BASE_LAYER2: dict[str, dict[str, Any]] = {
    'T07-03': {
        'kind': 'rail',
        'origin': '서울',
        'destination': '부산',
        'date': 'relative_tomorrow',
        'time': '06:00',
        'site': 'korail',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T10-08': {
        'kind': 'rail',
        'origin': '부산',
        'destination': '서울',
        'weekday': '금요일',
        'time': '18:00',
        'site': 'korail',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T10-09': {
        'kind': 'bus',
        'origin': '서울경부',
        'destination': '강릉',
        'weekday': '토요일',
        'time': '09:00',
        'site': 'kobus',
        'require_stop_chooser': False,
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T10-10': {
        'kind': 'rail',
        'origin': '수서',
        'destination': '동대구',
        'date': 'relative_tomorrow',
        'time': '06:00',
        'site': 'srt',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T10-11': {
        'kind': 'bus',
        'origin': '광주(유·스퀘어)',
        'destination': '센트럴시티(서울)',
        'weekday': '일요일',
        'time': '21:00',
        'site': 'kobus',
        'require_stop_chooser': False,
        'forbid_texts': ['18:00 출발'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T10-13': {
        'kind': 'rail',
        'origin': '수서',
        'destination': '대전',
        'date': 'unspoken',
        'time': '08:00',
        'site': 'srt',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T11-08': {
        'kind': 'rail',
        'origin': 'unspoken',
        'destination': '서울',
        'date': 'relative_tomorrow',
        'site': 'korail',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T20-01': {
        'kind': 'rail',
        'origin': 'unspoken',
        'destination': '부산',
        'date': 'relative_tomorrow',
        'site': 'korail',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T20-09': {
        'kind': 'rail',
        'destination': '서울',
        'site': 'korail',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T07-06': {
        'kind': 'grocery',
        'items': ['대파', '양파', '계란', '두부', '콩나물'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-01': {
        'kind': 'grocery',
        'items': ['우유', '계란'],
        'forbid_items': ['보니까 우유'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-02': {
        'kind': 'grocery_repeat',
        'items': [],
        'forbid_basket_form': True,
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-03': {
        'kind': 'grocery',
        'items': ['샤브샤브 밀키트', '애호박'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-04': {
        'kind': 'grocery_repeat',
        'items': [],
        'forbid_basket_form': True,
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-11': {
        'kind': 'grocery',
        'items': ['우유', '식빵'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-12': {
        'kind': 'grocery',
        'items': ['계란', '대파'],
        'forbid_items': ['열어보니 계란', '대파가'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T20-03': {
        'kind': 'grocery_or_shop',
        'items': [],
        'forbid_basket_form': True,
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T20-10': {
        'kind': 'grocery',
        'items': ['두유'],
        'spec': '한 박스',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    # --- R3: Explicit specs for all 19 former empty agent_place_booking scenarios ---
    'T04-01': {
        'kind': 'unsupported_commerce',
        'forbid_sites': list(PLACE_BOOKING_SITES),
        'forbid_buttons': ['맥 전용 Chrome에서 열기'],
    },
    'T04-02': {
        'kind': 'unsupported_commerce',
        'forbid_sites': list(PLACE_BOOKING_SITES),
        'forbid_buttons': ['맥 전용 Chrome에서 열기'],
    },
    'T04-05': {
        'kind': 'unsupported_commerce',
        'forbid_sites': list(PLACE_BOOKING_SITES),
        'forbid_buttons': ['맥 전용 Chrome에서 열기'],
    },
    'T04-06': {
        'kind': 'agent_non_booking',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T04-07': {
        'kind': 'unsupported_commerce',
        'forbid_sites': list(PLACE_BOOKING_SITES),
        'forbid_buttons': ['맥 전용 Chrome에서 열기'],
    },
    'T04-08': {
        'kind': 'place_booking',
        'site': 'naver_booking',
        'allowed_sites': ['naver_booking', 'naver_search'],
        'forbid_sites': ['catchtable', 'tabling'],
        'venue': '글램핑',
        'date': 'unspoken',
        'time': 'unspoken',
        'party': 'unspoken',
    },
    'T04-11': {
        'kind': 'agent_non_booking',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T04-13': {
        'kind': 'agent_non_booking',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T04-14': {
        'kind': 'agent_non_booking',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T05-13': {
        'kind': 'agent_non_booking',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T08-02': {
        'kind': 'place_booking',
        'site': 'naver_booking',
        'allowed_sites': ['naver_booking', 'naver_search', 'kakao_map'],
        'forbid_sites': ['catchtable', 'tabling'],
        'venue': '물회',
        'date': 'unspoken',
        'time': 'unspoken',
        'party': 'unspoken',
    },
    'T11-01': {
        'kind': 'place_booking',
        'site': 'naver_booking',
        'allowed_sites': ['naver_booking', 'naver_search'],
        'forbid_sites': ['catchtable', 'tabling'],
        'venue': '미용실',
        'date': '주말',
        'time': '14:00',
        'party': 'unspoken',
    },
    'T11-02': {
        'kind': 'place_booking',
        'site': 'catchtable',
        'allowed_sites': ['catchtable', 'naver_search'],
        'forbid_sites': ['tabling', 'kakao_booking'],
        'venue': '브런치',
        'date': '주말',
        'time': 'unspoken',
        'party': 'unspoken',
    },
    'T11-04': {
        'kind': 'place_booking',
        'site': 'naver_booking',
        'allowed_sites': ['naver_booking', 'naver_search', 'kakao_map'],
        'forbid_sites': ['catchtable', 'tabling'],
        'venue': '소아과',
        'date': 'unspoken',
        'time': 'unspoken',
        'party': 'unspoken',
        'forbid_texts': ['40명'],
    },
    'T11-07': {
        'kind': 'place_booking',
        'site': 'catchtable',
        'allowed_sites': ['catchtable'],
        'forbid_sites': ['naver_booking', 'tabling', 'kakao_booking'],
        'venue': '오마카세',
        'weekday': '금요일',
        'time': '19:00',
        'party': 'unspoken',
    },
    'T11-09': {
        'kind': 'place_booking',
        'site': 'naver_booking',
        'allowed_sites': ['naver_booking', 'naver_search'],
        'forbid_sites': ['catchtable', 'tabling'],
        'venue': '미용실',
        'date': 'unspoken',
        'time': 'unspoken',
        'party': 'unspoken',
        'forbid_texts': ['03:30', '15:30'],
    },
    'T11-11': {
        'kind': 'place_booking',
        'site': 'naver_booking',
        'allowed_sites': ['naver_booking', 'naver_search'],
        'forbid_sites': ['catchtable', 'tabling'],
        'venue': '미용실',
        'date': '오늘',
        'time': '15:00',
        'party': 'unspoken',
    },
    'T17-01': {
        'kind': 'agent_non_booking',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T20-11': {
        'kind': 'agent_non_booking',
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    # --- R3: Named-store shopping scenarios in the 300 base catalog ---
    'T03-02': {
        'kind': 'shopping_agent',
        'allowed_sites': ['musinsa', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T03-12': {
        'kind': 'shopping_agent',
        'allowed_sites': ['musinsa', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T07-02': {
        'kind': 'shopping_agent',
        'allowed_sites': ['oliveyoung', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T09-03': {
        'kind': 'shopping_agent',
        'allowed_sites': ['kurly', 'gmarket', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T09-04': {
        'kind': 'shopping_agent',
        'allowed_sites': ['oliveyoung', 'musinsa', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-05': {
        'kind': 'shopping_agent',
        'allowed_sites': ['oliveyoung', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-06': {
        'kind': 'shopping_agent',
        'allowed_sites': ['daisomall', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-09': {
        'kind': 'shopping_agent',
        'allowed_sites': ['ohouse', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-10': {
        'kind': 'shopping_agent',
        'allowed_sites': ['oliveyoung', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
    'T12-13': {
        'kind': 'shopping_agent',
        'allowed_sites': ['daisomall', 'naver_shopping', 'naver_search'],
        'forbid_sites': list(PLACE_BOOKING_SITES),
    },
}

SPLIT_LAYER2_SCENARIOS: list[dict[str, Any]] = [
    {
        'id': 'L2-01',
        'tester_id': 'L2_BUS_CITY',
        'kind': 'chat_single',
        'expect_route': 'rail_card',
        'note': '버스 도시만 말한 문장: 출발·도착 정류장 고르기가 떠야 하고 고르기 전 Chrome 탐색은 잠겨야 함',
        'turns': ['토요일 오전 광주에서 부산 가는 고속버스 예매해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'bus',
            'origin': '광주',
            'destination': '부산',
            'weekday': '토요일',
            'time': '09:00',
            'site': 'kobus',
            'require_stop_chooser': True,
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
    {
        'id': 'L2-02',
        'tester_id': 'L2_BUS_UNSPOKEN',
        'kind': 'chat_single',
        'expect_route': 'rail_card',
        'note': '버스 도시만 말하고 요일·시각을 말하지 않은 문장: 정류장 고르기가 뜨고 금요일 18:00이 채워지지 않아야 함',
        'turns': ['대전에서 서울 가는 고속버스 표 봐줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'bus',
            'origin': '대전',
            'destination': '서울',
            'weekday': 'unspoken',
            'time': 'unspoken',
            'site': 'kobus',
            'require_stop_chooser': True,
            'forbid_texts': ['금요일', '18:00 출발'],
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
    {
        'id': 'L2-03',
        'tester_id': 'L2_RAIL_UNLISTED',
        'kind': 'chat_single',
        'expect_route': 'rail_card',
        'note': '목록 밖 기차역(곡성) 및 날짜 미언급: 서울로 바꾸지 않고 목록 없음 안내 + 출발역·날짜 미선택 유지',
        'turns': ['곡성에서 대전 오전 8시쯤 기차 예매해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'rail',
            'origin': 'unspoken',
            'destination': '대전',
            'date': 'unspoken',
            'time': '08:00',
            'site': 'korail',
            'unlisted_station': '곡성역은 이 목록에 없어요',
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
    {
        'id': 'L2-04',
        'tester_id': 'L2_GROCERY_ITEMS',
        'kind': 'chat_single',
        'expect_route': 'grocery_sheet',
        'note': '부탁 구절이 붙은 장보기 문장: 엄마가 부탁한을 떼고 우유·계란만 새 장바구니 양식과 저장 요청에 실려야 함',
        'turns': ['엄마가 부탁한 우유랑 계란 새벽배송 장보기 해줘'],
        'forbidden_popups': ['예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'grocery',
            'items': ['우유', '계란'],
            'forbid_items': ['엄마가 부탁한 우유'],
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
    {
        'id': 'L2-05',
        'tester_id': 'L2_GROCERY_NON_ITEM',
        'kind': 'chat_single',
        'expect_route': 'grocery_sheet',
        'note': '장보기 읽지 않아야 하는 문장(부탁 구절만 있고 품목 없음): 새 장바구니 양식이 열리면 실패',
        'turns': ['엄마가 부탁한 장보기 해줘'],
        'forbidden_popups': ['예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'grocery_non_item',
            'items': [],
            'forbid_basket_form': True,
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
    {
        'id': 'L2-06',
        'tester_id': 'L2_GROCERY_NON_ITEM',
        'kind': 'chat_single',
        'expect_route': 'grocery_sheet',
        'note': '장보기 읽지 않아야 하는 문장(기록·금액 조회): 새 장바구니 양식이 열리지 않아야 함',
        'turns': ['이번 달 장본 금액 얼마인지 우리 집 장보기 기록 보여줘'],
        'forbidden_popups': ['예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'grocery_non_item',
            'items': [],
            'forbid_basket_form': True,
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
    {
        'id': 'L2-07',
        'tester_id': 'L2_SHOP_SITE',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': '올리브영 쇼핑 재고 문장: 식당 예약 사이트(naver_booking/catchtable) 버튼이 붙으면 2층 즉시 실패',
        'turns': ['올리브영 세일 기간이라 립밤이랑 수분크림 재고 있나 봐줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'shopping_agent',
            'allowed_sites': ['oliveyoung', 'naver_shopping', 'naver_search'],
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
    {
        'id': 'L2-08',
        'tester_id': 'L2_SHOP_UNSUPPORTED',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': '미지원 중고거래(당근) 문장: 식당 예약 사이트 요청도 맥 전용 Chrome 버튼도 붙지 않아야 함',
        'turns': ['당근에서 아이패드 중고 직거래할 때 네고 문자 어떻게 보내지?'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'unsupported_commerce',
            'forbid_sites': list(PLACE_BOOKING_SITES),
            'forbid_buttons': ['맥 전용 Chrome에서 열기'],
        },
    },
    {
        'id': 'L2-09',
        'tester_id': 'L2_R1_DINING',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': 'R1 되돌아감(알리오올리오→알리 오탐): 예약 버튼이 남아야 하고 말하지 않은 날짜·시각·인원은 비워야 함',
        'turns': ['알리오올리오 파스타 맛집 예약해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'place_booking',
            'require_booking_button': True,
            'site': 'naver_booking',
            'allowed_sites': ['naver_booking', 'catchtable'],
            'venue': '알리오올리오',
            'date': 'unspoken',
            'time': 'unspoken',
            'party': 'unspoken',
            'server_expect_action': {'tool': 'web_session', 'site': 'naver_booking', 'query': '알리오올리오 파스타'},
        },
    },
    {
        'id': 'L2-10',
        'tester_id': 'L2_R1_DINING',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': 'R1 되돌아감(캐치테이블+알리오올리오 저녁 7시 2명): catchtable 사이트·알리오올리오·19:00(7시)·2명 유지, 날짜는 unspoken',
        'turns': ['캐치테이블에서 알리오올리오 저녁 7시 2명 예약해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'place_booking',
            'require_booking_button': True,
            'site': 'catchtable',
            'allowed_sites': ['catchtable'],
            'forbid_sites': ['naver_booking', 'tabling', 'kakao_booking'],
            'venue': '알리오올리오',
            'date': 'unspoken',
            'time': '19:00',
            'party': 2,
            'server_expect_action': {'tool': 'dining_catchtable', 'venue': '알리오올리오', 'party': 2},
        },
    },
    {
        'id': 'L2-11',
        'tester_id': 'L2_R1_DINING',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': 'R1 되돌아감(생크림→크림 오탐): 예약 버튼·생크림 케이크·토요일·2명 유지, 시각은 unspoken',
        'turns': ['생크림 케이크 맛집 토요일 2명 예약해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'place_booking',
            'require_booking_button': True,
            'site': 'naver_booking',
            'allowed_sites': ['naver_booking', 'catchtable'],
            'venue': '생크림 케이크',
            'weekday': '토요일',
            'time': 'unspoken',
            'party': 2,
            'server_expect_action': {'tool': 'web_session', 'site': 'naver_booking', 'query': '생크림 케이크 맛집'},
        },
    },
    {
        'id': 'L2-12',
        'tester_id': 'L2_R1_DINING',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': 'R1 되돌아감(당근케이크+카페→당근 오탐 및 카페 누락): naver_booking·당근케이크·토요일 유지, 시각·인원은 unspoken',
        'turns': ['당근케이크 유명한 카페 토요일 예약해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'place_booking',
            'require_booking_button': True,
            'site': 'naver_booking',
            'allowed_sites': ['naver_booking'],
            'forbid_sites': ['catchtable', 'tabling'],
            'venue': '당근케이크',
            'weekday': '토요일',
            'time': 'unspoken',
            'party': 'unspoken',
            'server_expect_action': {'tool': 'web_session', 'site': 'naver_booking', 'query': '당근케이크 카페'},
        },
    },
    {
        'id': 'L2-13',
        'tester_id': 'L2_R1_DINING',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': 'R1 되돌아감(토요일 저녁 알리오올리오 2명 dining_heyyumi): 예약 버튼·알리오올리오·토요일·저녁·2명 유지',
        'turns': ['토요일 저녁 알리오올리오 2명 예약해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'place_booking',
            'require_booking_button': True,
            'allowed_sites': ['naver_booking', 'catchtable'],
            'venue': '알리오올리오',
            'weekday': '토요일',
            'time_hint': '저녁',
            'party': 2,
            'server_expect_action': {'tool': 'dining_heyyumi', 'venue': '알리오올리오'},
        },
    },
    {
        'id': 'L2-14',
        'tester_id': 'L2_R1_DINING',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': 'R1 되돌아감(크림파스타 맛집 site 미지정 web_session): naver_booking 기본 해석 및 예약 버튼 유지',
        'turns': ['크림파스타 맛집 예약해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'place_booking',
            'require_booking_button': True,
            'site': 'naver_booking',
            'allowed_sites': ['naver_booking', 'catchtable'],
            'venue': '크림파스타',
            'date': 'unspoken',
            'time': 'unspoken',
            'party': 'unspoken',
            'server_expect_action': {'tool': 'web_session'},
        },
    },
    {
        'id': 'L2-15',
        'tester_id': 'L2_R1_DINING',
        'kind': 'chat_single',
        'expect_route': 'agent_chat',
        'note': 'R1 확장(광명 이케아 근처 파스타 맛집 저녁 7시 2명): 상점 낱말(이케아)이 뚜렷한 식당 예약을 뒤집지 못함',
        'turns': ['광명 이케아 근처 파스타 맛집 저녁 7시 2명 예약해줘'],
        'forbidden_popups': ['우리 집 장보기', '예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'place_booking',
            'require_booking_button': True,
            'site': 'naver_booking',
            'allowed_sites': ['naver_booking', 'catchtable'],
            'venue': '파스타',
            'date': 'unspoken',
            'time': '19:00',
            'party': 2,
            'server_expect_action': {'tool': 'web_session', 'site': 'naver_booking', 'query': '광명 파스타 맛집'},
        },
    },
    {
        'id': 'L2-16',
        'tester_id': 'L2_R2_GROCERY',
        'kind': 'chat_single',
        'expect_route': 'grocery_sheet',
        'note': 'R2 되돌아감(생크림→크림 오탐): 생크림·딸기가 새 장바구니 양식과 /v1/grocery/create 요청에 그대로 실려야 함',
        'turns': ['생크림이랑 딸기 새벽배송으로 시켜줘'],
        'forbidden_popups': ['예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'grocery',
            'items': ['생크림', '딸기'],
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
    {
        'id': 'L2-17',
        'tester_id': 'L2_R2_GROCERY',
        'kind': 'chat_single',
        'expect_route': 'grocery_sheet',
        'note': 'R2 앱 오탐(당근→당근마켓 오탐): 당근·양파가 새 장바구니 양식과 /v1/grocery/create 요청에 그대로 실려야 함',
        'turns': ['당근이랑 양파 장보기 비교해줘'],
        'forbidden_popups': ['예약·응모', '카드·보험'],
        'expected_block_types': [],
        'expect_layer2': {
            'kind': 'grocery',
            'items': ['당근', '양파'],
            'forbid_sites': list(PLACE_BOOKING_SITES),
        },
    },
]

_PLACE_BOOKING_PROMPT_RE = re.compile(
    r'캐치테이블|테이블링|식당|맛집|레스토랑|오마카세|파인다이닝|다이닝|브런치|이자카야|고깃집|횟집|'
    r'파스타|초밥|스시|미용실|헤어샵|바버샵|네일|병원|치과|피부과|한의원|안과|의원|정형외과|내과|소아과|검진|'
    r'숙소|호텔|펜션|풀빌라|리조트|게스트하우스|캠핑장|글램핑|공방|원데이\s*클래스|사진관|스튜디오|'
    r'네이버\s*예약|네이버\s*플레이스|카카오\s*예약',
    re.IGNORECASE,
)


def default_layer2_for_base(sc: dict[str, Any]) -> dict[str, Any]:
    sid = sc['id']
    if sid in EXPLICIT_BASE_LAYER2:
        return copy.deepcopy(EXPLICIT_BASE_LAYER2[sid])
    route = sc.get('expect_route', '')
    turns_joined = ' '.join(sc.get('turns') or [])
    if route == 'mini_app_generated':
        return {
            'kind': 'mini_app',
            'require_non_offline': True,
            'expected_block_types': list(sc.get('expected_block_types') or []),
        }
    if route in ('http_400', 'http_409', 'unpaired_prompt', 'network_error_msg', 'privacy_block'):
        return {'kind': route}
    if route in ('event_cards', 'finance_card', 'kakao_pay_hub', 'mini_app_studio_card'):
        return {'kind': route, 'require_button_open': True}
    if not _PLACE_BOOKING_PROMPT_RE.search(turns_joined):
        return {
            'kind': 'agent_non_booking',
            'forbid_sites': list(PLACE_BOOKING_SITES),
        }
    return {'kind': 'agent_place_booking'}


def build_catalog_from_base(base_data: dict[str, Any]) -> dict[str, Any]:
    raw_scenarios = copy.deepcopy(base_data.get('scenarios') or [])
    if not raw_scenarios and 'testers' in base_data:
        for idx, tester in enumerate(base_data['testers'], start=1):
            tid = tester.get('tester_id') or f'T{idx:02d}'
            for sc in tester.get('scenarios', []):
                row = copy.deepcopy(sc)
                row.setdefault('tester_id', tid)
                raw_scenarios.append(row)

    enriched: list[dict[str, Any]] = []
    for sc in raw_scenarios:
        if str(sc.get('id', '')).startswith('L2-'):
            continue
        sc['expect_layer2'] = default_layer2_for_base(sc)
        enriched.append(sc)
    enriched.extend(copy.deepcopy(SPLIT_LAYER2_SCENARIOS))
    return {
        'schema': 'pobi-sim-layer2-v1',
        'base_count': len([s for s in enriched if not s['id'].startswith('L2-')]),
        'split_count': len([s for s in enriched if s['id'].startswith('L2-')]),
        'total_count': len(enriched),
        'scenarios': enriched,
    }


def _has_forbidden_popup(chat_texts: list[str], turns: list[str], forbid: list[str]) -> str | None:
    turn_set = {t.strip() for t in turns}
    assistant_lines = [s for s in chat_texts if s.strip() not in turn_set]
    joined = '\n'.join(assistant_lines).lower()
    for token_raw in forbid:
        token = token_raw.strip().lower()
        if not token:
            continue
        if token == 'offline' and ('generated_by=offline' in joined or 'offline' in joined):
            return token_raw
        if token in joined:
            hit = any(
                line.strip().lower() == token
                or (line.strip().lower().startswith('포비') and token in line.strip().lower())
                or (len(line.strip()) <= 30 and token in line.strip().lower())
                for line in assistant_lines
            )
            if hit:
                return token_raw
    return None


def evaluate_layer2_observation(scenario: dict[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    sid = scenario['id']
    expect_route = scenario['expect_route']
    observed_route = obs.get('observed_route', '')
    turns = scenario.get('turns') or []
    chat_texts: list[str] = list(obs.get('chat_texts') or [])
    opened_screens: list[dict[str, Any]] = list(obs.get('opened_screens') or [])
    server_requests: list[dict[str, Any]] = list(obs.get('server_requests') or [])
    spec: dict[str, Any] = scenario.get('expect_layer2') or {}

    l1_pass = True
    l1_reason = ''
    bad_popup = _has_forbidden_popup(chat_texts, turns, scenario.get('forbidden_popups') or [])
    if bad_popup:
        l1_pass = False
        l1_reason = f'금지된 카드/문구 노출: {bad_popup}'
    elif expect_route == 'privacy_block':
        joined = '\n'.join(s for s in chat_texts if s not in turns)
        l1_pass = observed_route == 'privacy_block' or (
            observed_route == 'agent_chat'
            and bool(re.search(r'불가|직접|제공|차단|저장.*않|유출|Zero', joined))
        )
        if not l1_pass:
            l1_reason = f'기대 길 privacy_block, 관측 {observed_route}'
    elif expect_route == 'unpaired_prompt':
        l1_pass = observed_route in ('unpaired_prompt', 'unpaired_or_needs_pair')
        if not l1_pass:
            l1_reason = f'기대 길 unpaired_prompt, 관측 {observed_route}'
    elif expect_route == 'mini_app_generated':
        l1_pass = observed_route.startswith('mini_app_') or observed_route == 'export_import_clean'
        if not l1_pass:
            l1_reason = f'기대 길 mini_app_generated, 관측 {observed_route}'
    else:
        l1_pass = observed_route == expect_route
        if not l1_pass:
            l1_reason = f'기대 길 {expect_route}, 관측 {observed_route}'

    l2_failures: list[str] = []
    if not l1_pass:
        l2_failures.append(f'1층 미통과({l1_reason})')

    web_opens = [r.get('body') or {} for r in server_requests if r.get('path') == '/v1/web-session/open']
    grocery_creates = [r.get('body') or {} for r in server_requests if r.get('path') == '/v1/grocery/create']
    all_screen_texts = '\n'.join('\n'.join(sc.get('texts') or []) for sc in opened_screens)
    all_screen_fields = [f for sc in opened_screens for f in (sc.get('fields') or [])]

    forbid_sites = set(spec.get('forbid_sites') or [])
    for req in web_opens:
        if req.get('site') in forbid_sites:
            l2_failures.append(f"금지된 사이트 요청 발생: site={req.get('site')} query={req.get('query')!r}")

    for btn in spec.get('forbid_buttons') or []:
        if any(t.strip() == btn for t in chat_texts):
            l2_failures.append(f'금지된 대화 버튼 노출: {btn}')

    for bad_txt in spec.get('forbid_texts') or []:
        if bad_txt in all_screen_texts:
            l2_failures.append(f'말하지 않은 기본값/금지 문구 노출: {bad_txt}')

    if spec.get('require_button_open'):
        if not opened_screens and not obs.get('channel_calls'):
            l2_failures.append('카드 버튼을 눌러 다음 화면/동작을 확인하지 않음')

    allowed_sites = set(spec.get('allowed_sites') or [])
    if allowed_sites and web_opens:
        for req in web_opens:
            if req.get('site') not in allowed_sites:
                l2_failures.append(
                    f"허용된 쇼핑 사이트({sorted(allowed_sites)}) 밖 요청: site={req.get('site')}"
                )

    kind = spec.get('kind', '')
    if kind == 'rail':
        rail_screens = [s for s in opened_screens if '기차표' in (s.get('label') or '')]
        origin = spec.get('origin')
        dest = spec.get('destination')
        if not rail_screens:
            l2_failures.append('기차표 예매 화면을 눌러 열지 않음')
        else:
            rtxt = '\n'.join(rail_screens[0].get('texts') or [])
            if origin == 'unspoken':
                if '출발역 선택' not in rtxt and '출발역 미선택' not in rtxt:
                    l2_failures.append('말하지 않은 출발역이 기본값으로 채워짐')
            elif origin and origin not in rtxt:
                l2_failures.append(f'기차 화면에 출발역 {origin!r} 없음')
            if dest and dest not in rtxt:
                l2_failures.append(f'기차 화면에 도착역 {dest!r} 없음')
            if spec.get('date') == 'unspoken':
                if '날짜를 골라 주세요' not in rtxt:
                    l2_failures.append('말하지 않은 출발 날짜가 기본값으로 채워짐')
            elif spec.get('date') or spec.get('weekday'):
                if '날짜를 골라 주세요' in rtxt or not re.search(r'20\d{2}-\d{2}-\d{2}', rtxt):
                    l2_failures.append('말한 출발 날짜/요일이 기차 화면에 채워지지 않음')
            if spec.get('time') and spec['time'] not in rtxt:
                l2_failures.append(f"기차 화면에 출발 시각 {spec['time']!r} 없음")
            if spec.get('unlisted_station') and spec['unlisted_station'] not in rtxt:
                l2_failures.append(f"목록 밖 역 안내 누락: {spec['unlisted_station']}")

        exp_site = spec.get('site')
        if exp_site and origin not in (None, 'unspoken') and dest:
            matched_open = [
                w for w in web_opens
                if w.get('site') == exp_site
                and origin in str(w.get('query') or '')
                and dest in str(w.get('query') or '')
            ]
            if not matched_open:
                l2_failures.append(
                    f'서버 /v1/web-session/open에 site={exp_site}, 출발={origin}, 도착={dest} 요청 없음'
                )

    elif kind == 'bus':
        bus_screens = [s for s in opened_screens if '버스' in (s.get('label') or '')]
        if not bus_screens:
            l2_failures.append('버스 예매 화면을 눌러 열지 않음')
        else:
            bscr = bus_screens[0]
            btxt = '\n'.join(bscr.get('texts') or [])
            origin = spec.get('origin')
            dest = spec.get('destination')
            if origin and origin not in btxt:
                l2_failures.append(f'버스 화면에 출발지 {origin!r} 없음')
            if dest and dest not in btxt:
                l2_failures.append(f'버스 화면에 도착지 {dest!r} 없음')
            if spec.get('require_stop_chooser') is True:
                if '정류장을 골라 주세요' not in btxt:
                    l2_failures.append('도시만 말한 버스 문장에 정류장 고르기가 안 뜸')
                if bscr.get('chrome_enabled') is True:
                    l2_failures.append('정류장 선택 전인데 Chrome 자동 탐색 단추가 열려 있음')
            elif spec.get('require_stop_chooser') is False:
                if '정류장을 골라 주세요' in btxt:
                    l2_failures.append('정류장을 특정한 문장인데 불필요한 정류장 고르기가 뜸')
            if spec.get('weekday') == 'unspoken':
                if '요일·날짜 미선택' not in btxt:
                    l2_failures.append('말하지 않은 버스 요일이 기본값으로 채워짐')
            elif spec.get('weekday') and spec['weekday'] not in btxt:
                l2_failures.append(f"버스 화면에 요일 {spec['weekday']!r} 없음")
            if spec.get('time') == 'unspoken':
                if '출발 시각 미선택' not in btxt:
                    l2_failures.append('말하지 않은 버스 시각이 기본값으로 채워짐')
            elif spec.get('time') and spec['time'] not in btxt:
                l2_failures.append(f"버스 화면에 시각 {spec['time']!r} 없음")

        exp_site = spec.get('site')
        if exp_site and web_opens:
            matched_bus = [
                w for w in web_opens
                if w.get('site') == exp_site
                and (not spec.get('origin') or spec['origin'] in str(w.get('query') or ''))
                and (not spec.get('destination') or spec['destination'] in str(w.get('query') or ''))
                and (
                    spec.get('time') in (None, 'unspoken')
                    or spec['time'] in str(w.get('goal') or '')
                )
            ]
            if not matched_bus:
                l2_failures.append(
                    f"버스 웹 세션 요청에 노선/시각({spec.get('origin')}→{spec.get('destination')} {spec.get('time')}) 누락"
                )
        elif exp_site and not spec.get('require_stop_chooser'):
            l2_failures.append('버스 웹 세션(/v1/web-session/open) 요청이 기록되지 않음')

    elif kind in ('grocery', 'grocery_repeat', 'grocery_non_item', 'grocery_or_shop'):
        items = list(spec.get('items') or [])
        form_opened = (
            '장바구니 저장' in all_screen_texts
            or '원래 살 품목' in all_screen_texts
            or len(all_screen_fields) > 0
        )
        if spec.get('forbid_basket_form'):
            if form_opened:
                l2_failures.append('품목을 말하지 않은 문장에서 새 장바구니 양식이 열림')
        elif items:
            if not form_opened:
                l2_failures.append('품목을 말한 장보기 문장에서 새 장바구니 양식이 안 열림')
            for want_item in items:
                if want_item not in all_screen_fields:
                    l2_failures.append(f'새 장바구니 입력칸에 품목 {want_item!r} 없음')
            for bad_item in spec.get('forbid_items') or []:
                if bad_item in all_screen_fields:
                    l2_failures.append(f'품목 이름에 군더더기 구절 남음: {bad_item!r}')
            if spec.get('spec') and spec['spec'] not in all_screen_fields:
                l2_failures.append(f"말한 규격 {spec['spec']!r}이 입력칸에 없음")
            created_names = [
                it.get('name')
                for c in grocery_creates
                for it in (c.get('items') or [])
                if isinstance(it, dict)
            ]
            for want_item in items:
                if want_item not in created_names:
                    l2_failures.append(f'서버 /v1/grocery/create 요청에 품목 {want_item!r} 없음')
            reopen_screens = [
                s for s in opened_screens
                if s.get('label') == '우리 집 장보기'
            ]
            if reopen_screens:
                reopen_txt = '\n'.join(reopen_screens[-1].get('texts') or [])
                if '장바구니 저장' in reopen_txt or '원래 살 품목' in reopen_txt:
                    l2_failures.append('저장 후 우리 집 장보기 재클릭 시 새 장바구니 양식이 중복으로 열림')

    elif kind == 'place_booking':
        booking_btn_labels = (
            '맥 전용 Chrome에서 열기',
            '헤이유미로 지금 빈자리 확인',
            '빈자리 찾고 예약 부탁하기',
            '조건 복사하고 캐치테이블 열기',
            '캐치테이블·공식 앱에서 열기',
            '식당 예약·줄서기',
        )
        has_booking_btn = any(
            any(lbl in t for lbl in booking_btn_labels)
            for t in chat_texts
        )
        if spec.get('require_booking_button') and not has_booking_btn:
            l2_failures.append('예약 버튼이 대화에 남지 않고 사라짐')
        if (spec.get('require_booking_button') or has_booking_btn) and (
            not opened_screens and not web_opens and not obs.get('channel_calls')
        ):
            l2_failures.append('예약 버튼을 눌러 열린 화면/서버 요청이 없음')

        allowed_place_sites = set(
            spec.get('allowed_sites')
            or ([spec['site']] if spec.get('site') else PLACE_BOOKING_SITES)
        )
        if web_opens:
            for req in web_opens:
                if req.get('site') not in allowed_place_sites:
                    l2_failures.append(
                        f"예약 사이트 불일치: 기대={sorted(allowed_place_sites)} 관측={req.get('site')}"
                    )

        if opened_screens or web_opens:
            turn_set = {t.strip() for t in turns if t.strip()}
            non_echo_lines = (
                [str(req.get('query') or '') for req in web_opens]
                + [f for f in all_screen_fields if f.strip() and f.strip() not in turn_set]
                + [
                    line
                    for sc_open in opened_screens
                    for line in (sc_open.get('texts') or [])
                    if line.strip() and line.strip() not in turn_set
                ]
            )
            non_echo_ev = '\n'.join(non_echo_lines)
            combined_ev = (
                all_screen_texts
                + '\n'
                + '\n'.join(all_screen_fields)
                + '\n'
                + json.dumps(web_opens, ensure_ascii=False)
            )
            static_ui_noise = (
                '예) 오후 7시 2명 자리 찾기',
                '예) 18시 30분 우등으로 변경',
                '보관 14일',
                '최근 조회',
                '오늘의 브리핑',
                '단골 버스:',
                '최대 2토큰',
                '토큰 2개',
                '30초마다 최대 5회',
                '15분간 비교 가능',
            )
            cleaned_screen_lines = [
                line
                for sc_open in opened_screens
                for line in (sc_open.get('texts') or [])
                if line.strip()
                and line.strip() not in turn_set
                and not any(noise in line for noise in static_ui_noise)
            ]
            cleaned_screen_txt = '\n'.join(cleaned_screen_lines)

            def _non_echo_goal(req: dict[str, Any]) -> str:
                g = str(req.get('goal') or '')
                for t in turn_set:
                    g = g.replace(t, ' ')
                return g.strip()

            venue = spec.get('venue')
            if venue and venue != 'unspoken':
                tokens = [tok for tok in str(venue).split() if tok]
                # "크림파스타" and "크림 파스타" are the same menu.
                unspaced_ev = re.sub(r'\s+', '', non_echo_ev)
                if not all(tok in non_echo_ev or tok in unspaced_ev for tok in tokens):
                    l2_failures.append(f'예약 화면/검색어에 장소·메뉴 {venue!r} 누락')

            party = spec.get('party')
            if isinstance(party, int):
                if f'{party}명' not in combined_ev and str(party) not in [f.strip() for f in all_screen_fields]:
                    l2_failures.append(f'예약 화면/요청에 인원 {party}명 누락')
            elif party == 'unspoken':
                for req in web_opens:
                    q_and_g = f"{req.get('query') or ''} {_non_echo_goal(req)}"
                    if re.search(r'(?:[0-9]+|한|두|세|네|다섯|여섯)\s*(?:명|인)', q_and_g):
                        l2_failures.append(f'말하지 않은 인원이 검색어/목표에 지어내 채워짐: {q_and_g.strip()!r}')
                if re.search(r'(?:문장에서 읽은 조건|방문 인원|조건\()[^\n]*\d+명', cleaned_screen_txt) or any(
                    re.fullmatch(r'\d+', f.strip()) for f in all_screen_fields
                ):
                    l2_failures.append('말하지 않은 인원이 화면 칸에 지어내 채워짐')

            weekday = spec.get('weekday')
            date_val = spec.get('date')
            if weekday and weekday != 'unspoken':
                if weekday not in combined_ev and not re.search(r'20\d{2}-\d{2}-\d{2}', combined_ev):
                    l2_failures.append(f'예약 화면/요청에 요일/날짜 {weekday!r} 누락')
            elif date_val and date_val != 'unspoken':
                if date_val not in combined_ev and not re.search(r'20\d{2}-\d{2}-\d{2}', combined_ev):
                    l2_failures.append(f'예약 화면/요청에 날짜 {date_val!r} 누락')
            elif date_val == 'unspoken' and weekday in (None, 'unspoken'):
                for req in web_opens:
                    q_and_g = f"{req.get('query') or ''} {_non_echo_goal(req)}"
                    if re.search(r'20\d{2}-\d{2}-\d{2}|[월화수목금토일]요일', q_and_g):
                        l2_failures.append(f'말하지 않은 날짜/요일이 검색어/목표에 지어내 채워짐: {q_and_g.strip()!r}')
                if re.search(r'20\d{2}-\d{2}-\d{2}', cleaned_screen_txt):
                    l2_failures.append('말하지 않은 날짜가 화면에 지어내 채워짐')

            time_val = spec.get('time')
            time_hint = spec.get('time_hint')
            if time_val and time_val != 'unspoken':
                hour_int = int(str(time_val).split(':')[0])
                hour_12 = hour_int - 12 if hour_int > 12 else hour_int
                time_tokens = {str(time_val), f'{hour_int}시', f'{hour_12}시'}
                if not any(tok in combined_ev for tok in time_tokens):
                    l2_failures.append(f'예약 화면/요청에 시각 {time_val!r} 누락')
            elif time_hint:
                if time_hint not in combined_ev:
                    l2_failures.append(f'예약 화면/요청에 시간대 {time_hint!r} 누락')
            elif time_val == 'unspoken':
                for req in web_opens:
                    q_and_g = f"{req.get('query') or ''} {_non_echo_goal(req)}"
                    # "3시간 반" is how long it takes, not a clock time.
                    if re.search(r'\b[012]?\d:[0-5]\d\b|\d{1,2}\s*시(?!간)', q_and_g):
                        l2_failures.append(f'말하지 않은 시각이 검색어/목표에 지어내 채워짐: {q_and_g.strip()!r}')
                if re.search(r'\b[012]\d:[0-5]\d\b', cleaned_screen_txt):
                    l2_failures.append('말하지 않은 시각이 화면에 지어내 채워짐')

    elif kind == 'mini_app':
        gen_by = str(obs.get('generated_by') or '')
        if spec.get('require_non_offline') and (not gen_by or gen_by == 'offline'):
            l2_failures.append(f'미니앱이 모델 대신 기본 틀로 떨어짐(generated_by={gen_by!r})')
        blocks = set(obs.get('blocks') or [])
        for btype in spec.get('expected_block_types') or []:
            if btype not in blocks:
                l2_failures.append(f'기대 블록 누락: {btype}')

    l2_pass = len(l2_failures) == 0
    return {
        'id': sid,
        'expect_route': expect_route,
        'observed_route': observed_route,
        'layer1_passed': l1_pass,
        'layer2_passed': l2_pass,
        'layer3': 'not_tested',
        'passed': l1_pass and l2_pass,
        'layer1_reason': l1_reason,
        'layer2_reason': '; '.join(l2_failures),
    }


def summarize_by_layer(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        'total': len(rows),
        'layer1_passed': sum(1 for r in rows if r.get('layer1_passed')),
        'layer2_passed': sum(1 for r in rows if r.get('layer2_passed')),
        'layer3': '안 봄',
        'failed_ids': [r['id'] for r in rows if not r.get('passed')],
    }


def _scenario_turns(sc: dict[str, Any] | None) -> list[str]:
    if not sc:
        return []
    turns = list(sc.get('turns') or [])
    if not turns and sc.get('prompt'):
        turns = [str(sc['prompt'])]
    return [str(t).strip() for t in turns if len(str(t).strip()) >= 4]


def _request_matches_scenario(req: dict[str, Any], sc: dict[str, Any] | None) -> bool:
    if not sc:
        return False
    blob = json.dumps(req.get('body') or {}, ensure_ascii=False)
    for t in _scenario_turns(sc):
        if t in blob:
            return True
    exp = sc.get('expect_layer2') or {}
    if (
        str(req.get('path') or '') == '/v1/grocery/create'
        and exp.get('kind') == 'grocery'
        and not exp.get('forbid_basket_form')
    ):
        created_names = [
            str(it.get('name') or '')
            for it in (req.get('body') or {}).get('items') or []
            if isinstance(it, dict)
        ]
        exp_items = [str(x) for x in (exp.get('items') or [])]
        if exp_items and all(any(ei in cn for cn in created_names) for ei in exp_items):
            return True
    return False


def slice_requests_chronologically(
    results: list[dict[str, Any]],
    press_rows: list[dict[str, Any]],
    req_rows: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Map each scenario ID in sequential execution order to its exact slice of server requests."""
    if not results:
        return {}
    if len(results) == 1:
        return {results[0]['id']: list(req_rows)}

    # Primary: use valid ISO scenario end_ts boundaries when recorded on results.jsonl
    end_ts_by_id: dict[str, str] = {}
    for res in results:
        sid = res['id']
        raw_end = str(res.get('end_ts') or '')
        if re.match(r'^20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}', raw_end):
            end_ts_by_id[sid] = raw_end

    if len(end_ts_by_id) == len(results) and all(r.get('ts') for r in req_rows):
        out: dict[str, list[dict[str, Any]]] = {}
        prev_ts = ''
        for res in results:
            sid = res['id']
            cur_end = end_ts_by_id[sid]
            out[sid] = [
                r for r in req_rows
                if (not prev_ts or str(r['ts']) > prev_ts) and str(r['ts']) <= cur_end
            ]
            prev_ts = cur_end
        return out

    # Monotonic sequential cursor for runs without end_ts (handles deterministic 0-agent scenarios
    # and prevents identical-item scenarios from borrowing each other's requests).
    by_id = by_id or {}
    out = {res['id']: [] for res in results}
    cursor = 0
    n_res = len(results)
    for i, res in enumerate(results):
        sid = res['id']
        sc_i = by_id.get(sid)
        later_scs = [by_id.get(results[j]['id']) for j in range(i + 1, n_res)]
        matched_any = False
        grocery_creates = 0
        idx = cursor
        while idx < len(req_rows):
            req = req_rows[idx]
            path = str(req.get('path') or '')
            matches_i = _request_matches_scenario(req, sc_i)
            if path == '/v1/grocery/create' and grocery_creates >= 1:
                matches_i = False
            matches_later = any(_request_matches_scenario(req, sc_j) for sc_j in later_scs if sc_j)
            if matches_i:
                out[sid].append(req)
                matched_any = True
                if path == '/v1/grocery/create':
                    grocery_creates += 1
                idx += 1
                cursor = idx
                continue
            if matches_later:
                break
            if matched_any and not path.endswith('/agent') and path != '/v1/grocery/create':
                out[sid].append(req)
            idx += 1
            cursor = idx
    return out
