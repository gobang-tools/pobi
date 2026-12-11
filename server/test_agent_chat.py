"""Tests for AI-First agent prompt construction, action allowlist validation, and HTTP routing."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import agent_chat  # noqa: E402
from ledger import Ledger, LedgerError  # noqa: E402
from service import listener  # noqa: E402
from subscription_chat import SubscriptionChat  # noqa: E402


class AgentChatUnitTests(unittest.TestCase):
    def test_build_instructions_includes_readiness_and_json_contract(self):
        items = [
            {'id': 'gemini', 'label': 'Gemini 구독 대화', 'ready': True, 'note': 'Google AI Ultra'},
            {'id': 'pobi_chrome', 'label': '포비 전용 Chrome', 'ready': True, 'note': '준비됨'},
        ]
        instructions = agent_chat.build_agent_instructions(
            items,
            next_bus={'origin': '강릉', 'destination': '서울', 'weekday': '금요일', 'time': '18:00', 'date': '2026-12-04', 'party': 1, 'site': 'kobus'},
            recent_facts=['어제 성수동 식당 조회함'],
        )
        self.assertIn('gemini', instructions)
        self.assertIn('pobi_chrome', instructions)
        self.assertIn('[READY]', instructions)
        self.assertIn('web_session', instructions)
        self.assertIn('bus_booking', instructions)
        self.assertIn('watch_create', instructions)
        self.assertIn('강릉 → 서울 금요일 18:00 (다가오는 날짜 2026-12-04)', instructions)
        self.assertIn('어제 성수동 식당 조회함', instructions)
        self.assertIn('dining_heyyumi', instructions)

        bus_res = agent_chat.parse_agent_response(json.dumps({
            'answer': '단골 금요일 18시 강릉→서울 고속버스를 준비했어요.',
            'action': {'tool': 'bus_booking', 'site': '고속버스', 'origin': '강릉', 'destination': '서울', 'weekday': '금요일', 'time': '18:00'},
        }, ensure_ascii=False))
        self.assertEqual(bus_res['action'], {
            'tool': 'bus_booking',
            'site': 'kobus',
            'origin': '강릉',
            'destination': '서울',
            'weekday': '금요일',
            'time': '18:00',
        })

    def test_parse_agent_response_handles_clean_fenced_plain_and_sanitizes_actions(self):
        clean = agent_chat.parse_agent_response(json.dumps({
            'answer': '성수동 캐치테이블 웹에서 바로 찾아볼게요.',
            'action': {'tool': 'web_session', 'site': '캐치테이블', 'query': '성수동 파스타', 'party': '2', 'extra': 'ignored'},
        }, ensure_ascii=False))
        self.assertEqual(clean['answer'], '성수동 캐치테이블 웹에서 바로 찾아볼게요.')
        self.assertEqual(clean['action'], {
            'tool': 'web_session',
            'site': 'catchtable',
            'query': '성수동 파스타',
            'party': 2,
        })

        fenced = agent_chat.parse_agent_response(
            '여기에 응답이 있습니다.\n```json\n'
            '{"answer": "헤이유미로 실시간 빈자리를 확인할게요.", "action": {"tool": "dining_heyyumi", "venue": "성수동", "party": 2}}\n'
            '```',
        )
        self.assertEqual(fenced['action'], {'tool': 'dining_heyyumi', 'venue': '성수동', 'party': 2})

        plain = agent_chat.parse_agent_response('오늘 날씨가 맑네요. 외출하기 좋아요.')
        self.assertEqual(plain, {'answer': '오늘 날씨가 맑네요. 외출하기 좋아요.', 'action': None})

        bad_tool = agent_chat.parse_agent_response(json.dumps({
            'answer': '안내만 드릴게요.',
            'action': {'tool': 'shell_exec', 'query': 'rm -rf /'},
        }))
        self.assertEqual(bad_tool, {'answer': '안내만 드릴게요.', 'action': None})

        pii_action = agent_chat.parse_agent_response(json.dumps({
            'answer': '확인해 보세요.',
            'action': {'tool': 'web_session', 'site': 'catchtable', 'query': '010-1234-5678'},
        }))
        self.assertEqual(pii_action['action'], {'tool': 'web_session', 'site': 'catchtable'})

        with self.assertRaises(LedgerError) as empty_err:
            agent_chat.parse_agent_response('   ')
        self.assertEqual(empty_err.exception.status, 502)

    def test_subscription_agent_rejects_pii_and_enforces_lock_and_status(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('chatgpt', 'gemini', 'openclaw'):
                with self.subTest(provider=name):
                    chat = SubscriptionChat(Path(folder), name)
                    provider = Mock()
                    provider.status.return_value = {'connected': False}
                    with patch.object(chat, '_client', return_value=provider):
                        with self.assertRaises(LedgerError) as pii:
                            chat.answer_agent({'prompt': '비밀번호 1234 알려줘', 'confirm_external': True})
                        self.assertEqual(pii.exception.status, 400)
                        provider.status.assert_not_called()

                        with self.assertRaises(LedgerError) as disconnected:
                            chat.answer_agent({'prompt': '성수동 식당 예약', 'confirm_external': True})
                        self.assertEqual(disconnected.exception.status, 409)

                        provider.status.return_value = {'connected': True}
                        provider.answer_with_instructions.return_value = json.dumps({
                            'answer': '전용 Chrome에서 열어드릴게요.',
                            'action': {'tool': 'web_session', 'site': 'catchtable', 'query': '성수동'},
                        })
                        res = chat.answer_agent(
                            {'prompt': '캐치테이블에서 성수동 식당 찾아줘', 'confirm_external': True},
                            readiness_items=[{'id': 'pobi_chrome', 'label': 'Chrome', 'ready': True, 'note': '준비됨'}],
                        )
                        self.assertEqual(res['answer'], '전용 Chrome에서 열어드릴게요.')
                        self.assertEqual(res['action'], {'tool': 'web_session', 'site': 'catchtable', 'query': '성수동'})

    def test_busy_lock_returns_429(self):
        with tempfile.TemporaryDirectory() as folder:
            chat = SubscriptionChat(Path(folder), 'gemini')
            started, release = threading.Event(), threading.Event()
            provider = Mock()
            provider.status.return_value = {'connected': True}

            def slow_agent(instructions, prompt, history):
                started.set()
                self.assertTrue(release.wait(3))
                return '{"answer": "완료", "action": null}'

            provider.answer_with_instructions.side_effect = slow_agent
            with patch.object(chat, '_client', return_value=provider):
                out = []
                t = threading.Thread(
                    target=lambda: out.append(chat.answer_agent({'prompt': '첫 질문', 'confirm_external': True})),
                )
                t.start()
                self.assertTrue(started.wait(2))
                try:
                    with self.assertRaises(LedgerError) as err:
                        chat.answer_agent({'prompt': '둘째 질문', 'confirm_external': True})
                    self.assertEqual(err.exception.status, 429)
                finally:
                    release.set()
                    t.join(3)
                self.assertEqual(out, [{'answer': '완료', 'action': None}])

    def test_full_instructions_forbid_filling_values_the_user_did_not_say(self):
        """Paid-tab (full) prompt: owner defaults must not leak into action for values the user never said."""
        instructions = agent_chat.build_agent_instructions(
            [],
            prefs={'dining_party': 2, 'preferred_areas': ['성수', '강남']},
        )
        # the rule itself, in the principles block
        self.assertIn('사용자가 이번 대화에서 직접 말한 조건만', instructions)
        self.assertIn('말하지 않은 인원·날짜·시각·지역', instructions)
        # the defaults are still shown, but each carries the guard right where the model reads it
        party_line = next((line for line in instructions.splitlines() if line.startswith('- 기본 식당 인원')), '')
        self.assertIn('2명', party_line)
        self.assertIn('말하지 않았으면 action에 넣지 않음', party_line)
        area_line = next((line for line in instructions.splitlines() if line.startswith('- 선호 지역')), '')
        self.assertIn('말하지 않았으면 action에 넣지 않음', area_line)
        # favorite-bus shortcut (principle 3) is still there
        self.assertIn('단골 버스', instructions)

    def test_full_instructions_send_non_restaurant_bookings_to_naver_booking(self):
        """Paid-tab (full) prompt mirrors the compact prompt: cafes are not catchtable restaurants."""
        instructions = agent_chat.build_agent_instructions([])
        rule = next((line for line in instructions.splitlines() if '식당이 아닌 곳' in line), '')
        self.assertIn('카페', rule)
        self.assertIn('naver_booking', rule)
        self.assertIn('catchtable', rule)

    def test_non_grocery_store_prompt_blocks_grocery_action_and_documents_rule(self):
        instructions = agent_chat.build_agent_instructions([])
        self.assertIn('하이마트', instructions)
        self.assertIn('grocery', instructions)

        blocked = agent_chat.validate_agent_action(
            {'tool': 'grocery'},
            prompt='하이마트 어플에 장바구니 담아둔거 결제 진행하자',
        )
        self.assertIsNone(blocked)

        parsed_blocked = agent_chat.parse_agent_response(
            '{"answer": "안내드릴게요.", "action": {"tool": "grocery"}}',
            prompt='무신사 장바구니 결제하자',
        )
        self.assertIsNone(parsed_blocked['action'])

        allowed = agent_chat.validate_agent_action(
            {'tool': 'grocery'},
            prompt='우리 집 장바구니 쿠팡 컬리 비교해줘',
        )
        self.assertEqual(allowed, {'tool': 'grocery'})

    def test_web_session_unwraps_nested_params_and_blocks_booking_site_on_shopping(self):
        compact = agent_chat.build_compact_agent_instructions()
        self.assertIn('oliveyoung', compact)

        olive = agent_chat.parse_agent_response(
            json.dumps({
                'answer': '올리브영 세일 재고를 확인해 볼게요.',
                'action': {
                    'tool': 'web_session',
                    'params': {'site': '올리브영', 'query': '립밤 클렌징오일'},
                },
            }, ensure_ascii=False),
            prompt='올영세일이라 저번에 산 립밤이랑 클렌징오일 다시 살까 하는데 재고 넉넉해?',
        )
        self.assertEqual(
            olive['action'],
            {'tool': 'web_session', 'site': 'oliveyoung', 'query': '립밤 클렌징오일'},
        )

        transit_search = agent_chat.parse_agent_response(
            json.dumps({
                'answer': '교통편을 찾아볼게요.',
                'action': {
                    'tool': 'web_session',
                    'args': {'site': 'naver_search', 'query': '대전역 오전 시간대 교통편'},
                },
            }, ensure_ascii=False),
            prompt='다음 주 화요일에 대전 출장 가야 해서 오전 시간대 교통편 좀 보자',
        )
        self.assertEqual(
            transit_search['action'],
            {'tool': 'web_session', 'site': 'naver_search', 'query': '대전역 오전 시간대 교통편'},
        )

        self.assertEqual(
            agent_chat.validate_agent_action(
                {'tool': 'web_session'},
                prompt='우리 영감님 드실 두유 한 박스 시켜야 쓰겠는데',
            ),
            {'tool': 'web_session', 'site': 'naver_shopping'},
        )
        self.assertEqual(
            agent_chat.validate_agent_action(
                {'tool': 'web_session', 'site': 'naver_booking'},
                prompt='우리 영감님 드실 두유 한 박스 시켜야 쓰겠는데',
            ),
            {'tool': 'web_session', 'site': 'naver_shopping'},
        )
        self.assertEqual(
            agent_chat.validate_agent_action(
                {'tool': 'web_session', 'site': 'naver_booking'},
                prompt='올영세일이라 저번에 산 립밤이랑 클렌징오일 다시 살까 하는데 재고 넉넉해?',
            ),
            {'tool': 'web_session', 'site': 'oliveyoung'},
        )
        self.assertIsNone(
            agent_chat.validate_agent_action(
                {'tool': 'web_session', 'site': 'naver_booking'},
                prompt='당근에서 45만원에 올린 아이패드 에어5 네고 어떻게 보내?',
            ),
        )
        self.assertIsNone(
            agent_chat.validate_agent_action(
                {'tool': 'web_session'},
                prompt='다음 주 화요일에 대전 출장 가야 해서 오전 시간대 교통편 좀 보자',
            ),
        )
        # Guardrail: genuine place booking without explicit site still resolves to naver_booking.
        self.assertEqual(
            agent_chat.validate_agent_action(
                {'tool': 'web_session'},
                prompt='강남 미용실 내일 오후 예약해줘',
            ),
            {'tool': 'web_session', 'site': 'naver_booking'},
        )

    def test_booking_sites_and_dining_tools_blocked_on_general_delivery_and_ambiguous_shopping(self):
        # Critical #1: general chat, food delivery, return policy, payment cancel must drop naver_booking/catchtable
        for non_booking_prompt in (
            '그냥 오늘 날씨 어때?',
            '야식으로 마라탕 시키면서 콜라 1.5리터 추가할까 아님 편의점 배달로 따로 시키는 게 배달팁 덜 나오나?',
            '혹시 사이즈 안 맞아서 반품할 때 택배비 6천원 빠지는 거랑 무료반품 쿠폰 조건도 좀 비교해줘',
            '아 미친 카톡으로 친구한테 카카오페이 송금 잘못 보냈는데 아직 안 받았으면 취소 바로 되나?',
            '그럼 쓱배송은 빼고 백화점 픽업 상품만 남겨서 쓱페이로 바로 결제 진행해줘',
        ):
            for bad_action in (
                {'tool': 'web_session', 'site': 'naver_booking'},
                {'tool': 'web_session', 'site': 'catchtable'},
                {'tool': 'dining_heyyumi', 'venue': '오늘 날씨'},
                {'tool': 'watch_create', 'site': 'naver_booking'},
            ):
                self.assertIsNone(
                    agent_chat.validate_agent_action(bad_action, prompt=non_booking_prompt),
                    msg=f'Leaked {bad_action} on {non_booking_prompt!r}',
                )

        # Critical #2: shopping sentences with product/category words (네일, 파스타, 호텔 수건) route to retail, never naver_booking
        self.assertEqual(
            agent_chat.validate_agent_action(
                {'tool': 'web_session', 'site': 'naver_booking'},
                prompt='올리브영 네일 스티커 세일 재고 있나 봐줘',
            ),
            {'tool': 'web_session', 'site': 'oliveyoung'},
        )
        self.assertEqual(
            agent_chat.validate_agent_action(
                {'tool': 'web_session', 'site': 'naver_booking'},
                prompt='쿠팡에서 파스타 소스 한 박스 시켜줘',
            ),
            {'tool': 'web_session', 'site': 'coupang'},
        )
        self.assertEqual(
            agent_chat.validate_agent_action(
                {'tool': 'web_session'},
                prompt='파스타 면 한 박스 시켜야 쓰겠는데',
            ),
            {'tool': 'web_session', 'site': 'naver_shopping'},
        )

        # Exhaustive check across the Layer-2 scenario catalog when present:
        catalog_path = SERVER.parent / 'scripts' / 'pobi_scenarios_layer2.json'
        if catalog_path.is_file():
            catalog = json.loads(catalog_path.read_text(encoding='utf-8'))
            for sc in catalog['scenarios']:
                forbid = set((sc.get('expect_layer2') or {}).get('forbid_sites') or [])
                if 'naver_booking' not in forbid:
                    continue
                last_turn = (sc.get('turns') or [''])[-1]
                res = agent_chat.validate_agent_action(
                    {'tool': 'web_session', 'site': 'naver_booking'},
                    prompt=last_turn,
                )
                self.assertNotIn(
                    (res or {}).get('site'),
                    forbid,
                    msg=f"Scenario {sc['id']} leaked forbidden site {res} on {last_turn!r}",
                )

    def test_r1_dining_booking_preserved_with_food_or_store_homographs_and_balanced_blocks(self):
        # 10 "must keep" reservation prompts (R1 7 prompts + 3 extended homograph/landmark prompts)
        must_keep = [
            (
                '알리오올리오 파스타 맛집 예약해줘',
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '알리오올리오 파스타'},
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '알리오올리오 파스타'},
            ),
            (
                '캐치테이블에서 알리오올리오 저녁 7시 2명 예약해줘',
                {'tool': 'dining_catchtable', 'venue': '알리오올리오', 'party': 2},
                {'tool': 'dining_catchtable', 'venue': '알리오올리오', 'party': 2},
            ),
            (
                '캐치테이블에서 알리오올리오 저녁 7시 2명 예약해줘',
                {'tool': 'web_session', 'site': 'catchtable', 'query': '알리오올리오'},
                {'tool': 'web_session', 'site': 'catchtable', 'query': '알리오올리오'},
            ),
            (
                '생크림 케이크 맛집 토요일 2명 예약해줘',
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '생크림 케이크 맛집'},
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '생크림 케이크 맛집'},
            ),
            (
                '당근케이크 유명한 카페 토요일 예약해줘',
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '당근케이크 카페'},
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '당근케이크 카페'},
            ),
            (
                '토요일 저녁 알리오올리오 2명 예약해줘',
                {'tool': 'dining_heyyumi', 'venue': '알리오올리오'},
                {'tool': 'dining_heyyumi', 'venue': '알리오올리오'},
            ),
            (
                '크림파스타 맛집 예약해줘',
                {'tool': 'web_session'},
                {'tool': 'web_session', 'site': 'naver_booking'},
            ),
            (
                '테무진 양갈비 맛집 금요일 3명 예약해줘',
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '테무진 양갈비'},
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '테무진 양갈비'},
            ),
            (
                '광명 이케아 근처 파스타 맛집 저녁 7시 2명 예약해줘',
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '광명 파스타 맛집'},
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '광명 파스타 맛집'},
            ),
            (
                '예약 시간 바뀐 거 일행한테 알리고 강남 미용실 네이버 예약해줘',
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '강남 미용실'},
                {'tool': 'web_session', 'site': 'naver_booking', 'query': '강남 미용실'},
            ),
        ]
        for prompt, raw_action, expected in must_keep:
            self.assertEqual(
                agent_chat.validate_agent_action(raw_action, prompt=prompt),
                expected,
                msg=f'R1 regression: dropped booking action on {prompt!r}',
            )

        # Balanced 10 "must block / remap" commerce & non-booking prompts
        must_not_book = [
            ('당근에서 아이패드 사려고', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('크림에서 조던 시세 봐줘', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('알리에서 케이블 주문', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('테무에서 수납함 주문하려고', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('옥션에서 생수 2L 최저가 주문', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('아마존에서 영양제 직구 배송비 얼마야', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('야놀자로 내일 체크인인 가평 풀빌라 잡았는데 지금 취소하면 위약금 몇 프로나 떼여?', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('여기어때에서 부산 해운대 호텔 예약했는데 오늘 오후 3시 체크인인데도 문자가 안 와', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('수리 예약은 아직 잡지 말고 배터리 가격만 알려줘', {'tool': 'web_session', 'site': 'naver_booking'}, None),
            ('겨울용 수분크림 최저가 비교해줘', {'tool': 'web_session', 'site': 'naver_booking'}, {'tool': 'web_session', 'site': 'naver_shopping'}),
        ]
        for prompt, raw_action, expected in must_not_book:
            self.assertEqual(
                agent_chat.validate_agent_action(raw_action, prompt=prompt),
                expected,
                msg=f'Commerce/non-booking guard failed on {prompt!r}',
            )

    def test_r2_grocery_preserved_for_foods_and_blocked_for_cosmetics_or_other_stores(self):
        must_keep_grocery = [
            '생크림이랑 딸기 새벽배송으로 시켜줘',
            '크림치즈랑 베이글 새벽배송으로 시켜줘',
            '아이스크림이랑 우유 장보기 비교해줘',
            '당근이랑 양파 장보기 비교해줘',
            '알리오올리오 소스랑 파스타 면 새벽배송으로 시켜줘',
            '우리 집 장바구니 쿠팡 컬리 비교해줘',
        ]
        for prompt in must_keep_grocery:
            self.assertEqual(
                agent_chat.validate_agent_action({'tool': 'grocery'}, prompt=prompt),
                {'tool': 'grocery'},
                msg=f'R2 regression: dropped grocery action on food prompt {prompt!r}',
            )

        must_block_grocery = [
            '수분크림이랑 립밤 새벽배송으로 시켜줘',
            '올리브영 장바구니에 넣을 선크림 추천해줘',
            '무신사 장바구니 결제하자',
            '다이소몰 장바구니 꿀템 알려줘',
            '알리에서 케이블 장바구니 담아줘',
            '크림에서 조던 시세랑 장바구니 봐줘',
        ]
        for prompt in must_block_grocery:
            self.assertIsNone(
                agent_chat.validate_agent_action({'tool': 'grocery'}, prompt=prompt),
                msg=f'R2 guard: leaked grocery action on non-grocery prompt {prompt!r}',
            )

    def test_booking_request_survives_a_passing_mention_of_refund_or_cancel_terms(self):
        # Seen 2026-12-06 with the local model: it attached the right booking action and the server dropped it,
        # because the sentence mentioned the terms of the booking (refund, cancel fee) on the way to asking for it.
        web = {'tool': 'web_session', 'site': 'naver_booking'}
        cases = [
            ({'tool': 'dining_catchtable', 'site': 'catchtable', 'query': '오마카세 금요일 2명 20시'},
             '환불 안 되는 거 알아. 오마카세 금요일 8시 2명 예약만 잡아줘'),
            (web, '무료 취소 되는 식당으로 토요일 2명 예약해줘'),
            (web, '위약금 없는 오마카세 금요일 7시 2명 예약해줘'),
            (web, '고객센터 통화 끝나면 갈 파스타집 1시 2명 예약해줘'),
        ]
        for action, prompt in cases:
            kept = agent_chat.validate_agent_action(dict(action), prompt=prompt)
            self.assertIsNotNone(kept, msg=f'booking action dropped on a booking request: {prompt!r}')
            self.assertEqual(kept.get('tool'), action['tool'])

    def test_booking_request_in_everyday_wording_survives_a_store_mentioned_in_passing(self):
        # The store is where the person has been, not where they want to buy. Asking to book in plain words must book.
        web = {'tool': 'web_session', 'site': 'naver_booking'}
        for prompt in (
            '당근에서 만난 분이랑 갈 식당 토요일 예약 좀 해줘',
            '이케아 갔다가 들를 근처 맛집 예약하고 싶어',
            '번개장터 거래 끝나고 갈 미용실 내일 예약할래',
            '이케아 갔다가 들를 근처 맛집 예약하자',
            '이케아 갔다가 들를 근처 맛집 예약 좀 도와줘',
            '번개장터 거래 끝나고 갈 미용실 내일 예약 가능한지 봐줘',
            '이케아 근처 맛집 토요일 2명 예약',
        ):
            kept = agent_chat.validate_agent_action(dict(web), prompt=prompt)
            self.assertEqual((kept or {}).get('site'), 'naver_booking', msg=f'booking dropped: {prompt!r}')

    def test_question_about_refund_or_cancel_terms_still_gets_no_booking_action(self):
        web = {'tool': 'web_session', 'site': 'naver_booking'}
        for prompt in (
            '오마카세 예약 위약금 얼마나 물어?',
            '식당 예약 취소하면 환불해줘야 하는 거 아냐?',
            '미용실 예약금 환불 고객센터 번호 알려줘',
            '예약은 말고 무료 취소 되는 식당만 알려줘',
            '배달 환불 안 해줘서 고객센터에 식당 신고하려는데 예약해줘야 돼?',
            '오마카세 예약해뒀는데 위약금 얼마나 물어?',
            '식당 예약해놨는데 환불 되나?',
            '미용실 예약해야 하는데 무료 취소 되는지 알려줘',
            '오마카세 예약 걸어둔 거 취소하고 환불 받고 싶어',
        ):
            kept = agent_chat.validate_agent_action(dict(web), prompt=prompt)
            self.assertNotIn((kept or {}).get('site'), agent_chat._PLACE_BOOKING_SITES, msg=f'booking site on a question: {prompt!r}')

    def test_r3_exhaustive_catalog_leak_and_retention_rates(self):
        catalog_path = SERVER.parent / 'scripts' / 'pobi_scenarios_layer2.json'
        if not catalog_path.is_file():
            return
        catalog = json.loads(catalog_path.read_text(encoding='utf-8'))
        leak_checked = 0
        leaks: list[str] = []
        place_retention_checked = 0
        place_consult_checked = 0
        place_dropped: list[str] = []
        grocery_retention_checked = 0
        grocery_dropped: list[str] = []

        for sc in catalog['scenarios']:
            sid = sc['id']
            exp = sc.get('expect_layer2') or {}
            kind = exp.get('kind', '')
            last_turn = (sc.get('turns') or [''])[-1]

            forbid = set(exp.get('forbid_sites') or [])
            if 'naver_booking' in forbid:
                leak_checked += 1
                res = agent_chat.validate_agent_action(
                    {'tool': 'web_session', 'site': 'naver_booking'},
                    prompt=last_turn,
                )
                if (res or {}).get('site') in forbid:
                    leaks.append(sid)

            if kind == 'place_booking':
                allowed_sites = set(
                    exp.get('allowed_sites')
                    or ([exp['site']] if exp.get('site') else agent_chat._PLACE_BOOKING_SITES)
                )
                expected_action = exp.get('server_expect_action') or {
                    'tool': 'web_session',
                    'site': exp.get('site') or sorted(allowed_sites)[0],
                }
                kept = agent_chat.validate_agent_action(expected_action, prompt=last_turn)
                if exp.get('require_booking_button'):
                    # The sentence asks to book: the booking action must survive.
                    place_retention_checked += 1
                    if kept is None:
                        place_dropped.append(sid)
                else:
                    # The sentence asks a question about a booking: no button is fine, a wrong site is not.
                    place_consult_checked += 1
                if kept is not None and kept.get('tool') == 'web_session' and kept.get('site') not in allowed_sites:
                    place_dropped.append(f"{sid}:site={kept.get('site')}")

            if kind == 'grocery' and not exp.get('forbid_basket_form'):
                grocery_retention_checked += 1
                kept_g = agent_chat.validate_agent_action({'tool': 'grocery'}, prompt=last_turn)
                if kept_g is None:
                    grocery_dropped.append(sid)

        self.assertGreaterEqual(leak_checked, 130)
        self.assertEqual(leaks, [], msg=f'Booking leaks found: {leaks}')
        self.assertGreaterEqual(place_retention_checked, 7, msg='Place booking retention catalog not populated yet')
        self.assertGreaterEqual(place_consult_checked, 8, msg='Consult place scenarios missing from the catalog')
        self.assertEqual(place_dropped, [], msg=f'Place booking actions dropped or wrong-sited: {place_dropped}')
        self.assertGreaterEqual(grocery_retention_checked, 9)
        self.assertEqual(grocery_dropped, [], msg=f'Grocery actions dropped to None: {grocery_dropped}')

        # Review hardening checks: intermediate object order, instrumental food particles, cosmetic flavors, multi-turn history
        self.assertIsNone(
            agent_chat.validate_agent_action({'tool': 'web_session', 'site': 'naver_booking'}, prompt='크림 조던 시세 봐줘')
        )
        self.assertIsNone(
            agent_chat.validate_agent_action({'tool': 'grocery'}, prompt='알리 멀티탭 장바구니 담아줘')
        )
        self.assertEqual(
            agent_chat.validate_agent_action({'tool': 'grocery'}, prompt='당근으로 주스 만들 당근이랑 사과 장보기 해줘'),
            {'tool': 'grocery'},
        )
        self.assertIsNone(
            agent_chat.validate_agent_action({'tool': 'grocery'}, prompt='딸기 립밤이랑 쌀 선크림 새벽배송 시켜줘')
        )
        follow_up = agent_chat.parse_agent_response(
            json.dumps({'answer': '토요일 저녁 7시로 찾아볼게요.', 'action': {'tool': 'web_session', 'site': 'naver_booking'}}, ensure_ascii=False),
            prompt='거기 토요일 저녁 7시로 잡아줘',
            history=[{'role': 'user', 'text': '강남 파스타 맛집 추천해줘'}],
        )
        self.assertEqual(follow_up['action'], {'tool': 'web_session', 'site': 'naver_booking'})

    def test_reply_with_unescaped_quotes_inside_the_answer_is_not_shown_as_raw_json(self):
        # Shape observed from local gemma4:e4b on 2026-12-06: quoted speech inside "answer" was not escaped.
        broken = '{"answer":"친구분들께 이렇게 보내세요.\n\n"총 42,800원 나왔고 1인당 15,267원이에요"라고 쓰시면 됩니다.","action":null}'
        with self.assertRaises(ValueError):
            json.loads(broken)
        parsed = agent_chat.parse_agent_response(broken, prompt='N빵 정산 멘트 써줘')
        self.assertFalse(parsed['answer'].startswith('{'))
        self.assertIn('"총 42,800원 나왔고 1인당 15,267원이에요"라고', parsed['answer'])
        self.assertIn('보내세요.\n\n"총', parsed['answer'])
        self.assertNotIn('"action"', parsed['answer'])
        self.assertIsNone(parsed['action'])

    def test_reply_with_unescaped_quotes_still_keeps_its_action(self):
        broken = '{"answer":"말씀하신 "우유랑 계란"을 장보기에 담을게요.","action":{"tool":"grocery"}}'
        parsed = agent_chat.parse_agent_response(broken, prompt='우유랑 계란 장봐줘')
        self.assertEqual(parsed['answer'], '말씀하신 "우유랑 계란"을 장보기에 담을게요.')
        self.assertEqual(parsed['action'], {'tool': 'grocery'})

    def test_plain_text_that_only_mentions_braces_is_left_as_it_is(self):
        text = '설정 파일은 {"answer": 값} 처럼 생겼어요. 더 궁금한 점 있으세요?'
        self.assertEqual(agent_chat.parse_agent_response(text), {'answer': text, 'action': None})

    def test_very_long_broken_reply_is_read_without_stalling_the_server(self):
        # A long reply made of many half-finished objects must not make the reader crawl (it took 16s at 46KB).
        import time
        raw = '{"answer":"","action":{' * 2500
        started = time.monotonic()
        parsed = agent_chat.parse_agent_response(raw)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIsNone(parsed['action'])

    def test_broken_reply_after_a_prose_preamble_shows_the_answer_only(self):
        # Shape observed from local gemma4:e4b on 2026-12-06: prose first, then the same answer as broken JSON.
        broken = '고객님, 가능할 수 있습니다.\n\n{"answer": "가게에 "픽업으로 바꿔 주세요"라고 전화해 보세요.", "action":null}'
        parsed = agent_chat.parse_agent_response(broken, prompt='포장 픽업으로 바꿀 수 있나?')
        self.assertEqual(parsed['answer'], '가게에 "픽업으로 바꿔 주세요"라고 전화해 보세요.')
        self.assertIsNone(parsed['action'])

    def test_compact_instructions_say_what_each_tool_is_for(self):
        # Measured 2026-12-06 on local gemma4:e4b: with tool names only, the model chose "grocery" for 1 of 12
        # grocery requests and "events" for 0 of 3. A name is not enough to choose by.
        compact = agent_chat.build_compact_agent_instructions()
        for tool in ('grocery', 'bus_booking', 'rail_korail', 'dining_catchtable', 'web_session',
                     'product_search', 'mini_app', 'events', 'watch_create'):
            with self.subTest(tool=tool):
                self.assertRegex(compact, rf'(?m)^- [a-z_, ]*{tool}[a-z_, ]*: \S')

    def test_compact_instructions_send_a_hair_salon_or_clinic_to_naver_booking_not_to_the_restaurant_tools(self):
        # Seen 2026-12-06 with the local model: "동네 미용실 웨이팅 등록해줘" got dining_catchtable (a restaurant app).
        text = agent_chat.build_compact_agent_instructions(prefs={}, next_bus=None, recent_facts=None)
        dining_line = next(line for line in text.splitlines() if line.startswith('- dining_catchtable'))
        self.assertNotIn('미용실', dining_line)
        self.assertNotIn('카페', dining_line)
        booking_line = next(line for line in text.splitlines() if 'naver_booking' in line and '미용실' in line)
        self.assertIn('병원', booking_line)

    def test_compact_instructions_say_the_events_tool_covers_public_facility_booking(self):
        # Seen 2026-12-07 with the local model: "시립 수영장 자유수영 예약", "공공 체육시설 테니스장 예약" got a web search,
        # and "서울시 공공서비스예약 ... 테니스장" got gov24. The events tool is the one that opens those cards.
        text = agent_chat.build_compact_agent_instructions(prefs={}, next_bus=None, recent_facts=None)
        events_line = next(line for line in text.splitlines() if line.startswith('- events:'))
        self.assertIn('공공서비스예약', events_line)
        self.assertIn('체육시설', events_line)

    def test_compact_instructions_say_when_to_leave_the_action_empty(self):
        compact = agent_chat.build_compact_agent_instructions()
        self.assertRegex(compact, r'질문·상담[^\n]*action=null')

    def test_compact_instructions_keep_custom_sites_and_the_reply_format(self):
        compact = agent_chat.build_compact_agent_instructions(extra_sites={'custom_gym': {'label': '헬스장'}})
        self.assertIn('gov24 | custom_gym)', compact)
        self.assertIn('{"answer":"한국어 답변","action":', compact)

    def test_reply_shape_offers_only_tools_and_sites_the_validator_accepts(self):
        # Measured 2026-12-06: with a free-text tool field the local model wrote "null", "kobus", "kcurly".
        action = agent_chat.build_agent_reply_schema()['properties']['action']['anyOf'][1]
        tools = set(action['properties']['tool']['enum'])
        self.assertLessEqual(tools, agent_chat.ALLOWED_TOOLS)
        self.assertNotIn('mcp_approval', tools)
        self.assertIn('grocery', tools)
        self.assertLessEqual(set(action['properties']['site']['enum']), agent_chat.ALLOWED_SITES)
        self.assertEqual(action['required'], ['tool'])

    def test_reply_shape_keeps_every_value_field_the_app_reads_from_an_action(self):
        props = agent_chat.build_agent_reply_schema()['properties']['action']['anyOf'][1]['properties']
        for field in ('query', 'goal', 'origin', 'destination', 'prompt', 'venue', 'date', 'weekday', 'time', 'party'):
            with self.subTest(field=field):
                self.assertIn(field, props)

    def test_reply_shape_lets_the_model_answer_without_an_action(self):
        schema = agent_chat.build_agent_reply_schema()
        self.assertEqual(schema['required'], ['answer', 'action'])
        self.assertIn({'type': 'null'}, schema['properties']['action']['anyOf'])

    def test_reply_shape_offers_sites_the_owner_added(self):
        schema = agent_chat.build_agent_reply_schema(extra_sites={'custom_gym': {'label': '헬스장'}, 'not_custom': {}})
        sites = schema['properties']['action']['anyOf'][1]['properties']['site']['enum']
        self.assertIn('custom_gym', sites)
        self.assertNotIn('not_custom', sites)


class AgentChatHttpTests(unittest.TestCase):
    def test_http_agent_routes_enforce_auth_role_and_forward_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            db = Ledger(folder / 'ledger.sqlite')
            mobile = db.create_device('iPhone 15 Pro Max', role='mobile')
            dm = db.create_device('Discord DM', role='discord')

            fake_chat = Mock()
            fake_chat.status.return_value = {'connected': False}
            fake_chat.answer_agent.return_value = {
                'answer': 'GPT 비서 안내',
                'action': {'tool': 'rail_korail', 'origin': '서울', 'destination': '부산'},
            }
            fake_gemini = Mock()
            fake_gemini.status.return_value = {'connected': True, 'plan': 'Google AI Ultra'}
            fake_gemini.answer_agent.return_value = {
                'answer': 'Gemini 비서 안내',
                'action': {'tool': 'web_session', 'site': 'catchtable', 'query': '성수동'},
            }

            srv = listener('127.0.0.1', 0, db, threading.Event(), chat=fake_chat, gemini=fake_gemini)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            port = srv.server_address[1]

            def send(path, token=None, body=None):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                headers = {'Content-Type': 'application/json'}
                if token:
                    headers['Authorization'] = f'Bearer {token}'
                conn.request('POST', path, json.dumps(body or {}), headers)
                resp = conn.getresponse()
                data = json.loads(resp.read())
                conn.close()
                return resp.status, data

            payload = {'prompt': '성수동 예약해줘', 'confirm_external': True}
            self.assertEqual(send('/v1/chat/gemini/agent', body=payload)[0], 401)
            self.assertEqual(send('/v1/chat/gemini/agent', token=dm['token'], body=payload)[0], 403)

            with patch('readiness.collect_readiness', return_value=[{'id': 'pobi_chrome', 'ready': True}]):
                st, gdata = send('/v1/chat/gemini/agent', token=mobile['token'], body=payload)
                self.assertEqual(st, 200)
                self.assertEqual(gdata['action']['tool'], 'web_session')

                st2, cdata = send('/v1/chat/agent', token=mobile['token'], body=payload)
                self.assertEqual(st2, 200)
                self.assertEqual(cdata['action']['tool'], 'rail_korail')


class Layer2ToLayer3RoutingTests(unittest.TestCase):
    """Cases the 2026-12-07 Layer-2 → Layer-3 value check found routed wrong (T11-11, L2-07)."""

    def test_existing_booking_change_fee_question_does_not_open_naver_booking(self):
        # T11-11: all three lanes opened naver_booking for a question about moving a booking that exists.
        for prompt in (
            '아 그리고 오후 3시 네이버 미용실 예약도 4시로 미루려면 예약 변경 수수료 물어야 해?',
            '내일 치과 예약 다음 주로 옮기면 수수료 있어?',
            '네이버로 잡은 네일샵 예약 변경 수수료 얼마야?',
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(
                    agent_chat.validate_agent_action({'tool': 'web_session', 'site': 'naver_booking'}, prompt=prompt)
                )

    def test_new_place_booking_still_opens_naver_booking(self):
        # The fee veto must not swallow a plain request to book, even one that mentions the fee terms.
        for prompt in (
            '오후 3시 네이버 미용실 예약해줘',
            '변경 수수료 있어도 괜찮으니 토요일 2시 미용실 예약해줘',
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(
                    agent_chat.validate_agent_action({'tool': 'web_session', 'site': 'naver_booking'}, prompt=prompt),
                    {'tool': 'web_session', 'site': 'naver_booking'},
                )

    def test_named_shop_wins_over_generic_naver_shopping(self):
        # L2-07: local_e4b proposed naver_shopping although the owner named Olive Young.
        prompt = '올리브영 세일 기간이라 립밤이랑 수분크림 재고 있나 봐줘'
        kept = agent_chat.validate_agent_action(
            {'tool': 'web_session', 'site': 'naver_shopping', 'query': '올리브영 립밤 수분크림'}, prompt=prompt
        )
        self.assertEqual(kept['site'], 'oliveyoung')
        for prompt, site in (
            ('다이소 수납함 재고 있나 봐줘', 'daisomall'),
            ('무신사에서 패딩 세일하는지 봐줘', 'musinsa'),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(
                    agent_chat.validate_agent_action({'tool': 'web_session', 'site': 'naver_shopping'}, prompt=prompt)['site'],
                    site,
                )

    def test_naver_shopping_kept_when_owner_names_no_shop_or_asks_to_compare(self):
        for prompt in ('립밤 최저가 찾아줘', '올리브영이랑 네이버 쇼핑 가격 비교해줘'):
            with self.subTest(prompt=prompt):
                self.assertEqual(
                    agent_chat.validate_agent_action({'tool': 'web_session', 'site': 'naver_shopping'}, prompt=prompt)['site'],
                    'naver_shopping',
                )


if __name__ == '__main__':
    unittest.main()
