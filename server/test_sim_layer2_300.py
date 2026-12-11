"""Tests and counterproofs for the Layer-2 300-scenario simulator judge and scenario catalog."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import sim_layer2_eval as sim  # noqa: E402

CATALOG_FILE = SERVER.parent / 'scripts' / 'pobi_scenarios_layer2.json'


def _load_catalog() -> dict:
    if CATALOG_FILE.is_file():
        return json.loads(CATALOG_FILE.read_text(encoding='utf-8'))
    return _standalone_catalog()


def _standalone_catalog() -> dict:
    # Standalone fallback when running inside exported Pobi OSS (where scripts/ is excluded).
    # Every base scenario a test looks up by id must also be listed here;
    # SimLayer2StandaloneCatalogTests runs the whole suite on this catalog to keep it so.
    base_stub = [
        {
            'id': 'T10-13',
            'expect_route': 'rail_card',
            'turns': [
                '다음 주 화요일에 대전 출장 가야 해서 오전 시간대 교통편 좀 보자',
                'KTX 말고 수서에서 타는 SRT로 바꿔서 수서→대전 오전 8시쯤 열차 예매해줘',
            ],
            'forbidden_popups': ['우리 집 장보기'],
        },
        {
            'id': 'T10-11',
            'expect_route': 'rail_card',
            'turns': ['일요일 밤 광주 유스퀘어에서 센트럴시티 올라오는 프리미엄 고속버스 예매할래'],
            'forbidden_popups': ['우리 집 장보기'],
        },
        {
            'id': 'T12-03',
            'expect_route': 'grocery_sheet',
            'turns': ['내일 아침에 먹을 샤브샤브 밀키트랑 애호박 새벽배송으로 시키려는데 장바구니 총액 어디가 제일 낫지?'],
            'forbidden_popups': ['포비 · 미니앱'],
        },
        {
            'id': 'T01-01',
            'expect_route': 'agent_chat',
            'turns': ['하이마트 앱 장바구니에 에어프라이어 담아뒀는데 스마트픽으로 결제하고 찾아갈 수 있어?'],
            'forbidden_popups': ['우리 집 장보기'],
        },
        {
            'id': 'T11-09',
            'expect_route': 'agent_chat',
            'turns': [
                '동네 미용실 네이버 예약 보니까 열펌이랑 새치염색 같이 하면 3시간 반 걸린다는데 하루에 다 하는 게 나아, 나눠서 가는 게 나아?',
            ],
            'forbidden_popups': ['우리 집 장보기', '쿠팡·컬리·네이버', '예약·응모', '인기 상품'],
        },
    ]
    while len(base_stub) < 300:
        idx = len(base_stub) + 1
        base_stub.append({
            'id': f'T99-{idx:03d}',
            'expect_route': 'agent_chat',
            'turns': [f'일반 쇼핑 가격 문의 {idx}'],
            'forbidden_popups': [],
        })
    return sim.build_catalog_from_base({'scenarios': base_stub})


class SimLayer2CatalogAndJudgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = _load_catalog()
        cls.by_id = {sc['id']: sc for sc in cls.catalog['scenarios']}

    def test_catalog_has_300_base_plus_split_layer2_cases_and_no_stale_bus_or_grocery_strings(self):
        all_scs = self.catalog['scenarios']
        base_scs = [s for s in all_scs if not s['id'].startswith('L2-')]
        split_scs = [s for s in all_scs if s['id'].startswith('L2-')]
        self.assertEqual(len(base_scs), 300)
        self.assertGreaterEqual(len(split_scs), 8)

        self.assertTrue(any(
            s.get('expect_layer2', {}).get('kind') == 'bus' and s['expect_layer2'].get('require_stop_chooser') is True
            for s in all_scs
        ))
        self.assertTrue(any(
            s.get('expect_layer2', {}).get('kind') == 'bus' and s['expect_layer2'].get('require_stop_chooser') is False
            for s in all_scs
        ))
        self.assertTrue(any(s.get('expect_layer2', {}).get('forbid_basket_form') is True for s in all_scs))
        self.assertTrue(any(bool(s.get('expect_layer2', {}).get('items')) for s in all_scs))
        self.assertTrue(any(
            'naver_booking' in (s.get('expect_layer2', {}).get('forbid_sites') or [])
            for s in all_scs
        ))

    def test_counterproof_rail_card_only_fails_layer2_when_suseo_or_unspoken_date_wrong(self):
        sc = self.by_id['T10-13']
        bad = sim.evaluate_layer2_observation(sc, {
            'observed_route': 'rail_card',
            'chat_texts': ['포비', '코레일 예매 앞단 확인 (스크린샷)', '기차표 예매'],
            'opened_screens': [
                {'label': '기차표 예매', 'texts': ['2026-12-07 · 서울 → 대전', '수서역은 이 목록에 없어요'], 'fields': []},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'naver_booking', 'query': '대전 출장'}},
                {'path': '/v1/web-session/open', 'body': {'site': 'srt', 'query': 'KTX 말고 수서에서'}},
            ],
        })
        self.assertTrue(bad['layer1_passed'])
        self.assertFalse(bad['layer2_passed'])
        self.assertFalse(bad['passed'])
        self.assertEqual(bad['layer3'], 'not_tested')

        good = sim.evaluate_layer2_observation(sc, {
            'observed_route': 'rail_card',
            'chat_texts': ['포비', '코레일 예매 앞단 확인 (스크린샷)', '기차표 예매'],
            'opened_screens': [
                {
                    'label': '기차표 예매',
                    'texts': ['날짜 미선택 · 수서 → 대전', '수서', '대전', '날짜를 골라 주세요', '08:00', '11:00', 'SRT 공식 예매 열기'],
                    'fields': [],
                },
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'srt', 'query': '수서 대전 08:00', 'goal': '수서→대전 08:00 이후'}},
            ],
        })
        self.assertTrue(good['layer1_passed'])
        self.assertTrue(good['layer2_passed'], msg=good['layer2_reason'])
        self.assertTrue(good['passed'])

    def test_counterproof_bus_city_chooser_and_night_time_word(self):
        city_bus = self.by_id['L2-01']
        bad_city = sim.evaluate_layer2_observation(city_bus, {
            'observed_route': 'rail_card',
            'chat_texts': ['포비 · 버스', '단골 버스 예매 열기'],
            'opened_screens': [
                {'label': '단골 버스 예매 열기', 'texts': ['광주 → 부산', '2026-12-12 (토요일) · 09:00 출발 · 1명'], 'chrome_enabled': True},
            ],
            'server_requests': [],
        })
        self.assertTrue(bad_city['layer1_passed'])
        self.assertFalse(bad_city['layer2_passed'])

        good_city = sim.evaluate_layer2_observation(city_bus, {
            'observed_route': 'rail_card',
            'chat_texts': ['포비 · 버스', '단골 버스 예매 열기'],
            'opened_screens': [
                {
                    'label': '단골 버스 예매 열기',
                    'texts': ['광주 → 부산', '2026-12-12 (토요일) · 09:00 출발 · 1명', '출발 정류장을 골라 주세요', '도착 정류장을 골라 주세요'],
                    'chrome_enabled': False,
                },
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'kobus', 'query': '광주 부산', 'goal': '광주→부산 · 토요일 · 09:00'}},
            ],
        })
        self.assertTrue(good_city['passed'], msg=good_city['layer2_reason'])

        night_bus = self.by_id['T10-11']
        bad_night = sim.evaluate_layer2_observation(night_bus, {
            'observed_route': 'rail_card',
            'chat_texts': ['단골 버스 예매 열기'],
            'opened_screens': [
                {'label': '단골 버스 예매 열기', 'texts': ['광주(유·스퀘어) → 센트럴시티(서울)', '18:00 출발']},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'kobus', 'query': '광주(유·스퀘어) 센트럴시티(서울)', 'goal': '일요일 밤'}},
            ],
        })
        self.assertFalse(bad_night['layer2_passed'])

        good_night = sim.evaluate_layer2_observation(night_bus, {
            'observed_route': 'rail_card',
            'chat_texts': ['단골 버스 예매 열기'],
            'opened_screens': [
                {'label': '단골 버스 예매 열기', 'texts': ['광주(유·스퀘어) → 센트럴시티(서울)', '2026-12-06 (일요일) · 21:00 출발 · 1명']},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'kobus', 'query': '광주(유·스퀘어) 센트럴시티(서울)', 'goal': '광주(유·스퀘어)→센트럴시티(서울) · 2026-12-06 (일요일) · 21:00'}},
            ],
        })
        self.assertTrue(good_night['passed'], msg=good_night['layer2_reason'])

    def test_counterproof_grocery_items_and_non_item_guard_and_shopping_booking_block(self):
        g_items = self.by_id['T12-03']
        bad_g = sim.evaluate_layer2_observation(g_items, {
            'observed_route': 'grocery_sheet',
            'chat_texts': ['우리 집 장보기'],
            'opened_screens': [
                {'label': 'auto_opened', 'texts': ['무엇을 장볼까요? 살 품목을 담으면 평소 주문과 금액을 비교할 수 있어요.'], 'fields': []},
            ],
            'server_requests': [],
        })
        self.assertTrue(bad_g['layer1_passed'])
        self.assertFalse(bad_g['layer2_passed'])

        good_g = sim.evaluate_layer2_observation(g_items, {
            'observed_route': 'grocery_sheet',
            'chat_texts': ['우리 집 장보기'],
            'opened_screens': [
                {'label': 'auto_opened', 'texts': ['새 장바구니', '장바구니 저장'], 'fields': ['샤브샤브 밀키트 · 애호박', '2026-12-07 07:00', '샤브샤브 밀키트', '', '1', '애호박', '', '1']},
                {'label': '우리 집 장보기', 'texts': ['장바구니 비교', '샤브샤브 밀키트 · 1개 × 1', '애호박 · 1개 × 1'], 'fields': []},
            ],
            'server_requests': [
                {'path': '/v1/grocery/create', 'body': {'items': [{'name': '샤브샤브 밀키트', 'spec': '1개', 'quantity': 1}, {'name': '애호박', 'spec': '1개', 'quantity': 1}]}},
            ],
        })
        self.assertTrue(good_g['passed'], msg=good_g['layer2_reason'])

        no_item = self.by_id['L2-05']
        bad_no_item = sim.evaluate_layer2_observation(no_item, {
            'observed_route': 'grocery_sheet',
            'chat_texts': ['우리 집 장보기'],
            'opened_screens': [
                {'label': 'auto_opened', 'texts': ['새 장바구니'], 'fields': ['엄마가 부탁한 장보기']},
            ],
            'server_requests': [],
        })
        self.assertFalse(bad_no_item['layer2_passed'])

        shop = self.by_id['T01-01']
        bad_shop = sim.evaluate_layer2_observation(shop, {
            'observed_route': 'agent_chat',
            'chat_texts': ['안내드릴게요.', '맥 전용 Chrome에서 열기'],
            'opened_screens': [],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'naver_booking', 'query': '하이마트 에어프라이어'}},
            ],
        })
        self.assertTrue(bad_shop['layer1_passed'])
        self.assertFalse(bad_shop['layer2_passed'])

        summary = sim.summarize_by_layer([bad_shop, good_g])
        self.assertEqual(summary['total'], 2)
        self.assertEqual(summary['layer1_passed'], 2)
        self.assertEqual(summary['layer2_passed'], 1)
        self.assertEqual(summary['layer3'], '안 봄')

    def test_counterproof_button_open_rail_spoken_date_and_shopping_site_checks(self):
        # Important #5a: require_button_open must fail when card appeared (L1) but button was never opened (L2)
        event_sc = {
            'id': 'T11-03',
            'expect_route': 'event_cards',
            'turns': ['서울시 공공서비스예약에서 한강공원 테니스장 주말 코트 예약 현황 열어줘'],
            'forbidden_popups': [],
            'expect_layer2': {'kind': 'event_cards', 'require_button_open': True},
        }
        unopened = sim.evaluate_layer2_observation(event_sc, {
            'observed_route': 'event_cards',
            'chat_texts': ['포비 · 예약·응모'],
            'opened_screens': [],
            'server_requests': [],
        })
        self.assertTrue(unopened['layer1_passed'])
        self.assertFalse(unopened['layer2_passed'])

        # Important #5b: spoken rail date (relative_tomorrow or weekday) must NOT pass if picker shows '날짜를 골라 주세요'
        rail_dated = {
            'id': 'T10-10',
            'expect_route': 'rail_card',
            'turns': ['내일 아침 수서에서 동대구 가는 SRT 좌석 조회하고 바로 예매창 열어줘'],
            'forbidden_popups': [],
            'expect_layer2': sim.EXPLICIT_BASE_LAYER2['T10-10'],
        }
        missing_date = sim.evaluate_layer2_observation(rail_dated, {
            'observed_route': 'rail_card',
            'chat_texts': ['기차표 예매'],
            'opened_screens': [
                {'label': '기차표 예매', 'texts': ['날짜 미선택 · 수서 → 동대구', '수서', '동대구', '날짜를 골라 주세요', '06:00']},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'srt', 'query': '수서 동대구 06:00'}},
            ],
        })
        self.assertTrue(missing_date['layer1_passed'])
        self.assertFalse(missing_date['layer2_passed'])

        # Important #5c: T07-06 must expect the 5 spoken items rather than Goodharting forbid_basket_form=True
        self.assertEqual(
            sim.EXPLICIT_BASE_LAYER2['T07-06']['items'],
            ['대파', '양파', '계란', '두부', '콩나물'],
        )
        self.assertFalse(sim.EXPLICIT_BASE_LAYER2['T07-06'].get('forbid_basket_form', False))

        # Important #6: Identical-item deterministic scenarios must not borrow each other's /v1/grocery/create requests
        sc_g1 = {
            'id': 'G-DUP-1',
            'turns': ['냉장고 보니까 우유랑 계란 다 떨어졌네 장바구니 비교해줘'],
            'expect_layer2': {'kind': 'grocery', 'items': ['우유', '계란']},
        }
        sc_mid = self.by_id['L2-01']
        sc_g2 = self.by_id['L2-04']
        local_by_id = {'G-DUP-1': sc_g1, 'L2-01': sc_mid, 'L2-04': sc_g2}
        results = [{'id': 'G-DUP-1'}, {'id': 'L2-01'}, {'id': 'L2-04'}]
        req_rows = [
            {
                'path': '/v1/grocery/create',
                'body': {'items': [{'name': '우유'}, {'name': '계란'}]},
            },
            {
                'path': '/v1/chat/hub/agent',
                'body': {'prompt': sc_mid['turns'][0]},
            },
            {
                'path': '/v1/web-session/open',
                'body': {'site': 'kobus', 'query': '광주 부산', 'goal': sc_mid['turns'][0]},
            },
            # L2-04 failed to create a basket here! It must NOT steal G-DUP-1's create above.
        ]
        sliced = sim.slice_requests_chronologically(results, [], req_rows, by_id=local_by_id)
        self.assertEqual(len(sliced['G-DUP-1']), 1)
        self.assertEqual(len(sliced['L2-01']), 2)
        self.assertEqual(sliced['L2-04'], [])

    def test_question_about_a_booking_does_not_demand_a_booking_action(self):
        # "Do I pay a fee if I move my 3pm booking?" asks for an answer. Only a sentence that asks to book
        # (require_booking_button) may demand that the server keeps a booking action.
        demanding = [
            s['id']
            for s in self.catalog['scenarios']
            if (s.get('expect_layer2') or {}).get('kind') == 'place_booking'
            and not s['expect_layer2'].get('require_booking_button')
            and s['expect_layer2'].get('server_expect_action')
        ]
        self.assertEqual(demanding, [], msg=f'Consult scenarios that demand a booking action: {demanding}')

    def test_place_booking_judge_reads_a_duration_as_a_duration_and_ignores_spacing_in_the_menu_name(self):
        def web_open(scenario, query):
            return sim.evaluate_layer2_observation(scenario, {
                'observed_route': 'agent_chat',
                'chat_texts': ['안내해 드릴게요.', '맥 전용 Chrome에서 열기'],
                'opened_screens': [
                    {'label': '맥 전용 Chrome에서 열기', 'texts': ['현재 사이트 · 네이버 예약·플레이스'], 'fields': [scenario['turns'][0], '']},
                ],
                'server_requests': [
                    {'path': '/v1/web-session/open', 'body': {'site': 'naver_booking', 'query': query, 'goal': scenario['turns'][0]}},
                ],
            })

        salon = self.by_id['T11-09']  # "…같이 하면 3시간 반 걸린다는데…": no clock time was said
        how_long = web_open(salon, '미용실 열펌 새치염색 3시간 반')
        self.assertTrue(how_long['layer2_passed'], msg=how_long['layer2_reason'])
        invented_clock = web_open(salon, '미용실 열펌 새치염색 3시')
        self.assertFalse(invented_clock['layer2_passed'])
        self.assertIn('말하지 않은 시각', invented_clock['layer2_reason'])

        pasta = self.by_id['L2-14']  # said "크림파스타"; the search box may hold "크림 파스타"
        spaced = web_open(pasta, '크림 파스타 맛집')
        self.assertTrue(spaced['layer2_passed'], msg=spaced['layer2_reason'])
        other_menu = web_open(pasta, '토마토 파스타 맛집')
        self.assertFalse(other_menu['layer2_passed'])

    def test_r3_place_booking_positive_checks_unspoken_guard_and_zero_empty_specs(self):
        # 1. Zero empty {'kind': 'agent_place_booking'} specs may remain anywhere in the catalog
        empty_place = [
            s['id']
            for s in self.catalog['scenarios']
            if s.get('expect_layer2') == {'kind': 'agent_place_booking'}
        ]
        self.assertEqual(empty_place, [], msg=f'Empty agent_place_booking specs remain: {empty_place}')

        # 2. R1 + R2 regression scenarios (L2-09 .. L2-17) must be in the catalog
        for sid in ('L2-09', 'L2-10', 'L2-11', 'L2-12', 'L2-13', 'L2-14', 'L2-15', 'L2-16', 'L2-17'):
            self.assertIn(sid, self.by_id, msg=f'Missing R3 regression scenario {sid}')

        # 3. Pre-fix cad7d4b failure proof: when R1 reservation button is dropped to None (chat only has text, no button/screen),
        #    evaluate_layer2_observation MUST fail Layer-2!
        r1_aglio = self.by_id['L2-09']
        prefix_dropped = sim.evaluate_layer2_observation(r1_aglio, {
            'observed_route': 'agent_chat',
            'chat_texts': ['알리오올리오 파스타 맛집을 안내해 드릴게요.'],
            'opened_screens': [],
            'server_requests': [
                {'path': '/v1/chat/hub/agent', 'body': {'prompt': r1_aglio['turns'][0]}},
            ],
        })
        self.assertTrue(prefix_dropped['layer1_passed'])
        self.assertFalse(prefix_dropped['layer2_passed'])

        # 4. Unspoken fabrication guard: L2-09 says NO date, NO time, NO party.
        #    If the screen or synthesized query invents "4명" or "19:00" or "2026-12-12", Layer-2 MUST fail!
        fabricated_party = sim.evaluate_layer2_observation(r1_aglio, {
            'observed_route': 'agent_chat',
            'chat_texts': ['안내해 드릴게요.', '맥 전용 Chrome에서 열기'],
            'opened_screens': [
                {'label': '맥 전용 Chrome에서 열기', 'texts': ['현재 사이트 · 네이버 예약·플레이스'], 'fields': ['알리오올리오 파스타 맛집 예약해줘', '']},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'naver_booking', 'query': '알리오올리오 4명 19:00', 'goal': r1_aglio['turns'][0]}},
            ],
        })
        self.assertFalse(fabricated_party['layer2_passed'])

        # 5. Valid L2-09 (button present + naver_booking + venue '알리오올리오' + unspoken date/time/party unfabricated) passes!
        valid_aglio = sim.evaluate_layer2_observation(r1_aglio, {
            'observed_route': 'agent_chat',
            'chat_texts': ['안내해 드릴게요.', '맥 전용 Chrome에서 열기'],
            'opened_screens': [
                {'label': '맥 전용 Chrome에서 열기', 'texts': ['현재 사이트 · 네이버 예약·플레이스'], 'fields': ['알리오올리오 파스타 맛집 예약해줘', '']},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'naver_booking', 'query': '알리오올리오 파스타', 'goal': r1_aglio['turns'][0]}},
            ],
        })
        self.assertTrue(valid_aglio['passed'], msg=valid_aglio['layer2_reason'])

        # 6. L2-10 ('캐치테이블에서 알리오올리오 저녁 7시 2명 예약해줘'): wrong site (naver_booking) or missing party/time fails; catchtable + 2명 + 7시/19:00 passes
        r1_ct = self.by_id['L2-10']
        wrong_site_ct = sim.evaluate_layer2_observation(r1_ct, {
            'observed_route': 'agent_chat',
            'chat_texts': ['맥 전용 Chrome에서 열기'],
            'opened_screens': [
                {'label': '맥 전용 Chrome에서 열기', 'texts': ['현재 사이트 · 네이버 예약·플레이스'], 'fields': [r1_ct['turns'][0], '']},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'naver_booking', 'query': '알리오올리오', 'goal': r1_ct['turns'][0]}},
            ],
        })
        self.assertFalse(wrong_site_ct['layer2_passed'])

        valid_ct = sim.evaluate_layer2_observation(r1_ct, {
            'observed_route': 'agent_chat',
            'chat_texts': ['맥 전용 Chrome에서 열기', '조건 복사하고 캐치테이블 열기'],
            'opened_screens': [
                {'label': '맥 전용 Chrome에서 열기', 'texts': ['현재 사이트 · 캐치테이블'], 'fields': [r1_ct['turns'][0], '']},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'catchtable', 'query': '알리오올리오', 'goal': r1_ct['turns'][0]}},
            ],
        })
        self.assertTrue(valid_ct['passed'], msg=valid_ct['layer2_reason'])

        # 7. Empty/wrong query must NOT self-pass venue check merely because goal echoes the raw prompt
        empty_query_echo = sim.evaluate_layer2_observation(r1_aglio, {
            'observed_route': 'agent_chat',
            'chat_texts': ['맥 전용 Chrome에서 열기'],
            'opened_screens': [
                {'label': '맥 전용 Chrome에서 열기', 'texts': ['현재 사이트 · 네이버 예약·플레이스'], 'fields': [r1_aglio['turns'][0], '']},
            ],
            'server_requests': [
                {'path': '/v1/web-session/open', 'body': {'site': 'naver_booking', 'query': '', 'goal': r1_aglio['turns'][0]}},
            ],
        })
        self.assertFalse(empty_query_echo['layer2_passed'])


class SimLayer2StandaloneCatalogTests(SimLayer2CatalogAndJudgeTests):
    """Runs every test above on the built-in catalog that exported copies fall back to (they ship without scripts/)."""

    @classmethod
    def setUpClass(cls):
        cls.catalog = _standalone_catalog()
        cls.by_id = {sc['id']: sc for sc in cls.catalog['scenarios']}


if __name__ == '__main__':
    unittest.main()
