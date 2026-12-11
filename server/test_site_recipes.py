"""Tests for structured Layer-3 site recipes (Neon-distilled -> local e4b execution)."""
import json
from pathlib import Path
import re
import sys
import unittest

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import agent_memory  # noqa: E402
import site_recipes as sr  # noqa: E402


class SiteRecipesTest(unittest.TestCase):
    def test_builtin_recipes_load_with_valid_schema_and_zero_pii(self):
        recipes = sr.load_site_recipes()
        for sid in ('korail', 'naver_booking', 'naver_shopping', 'kobus', 'tmoney_bus'):
            self.assertIn(sid, recipes)
            rec = recipes[sid]
            self.assertEqual(rec['schema'], 'pobi-site-recipe-v1')
            self.assertEqual(rec['site_id'], sid)
            self.assertIsInstance(rec['requires_login'], bool)
            self.assertIsInstance(rec['steps'], list)
            self.assertGreaterEqual(len(rec['steps']), 1)
            self.assertGreaterEqual(rec['drift_policy']['max_consecutive_misses'], 1)
        raw_text = json.dumps(recipes, ensure_ascii=False)
        self.assertIsNone(re.search(r'01[016789]-?\d{3,4}-?\d{4}', raw_text))
        self.assertIsNone(re.search(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', raw_text))

    def test_extract_slots_for_korail_leaves_unspoken_fields_empty(self):
        full = sr.extract_slots_from_goal(
            'korail',
            '2026-12-11 서울→부산 18:00 이후 · 이번 주 금요일 오후 6시 이후 서울에서 부산 가는 KTX 예매해줘',
        )
        self.assertEqual(full['origin'], '서울')
        self.assertEqual(full['destination'], '부산')
        self.assertEqual(full['date'], '2026-12-11')
        self.assertEqual(full['time'], '18:00')

        partial = sr.extract_slots_from_goal('korail', '서울에서 대전 KTX 조회해줘')
        self.assertEqual(partial['origin'], '서울')
        self.assertEqual(partial['destination'], '대전')
        self.assertEqual(partial['date'], '')
        self.assertEqual(partial['time'], '')

    def test_extract_slots_for_naver_booking_separates_venue_and_schedule(self):
        slots = sr.extract_slots_from_goal(
            'naver_booking',
            '강남 아웃백 토요일 저녁 7시 2명 네이버 예약해줘',
            query='강남 아웃백 스테이크하우스 토요일 저녁 7시 2명',
        )
        self.assertEqual(slots['venue'], '강남 아웃백 스테이크하우스')
        self.assertEqual(slots['weekday'], '토요일')
        self.assertEqual(slots['time'], '19:00')
        self.assertEqual(slots['party'], '2명')

    def test_clean_place_search_query_preserves_venue_numbers(self):
        self.assertEqual(
            sr.clean_place_search_query('강남 아웃백 스테이크하우스 토요일 저녁 7시 2명 네이버 예약해줘'),
            '강남 아웃백 스테이크하우스',
        )
        self.assertEqual(
            sr.clean_place_search_query('7번가 피자 강남점 내일 오후 6시 30분 3명 예약'),
            '7번가 피자 강남점',
        )
        self.assertEqual(
            sr.clean_place_search_query('24시 전주콩나물국밥 서초점'),
            '24시 전주콩나물국밥 서초점',
        )

    def test_render_template_and_skip_check(self):
        rendered = sr.render_slot_text('출발역 {origin} -> {destination}', {'origin': '서울', 'destination': '부산'})
        self.assertEqual(rendered, '출발역 서울 -> 부산')
        self.assertTrue(
            sr.screen_already_satisfies(
                '출발역: 서울',
                ['출발역: 서울', '도착역: 부산'],
                '출발 서울 도착 부산',
                '{origin}',
                {'origin': '서울'},
            )
        )
        self.assertFalse(
            sr.screen_already_satisfies(
                '출발일: 2026-12-07(월) 08:00',
                ['출발일: 2026-12-07(월) 08:00'],
                '출발일 2026-12-07(월) 08:00',
                '{date}',
                {'date': '2026-12-11'},
            )
        )

    def test_agent_memory_playbook_stays_synced_with_site_recipes(self):
        hint = agent_memory.get_site_playbook('korail')
        self.assertTrue(hint)
        self.assertIn('코레일', hint)

    def test_review_hardening_time_party_station_and_exact_skip_match(self):
        # 30분 must never become party='30명'; 오후 2:30 -> 14:30; 2시간 ignored; 24시 skipped
        s1 = sr.extract_slots_from_goal('naver_booking', '성수 파스타 30분 뒤 오후 2:30 예약해줘')
        self.assertEqual(s1['party'], '')
        self.assertEqual(s1['time'], '14:30')

        s2 = sr.extract_slots_from_goal('naver_booking', '24시 국밥 2시간 머물 예정 저녁 7시 두 분')
        self.assertEqual(s2['time'], '19:00')
        self.assertEqual(s2['party'], '2명')

        # Greedy station capture must not swallow 역/으로/까지
        rail = sr.extract_slots_from_goal('korail', '서울역에서 부산역으로 가는 KTX')
        self.assertEqual(rail['origin'], '서울')
        self.assertEqual(rail['destination'], '부산')

        # Trailing schedule particles (이후/쯤) stripped cleanly
        self.assertEqual(
            sr.clean_place_search_query('강남 아웃백 7시 이후 예약해줘'),
            '강남 아웃백',
        )

        # 대전 must NOT falsely match inside 서대전; date+time skip requires both
        self.assertFalse(
            sr.screen_already_satisfies('도착역', ['도착역: 서대전'], '', ['{destination}'], {'destination': '대전'})
        )
        self.assertFalse(
            sr.screen_already_satisfies(
                '출발일',
                ['출발일: 2026-12-11(금) 08:00'],
                '',
                ['{date}', '{time}'],
                {'date': '2026-12-11', 'time': '18:00'},
            )
        )
        self.assertTrue(
            sr.screen_already_satisfies(
                '출발일',
                ['출발일: 2026-12-11(금) 18:00'],
                '',
                ['{date}', '{time}'],
                {'date': '2026-12-11', 'time': '18:00'},
            )
        )

    def test_naver_booking_slots_compute_day_and_12h_time_only_when_spoken(self):
        from datetime import date
        slots = sr.extract_slots_from_goal(
            'naver_booking',
            '강남 아웃백 토요일 저녁 7시 2명 네이버 예약해줘',
            query='강남 아웃백 스테이크하우스',
            today=date(2026, 12, 7),  # Monday -> upcoming Saturday is Dec 12
        )
        self.assertEqual(slots['day'], '12')
        self.assertEqual(slots['time'], '19:00')
        self.assertEqual(slots['time_12h'], '7:00')
        self.assertEqual(slots['party'], '2명')

        # Unspoken date & time must remain empty
        bare = sr.extract_slots_from_goal(
            'naver_booking',
            '강남 아웃백 네이버 예약해줘',
            today=date(2026, 12, 7),
        )
        self.assertEqual(bare['day'], '')
        self.assertEqual(bare['time'], '')
        self.assertEqual(bare['time_12h'], '')
        self.assertEqual(bare['party'], '')

    def test_kobus_slots_normalize_terminals_and_odd_hour_only_when_spoken(self):
        from datetime import date
        full = sr.extract_slots_from_goal(
            'kobus',
            '이번 주 금요일 오후 6시 서울에서 부산 가는 고속버스 예매해줘',
            today=date(2026, 12, 7),  # Monday -> Friday Dec 11
        )
        self.assertEqual(full['origin'], '서울경부')
        self.assertEqual(full['destination'], '부산')
        self.assertEqual(full['day'], '11')
        self.assertEqual(full['time'], '18:00')
        self.assertEqual(full['hour_odd'], '17')

        bare = sr.extract_slots_from_goal(
            'kobus',
            '부산에서 서울 고속버스 조회해줘',
            today=date(2026, 12, 7),
        )
        self.assertEqual(bare['origin'], '부산')
        self.assertEqual(bare['destination'], '서울경부')
        self.assertEqual(bare['day'], '')
        self.assertEqual(bare['time'], '')
        self.assertEqual(bare['hour_odd'], '')

        tm = sr.extract_slots_from_goal(
            'tmoney_bus',
            '이번 주 금요일 오후 6시 동서울에서 강릉 가는 시외버스 예매해줘',
            today=date(2026, 12, 7),
        )
        self.assertEqual(tm['origin'], '동서울')
        self.assertEqual(tm['destination'], '강릉시외터미널')
        self.assertEqual(tm['day'], '11')
        self.assertEqual(tm['hour_00'], '18:00')

    def test_layer2_handoff_slot_extraction_and_guards(self):
        from datetime import date
        today = date(2026, 12, 7)

        # T07-03: spaceless '낼아침...막차말고첫차' extracts tomorrow + 05:00 first train
        t07 = sr.extract_slots_from_goal(
            'korail',
            '낼아침서울에서부산가는케텍스막차말고첫차시간표랑표값알려조',
            query='낼아침서울에서부산가는케텍스막차말고첫차시간표랑표값알려조',
            today=today,
        )
        self.assertEqual(t07['origin'], '서울')
        self.assertEqual(t07['destination'], '부산')
        self.assertEqual(t07['date'], '2026-12-08')
        self.assertEqual(t07['day'], '8')
        self.assertEqual(t07['time'], '05:00')

        # Verb '낼' ('수수료 낼 필요') must NEVER become tomorrow
        verb_nael = sr.extract_slots_from_goal(
            'korail',
            '서울에서 부산 수수료 낼 필요 있는지 확인',
            today=today,
        )
        self.assertEqual(verb_nael['date'], '')
        self.assertEqual(verb_nael['day'], '')

        # naver_shopping slots.query prefers concise query over full goal sentence/essay
        shop_e4b = sr.extract_slots_from_goal(
            'naver_shopping',
            '올리브영 세일 기간이라 립밤이랑 수분크림 재고 있나 봐줘',
            query='올리브영 립밤 수분크림',
            today=today,
        )
        self.assertEqual(shop_e4b['query'], '올리브영 립밤 수분크림')
        shop_gpt = sr.extract_slots_from_goal(
            'naver_shopping',
            '올리브영과 무신사 뷰티 양쪽에 있는 동일 선크림을 찾아 세일가와 가격 차이를 표로 정리. 결제창 열기 금지.',
            query='올리브영 무신사 뷰티 선크림 세일가 비교',
            today=today,
        )
        self.assertEqual(shop_gpt['query'], '올리브영 무신사 뷰티 선크림 세일가 비교')

        # T11-11: leading fillers + platform prefix stripped; policy inquiry detected across all 3 lane styles
        self.assertEqual(sr.clean_place_search_query('아 그리고 네이버 미용실'), '미용실')
        self.assertEqual(sr.clean_place_search_query('네이버 1784 카페'), '네이버 1784 카페')
        for goal_variant in (
            '아 그리고 오후 3시 네이버 미용실 예약도 4시로 미루려면 예약 변경 수수료 물어야 해?',
            '네이버 미용실 오후 3시 예약을 4시로 변경 시 수수료·환불 규정 확인',
            '오후 3시 미용실 예약의 오후 4시 변경 가능 여부, 변경·취소 수수료 및 예약금 차감 규정을 확인만 하고 예약은 변경하거나 취소하지 않기',
        ):
            self.assertTrue(sr.is_booking_policy_inquiry(goal_variant), msg=goal_variant)
        self.assertFalse(sr.is_booking_policy_inquiry('강남 아웃백 토요일 저녁 7시 2명 네이버 예약해줘'))

        # Generic food/category discovery vs named venue
        for generic in (
            '알리오올리오 파스타 맛집',
            '알리오올리오 파스타',
            '생크림 케이크 맛집',
            '생크림 케이크',
            '당근케이크 유명한 카페',
            '광명 이케아 파스타',
        ):
            self.assertTrue(sr.is_generic_place_discovery_query(generic), msg=generic)
        for named in (
            '강남 아웃백',
            '강남 아웃백 스테이크하우스',
            '7번가 피자 강남점',
            '24시 전주콩나물국밥 서초점',
            '차홍룸 강남점 미용실',
        ):
            self.assertFalse(sr.is_generic_place_discovery_query(named), msg=named)

        # Default terminal mapping disclosure only when multi-terminal city had no explicit terminal
        l2_02 = sr.extract_slots_from_goal('kobus', '대전→서울 · 대전에서 서울 가는 고속버스 표 봐줘', query='대전 서울', today=today)
        self.assertEqual(
            sr.describe_default_terminal_mappings('kobus', '대전→서울 · 대전에서 서울 가는 고속버스 표 봐줘 대전 서울', l2_02),
            ['대전→대전복합', '서울→서울경부'],
        )
        t10_09 = sr.extract_slots_from_goal('kobus', '서울경부→강릉 · 2026-12-12 (토요일) · 09:00', query='서울경부 강릉', today=today)
        self.assertEqual(
            sr.describe_default_terminal_mappings('kobus', '서울경부→강릉 서울경부 강릉', t10_09),
            [],
        )

    def test_pstack_adversarial_edge_cases(self):
        from datetime import date
        today = date(2026, 12, 7)

        # Unanchored 오늘/내일 must NOT corrupt venue names like 오늘와인한잔 강남점
        self.assertEqual(sr.clean_place_search_query('오늘와인한잔 강남점'), '오늘와인한잔 강남점')
        self.assertEqual(sr.clean_place_search_query('아! 네이버 카페 예약'), '카페')
        self.assertEqual(sr.clean_place_search_query('아 그리고, 네이버 미용실'), '미용실')

        # Non-branch ~점 nouns and ~집 food compounds are generic discovery; real branch is not
        for generic in ('강남 음식점', '홍대입구 치킨집', '파스타 맛집 추천해줘'):
            self.assertTrue(sr.is_generic_place_discovery_query(generic), msg=generic)
        self.assertFalse(sr.is_generic_place_discovery_query('오늘와인한잔 강남점'))

        # Policy inquiry covers cancel/penalty/time-change and ignores '예약 변경 없이'
        self.assertTrue(sr.is_booking_policy_inquiry('내일 3시 미용실 예약 취소하면 위약금 나오나?'))
        self.assertTrue(sr.is_booking_policy_inquiry('예약 시간 4시로 바꿀 수 있어?'))
        self.assertFalse(sr.is_booking_policy_inquiry('성수 파스타 예약 변경 없이 2명 새로 예약해줘'))

        # Negation & particle boundaries on date/time + platform prefix rejection
        s_neg = sr.extract_slots_from_goal(
            'korail',
            '코레일에서 서울에서 부산 내일 말고 모레 저녁 7시 말고 첫차',
            today=today,
        )
        self.assertEqual((s_neg['origin'], s_neg['destination']), ('서울', '부산'))
        self.assertEqual(s_neg['date'], '2026-12-09')
        self.assertEqual(s_neg['time'], '05:00')

        s_part = sr.extract_slots_from_goal('korail', '서울에서 부산 막차는 말고 오전', today=today)
        self.assertEqual(s_part['time'], '09:00')
        s_naeil_topic = sr.extract_slots_from_goal('korail', '서울에서 부산 내일은 오전', today=today)
        self.assertEqual(s_naeil_topic['date'], '2026-12-08')

        # Full terminal precedence on bus routes
        s_cent = sr.extract_slots_from_goal('kobus', '유성에서 서울 센트럴시티 고속버스', today=today)
        self.assertEqual((s_cent['origin'], s_cent['destination']), ('유성', '센트럴시티(서울)'))
        s_gang = sr.extract_slots_from_goal('kobus', '강남고속버스터미널에서 부산 고속버스', today=today)
        self.assertEqual((s_gang['origin'], s_gang['destination']), ('서울경부', '부산'))

        # Conflicting explicit button control must NOT be overridden by noisy excerpt
        self.assertFalse(
            sr.screen_already_satisfies(
                '출발역',
                ['출발역: 서울'],
                '안내 출발역 부산 변경 가능',
                ['{origin}'],
                {'origin': '부산'},
            )
        )


if __name__ == '__main__':
    unittest.main()
