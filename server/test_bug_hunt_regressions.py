"""Deterministic regression tests for Pobi / pobi-mobile bug hunt fixes."""
from datetime import datetime
import http.client
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import agent_chat  # noqa: E402
from agent_memory import KST, AgentMemory  # noqa: E402
from briefing import BriefingManager  # noqa: E402
from custom_sites import validate_custom_site_input  # noqa: E402
from free_chat import contains_sensitive_text  # noqa: E402
from kakao_notify import NotificationHub  # noqa: E402
from ledger import LedgerError  # noqa: E402
from mini_apps import (  # noqa: E402
    MiniAppManager,
    _coerce_int,
    _coerce_llm_candidate,
    _sanitize_state,
    contains_miniapp_sensitive_text,
)
from readiness import collect_readiness  # noqa: E402
from reservation_ledger import ReservationLedger, detect_schedule_conflicts  # noqa: E402
from subscription_chat import SubscriptionChat  # noqa: E402
from watch_jobs import WatchManager, compute_next_check_at  # noqa: E402
from web_session import (  # noqa: E402
    WebSessionManager,
    _parse_korean_time_24h,
    analyze_naver_shopping_observation,
    analyze_rail_observation,
    classify_url_safety,
)


def _public_dns(host, port, type=None):  # noqa: A002
    import socket

    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]


class _MutableWebDriver:
    def __init__(self):
        self.state = {
            'url': 'https://msearch.shopping.naver.com/',
            'title': '네이버 쇼핑',
            'excerpt': '정상 화면',
            'gate': None,
            'buttons': [],
            'inputs': [],
            'screenshot_b64': 'FAKEJPEG',
        }
        self._parent_url = None

    def is_running(self):
        return True

    def open_url(self, url, goal=''):
        return dict(self.state)

    def observe(self):
        return dict(self.state)

    def back_tab(self):
        return None

    def click(self, tid, guard=None):
        return dict(self.state)

    def fill(self, tid, value, *, submit=False, guard=None):
        return dict(self.state)

    def close_tab(self):
        return True


class ServerBugHuntRegressions(unittest.TestCase):
    def test_gate_precedence_blocks_screenshots_when_captcha_on_login_or_payment(self):
        with tempfile.TemporaryDirectory() as tmp:
            drv = _MutableWebDriver()
            mgr = WebSessionManager(Path(tmp) / 'WebSessionBrowser', ip_resolver=_public_dns, driver=drv)

            # Payment page with embedded CAPTCHA must stay gate='payment' with screenshot_b64=None
            drv.state = {
                'url': 'https://order.pay.naver.com/order/checkout',
                'title': '결제',
                'excerpt': '카드결제 확인 · 보안문자 입력',
                'gate': 'captcha',
                'hasCc': True,
                'hasCaptcha': True,
                'buttons': [],
                'inputs': [],
                'screenshot_b64': 'SECRET_PAY_SHOT',
            }
            pay_obs = mgr.run('observe', {}, 'dev-1')
            self.assertEqual(pay_obs['gate'], 'payment')
            self.assertIsNone(pay_obs['screenshot_b64'])

            # Login page with CAPTCHA text must stay gate='login' with screenshot_b64=None
            drv.state = {
                'url': 'https://nid.naver.com/nidlogin.login',
                'title': '로그인',
                'excerpt': '보안문자를 입력해 주세요',
                'gate': 'captcha',
                'hasPassword': True,
                'hasCaptcha': True,
                'buttons': [],
                'inputs': [],
                'screenshot_b64': 'SECRET_LOGIN_SHOT',
            }
            login_obs = mgr.run('observe', {}, 'dev-1')
            self.assertEqual(login_obs['gate'], 'login')
            self.assertIsNone(login_obs['screenshot_b64'])

            # Unredacted excerpt triggers payment gate BEFORE CVC/card redaction masks it
            drv.state = {
                'url': 'https://example.com/step',
                'title': '확인',
                'excerpt': '주문서 CVC 번호 입력 후 완료',
                'gate': None,
                'hasCc': False,
                'buttons': [],
                'inputs': [],
                'screenshot_b64': 'RAW_CVC_SHOT',
            }
            cvc_obs = mgr.run('observe', {}, 'dev-1')
            self.assertEqual(cvc_obs['gate'], 'payment')
            self.assertIsNone(cvc_obs['screenshot_b64'])

            # clear_cookies resets both naver_logged_in and kakao_logged_in
            mgr._save_meta({'last_cleared_at': None, 'confirmed_hosts': {}, 'naver_logged_in': True, 'kakao_logged_in': True})
            mgr.run('clear_cookies', {}, 'dev-1')
            meta = mgr._load_meta()
            self.assertFalse(meta['naver_logged_in'])
            self.assertFalse(meta['kakao_logged_in'])

    def test_untruncated_button_classification_and_ssrf_payment_subdomains(self):
        self.assertEqual(classify_url_safety('https://device.tailnet.ts.net/'), 'blocked')
        self.assertEqual(classify_url_safety('https://api.service.internal/'), 'blocked')
        self.assertEqual(classify_url_safety('https://pay.toss.im/v1/confirm'), 'payment')
        self.assertEqual(classify_url_safety('https://checkout.coupang.com/order/1'), 'payment')

        with tempfile.TemporaryDirectory() as tmp:
            drv = _MutableWebDriver()
            mgr = WebSessionManager(Path(tmp) / 'WebSessionBrowser', ip_resolver=_public_dns, driver=drv)
            long_label = 'X' * 52 + ' 결제 진행하기'
            drv.state = {
                'url': 'https://example.com/item',
                'title': '상품 확인',
                'excerpt': '옵션 확인',
                'gate': None,
                'buttons': [{'id': 7, 'label': long_label}],
                'inputs': [],
                'screenshot_b64': None,
            }
            obs = mgr.run('observe', {}, 'dev-1')
            btn = obs['buttons'][0]
            self.assertTrue(btn['payment'])
            self.assertTrue(btn['commit'])

    def test_rail_maejin_imbak_korean_duration_and_shopping_offer_fixes(self):
        # '매진임박' must remain bookable='full_seat', not sold_out!
        raw_rail = {
            'url': 'https://www.korail.com/ticket/search',
            'rail_rows': [
                {'train': 'KTX 012', 'departure': '08:00', 'arrival': '10:30', 'standard': '예약가능', 'first': '매진', 'waitlist': '마감'},
                {'train': 'KTX 014', 'departure': '14:20', 'arrival': '16:50', 'standard': '매진임박', 'first': '매진', 'waitlist': '마감'},
            ],
        }
        rail = analyze_rail_observation(raw_rail, 'www.korail.com', '코레일', '', [], goal='14:00 이후')
        self.assertIsNotNone(rail)
        self.assertEqual(rail['status'], 'available')
        self.assertEqual(rail['alternatives'][0]['train'], 'KTX 014')

        # Duration "2시간" must not be misparsed as 02:00 clock time!
        self.assertEqual(_parse_korean_time_24h('주차 2시간 무료 · 오후 6시 30분 예약'), '18:30')

        # Shipping / point fee must not be parsed as product price; ad-only list yields best_offer=None
        shop = analyze_naver_shopping_observation(
            {},
            'msearch.shopping.naver.com',
            '네이버 쇼핑',
            '세제',
            [
                {'id': 1, 'label': '광고 파워링크 배송비 3,000원 무료아님'},
                {'id': 2, 'label': '스마트스토어 세제 배송비 3,000원 12,000원'},
            ],
        )
        self.assertEqual(shop['best_offer']['price_krw'], 12000)

        ad_only = analyze_naver_shopping_observation(
            {},
            'msearch.shopping.naver.com',
            '네이버 쇼핑',
            '세제',
            [{'id': 1, 'label': '광고 파워링크 세제 15,900원'}],
        )
        self.assertIsNone(ad_only['best_offer'])

    def test_kakao_agent_routing_and_persistent_steers(self):
        self.assertEqual(
            agent_chat.validate_agent_action({'tool': 'web_session', 'site': '카카오예약', 'party': '3'}),
            {'tool': 'web_session', 'site': 'kakao_booking', 'party': 3},
        )
        self.assertIsNone(
            agent_chat.validate_agent_action({'tool': 'web_session', 'site': 'evil.invalid'}),
        )
        # Superscript unicode digit must not 500
        self.assertEqual(
            agent_chat.validate_agent_action({'tool': 'dining_heyyumi', 'venue': '성수', 'party': '²'}),
            {'tool': 'dining_heyyumi', 'venue': '성수'},
        )

        with tempfile.TemporaryDirectory() as tmp:
            drv = _MutableWebDriver()
            gemini = Mock()
            client = Mock()
            client.status.return_value = {'connected': True}
            seen_prompts = []

            def fake_ai(instructions, prompt):
                seen_prompts.append(prompt)
                if len(seen_prompts) == 1:
                    return json.dumps({'decision': 'click', 'target_id': 1, 'reason': '다음'})
                return json.dumps({'decision': 'needs_user', 'reason': '완료'})

            client.answer_with_instructions.side_effect = fake_ai
            gemini._client.return_value = client
            mgr = WebSessionManager(Path(tmp) / 'WebSessionBrowser', gemini=gemini, ip_resolver=_public_dns, driver=drv)
            drv.state['buttons'] = [{'id': 1, 'label': '다음 단계'}]
            obs = mgr.run('open', {'site': 'naver_shopping', 'goal': '세제 검색'}, 'dev-1')
            mgr.run('steer', {'note': '창가 자리 우선'}, 'dev-1')
            mgr.run('act', {'kind': 'auto_loop', 'snapshot_id': obs['snapshot_id'], 'goal': '세제 검색', 'max_steps': 2}, 'dev-1')
            self.assertGreaterEqual(len(seen_prompts), 2)
            self.assertIn('창가 자리 우선', seen_prompts[1])
            mgr.run('open', {'site': 'kakao_booking', 'goal': '새 작업'}, 'dev-1')
            self.assertEqual(mgr._consume_steer(), [])

    def test_free_chat_korean_compounds_and_mini_app_hardening(self):
        self.assertIsNotNone(contains_sensitive_text('OTP번호 123456 알려줘'))
        self.assertIsNotNone(contains_sensitive_text('카드CVV 999'))
        self.assertIsNotNone(contains_sensitive_text('내 키 sk-proj-abcdefghijklmnop'))
        self.assertIsNotNone(contains_miniapp_sensitive_text('OTP번호 123456'))
        self.assertIsNotNone(contains_miniapp_sensitive_text('카드CVV 999'))
        self.assertIsNotNone(contains_miniapp_sensitive_text('sk-proj-abcdefghijklmnop'))

        with self.assertRaises(LedgerError) as card_err:
            _sanitize_state({'n': 4111111111111111})
        self.assertEqual(card_err.exception.status, 400)

        with self.assertRaises(LedgerError) as nan_err:
            _sanitize_state({'x': float('nan')})
        self.assertEqual(nan_err.exception.status, 400)

        deep = {'a': 1}
        for _ in range(22):
            deep = {'nested': deep}
        with self.assertRaises(LedgerError) as depth_err:
            _sanitize_state(deep)
        self.assertEqual(depth_err.exception.status, 400)

        self.assertEqual(_coerce_int('60000.00', 0), 60000)
        self.assertEqual(_coerce_int('60,000원 (3인)', 0), 60000)

        coerced = _coerce_llm_candidate({
            'title': '가' * 80,
            'description': '나' * 200,
            'blocks': [{'type': 'comparison_table', 'title': '비교', 'columns': ['A', 'B'], 'rows': [['항목', 0]]}],
        }, 'test')
        self.assertLessEqual(len(coerced['title']), 48)
        self.assertLessEqual(len(coerced['description']), 140)
        self.assertEqual(coerced['blocks'][0]['rows'][0][1], '0')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Corrupt mini_apps JSON backed up cleanly
            store_path = root / 'mini_apps.json'
            store_path.write_text('{bad json', encoding='utf-8')
            mgr = MiniAppManager(root)
            self.assertEqual(mgr.list_apps()['apps'], [])
            self.assertTrue(root.joinpath('mini_apps.json.corrupt').is_file())

            # export_template succeeds even when state is near 16KB
            app = mgr.generate({'template_id': 'naver_outing_pack'})
            mgr.update_state({'id': app['id'], 'state': {'notes': '가' * 4500}})
            exported = mgr.export_template({'id': app['id']})
            self.assertEqual(exported['format'], 'pobi-miniapp-v1')

    def test_kakao_notify_watch_briefing_memory_ledger_custom_readiness_regressions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Corrupt token refresh clears token and records error; re-auth preserves working key
            calls = []

            def fake_post(url, data, headers=None):
                calls.append((url, data))
                return 400, {'error': 'invalid_grant', 'error_code': 'KOE322'}

            hub = NotificationHub(
                root,
                local_port=18874,
                http_post=fake_post,
                browser_opener=lambda _: True,
                mac_notifier=lambda t, b: False,
            )
            hub._save_locked({
                'rest_api_key': 'working_key_1234567890abcdef',
                'access_token': 'old_tok',
                'refresh_token': 'old_ref',
                'expires_at': 100.0,
            })
            # Re-auth with another key must not clobber working_key before callback succeeds
            hub.start_auth({'rest_api_key': 'temporary_typo_key_1234567890'})
            self.assertEqual(hub._load_locked()['rest_api_key'], 'working_key_1234567890abcdef')

            sent = hub.send_kakao_memo('제목', '본문')
            self.assertFalse(sent)
            st = hub.status()
            self.assertFalse(st['kakao_connected'])
            self.assertIsNotNone(st['last_error'])

            # Empty preferred_areas=[] persists across reloads
            mem = AgentMemory(root)
            mem.update_prefs({'preferred_areas': []})
            self.assertEqual(mem.get_prefs()['preferred_areas'], [])

            # Invalid port returns HTTP 400 (LedgerError), never 500 ValueError
            with self.assertRaises(LedgerError) as port_err:
                validate_custom_site_input('https://example.com:99999')
            self.assertEqual(port_err.exception.status, 400)

            # Readiness rejects invalid POBI_OPENCLAW_PORT
            items = collect_readiness(root, env={'POBI_OPENCLAW_PORT': '80@evil.com'}, adb_probe=lambda: [], openclaw_probe=lambda p: p == '18789')
            claw_web = next(i for i in items if i['id'] == 'openclaw_web')
            self.assertTrue(claw_web['ready'])

            # Failed notification in WatchManager does NOT mark last_notified_state
            drv = _MutableWebDriver()
            drv.state['buttons'] = [{'id': 1, 'label': '예매 확정', 'commit': True}]
            ws = WebSessionManager(root / 'WebSessionBrowser', ip_resolver=_public_dns, driver=drv)
            mem.update_prefs({'notify_channel': 'local'})
            watches = WatchManager(root, memory=mem, web_session=ws, notifier=hub)
            w = watches.create({'site': 'kobus', 'origin': '서울', 'destination': '부산', 'date': '2026-12-10', 'time': '18:00', 'weekday': '목요일'})
            probed = watches.check_now(w['id'], now=datetime(2026, 12, 4, 9, 0, tzinfo=KST))
            self.assertEqual(probed['state'], 'ready_for_approval')
            self.assertIsNone(probed.get('last_notified_state'))

            # Corrupt schedule fields in compute_next_check_at never crash
            nxt = compute_next_check_at({'schedule_kind': 'monthly', 'day_of_month': None, 'run_hour_kst': 'bad'}, now=datetime(2026, 12, 4, 9, 0, tzinfo=KST))
            self.assertIsInstance(nxt, datetime)

            # Briefing reads watch 'title' cleanly and SubscriptionChat.generate_structured wraps PlanError
            bm = BriefingManager(root, memory=mem, watches=watches)
            digest = bm.build_today(now=datetime(2026, 12, 4, 9, 0, tzinfo=KST))
            self.assertEqual(digest['urgent_ready'][0]['title'], w['title'])

            # Empty conflict id does not collapse keys
            conflicts = detect_schedule_conflicts([
                {'id': '', 'kind': 'dining', 'title': '식당 A', 'start_at': '2026-12-05T18:00:00+09:00'},
                {'id': '', 'kind': 'dining', 'title': '식당 B', 'start_at': '2026-12-05T18:30:00+09:00'},
            ])
            self.assertEqual(len(conflicts), 1)

            # SubscriptionChat.generate_structured translates PlanError to LedgerError
            from chatgpt_plan import PlanError  # noqa: E402
            sub = SubscriptionChat(root, 'chatgpt')
            mock_cli = Mock()
            mock_cli.status.side_effect = PlanError(401, 'auth expired')
            sub._client = lambda: mock_cli
            with self.assertRaises(LedgerError):
                sub.generate_structured('inst', 'prompt')


if __name__ == '__main__':
    unittest.main()
