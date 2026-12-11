"""Integration tests for Stage 4 HTTP endpoints, non-blocking gate_status, cookies, cross-origin stop, and exporter hygiene."""
import http.client
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from agent_chat import build_agent_instructions, validate_agent_action  # noqa: E402
from agent_memory import AgentMemory, get_site_playbook  # noqa: E402
from custom_sites import CustomSiteStore  # noqa: E402
from ledger import Ledger, LedgerError  # noqa: E402
from service import listener  # noqa: E402
from web_session import (  # noqa: E402
    _INSPECT_DOM_JS,
    WebSessionManager,
    _classify_button,
    analyze_rail_observation,
    playwright_available,
    resolve_chrome_executable,
)


class _FakeDriver:
    def __init__(self):
        self.running = True
        self.cleared = 0
        self.focused = 0
        self.observe_calls = 0
        self.observe_light_calls = 0
        self.state = {
            'url': 'https://ohou.se/',
            'title': '오늘의집',
            'excerpt': '인테리어 쇼핑',
            'gate': None,
            'buttons': [{'id': 0, 'label': '검색'}],
            'inputs': [],
            'screenshot_b64': 'FAKEJPG',
        }

    def is_running(self):
        return self.running

    def open_url(self, url):
        self.running = True
        return dict(self.state, url=url)

    def observe(self):
        self.observe_calls += 1
        return dict(self.state)

    def observe_light(self):
        self.observe_light_calls += 1
        return {**self.state, 'screenshot_b64': None, 'running': self.running}

    def click(self, target_id, guard=None):
        return dict(self.state)

    def fill(self, target_id, value, *, submit=False, guard=None):
        return dict(self.state)

    def focus_window(self):
        self.focused += 1
        return {'focused': True}

    def clear_cookies(self):
        self.cleared += 1
        return {'cleared': True}

    def close_tab(self):
        self.running = False
        return True


def _public_dns(host, port, type=socket.SOCK_STREAM):  # noqa: A002
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]


class Stage4IntegrationTests(unittest.TestCase):
    def test_nonblocking_gate_status_clear_cookies_and_cross_origin_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            memory = AgentMemory(root)
            memory.update_prefs({'assistant_tone': 'friendly', 'assistant_name': '비서알파', 'session_ttl_days': 7})
            custom = CustomSiteStore(root, resolver=_public_dns)
            added = custom.add_site({'url': 'https://shop.example.com/item', 'label': '예제샵'})

            driver = _FakeDriver()
            gemini = Mock()
            client = Mock()
            client.status.return_value = {'connected': True}
            gemini._client.return_value = client
            mgr = WebSessionManager(root / 'WebSessionBrowser', gemini=gemini, memory=memory, custom_sites=custom, ip_resolver=_public_dns, driver=driver)

            obs = mgr.run('open', {'site': added['id']}, 'dev-1')
            self.assertEqual(obs['host'], 'shop.example.com')

            # B4: gate_status returns lightweight dict without screenshot and returns cached when lock held.
            driver.state['gate'] = 'login'
            driver.state['url'] = 'https://nid.naver.com/login'
            gs = mgr.run('gate_status', {}, 'dev-1')
            self.assertEqual(gs['gate'], 'login')
            self.assertNotIn('screenshot_b64', gs)
            self.assertEqual(driver.observe_light_calls, 1)

            with mgr._lock:
                cached_gs = mgr.get_gate_status()
            self.assertTrue(cached_gs['cached'])
            self.assertEqual(cached_gs['gate'], 'login')

            # clear_cookies wipes confirmed hosts and notifies driver.
            cleared = mgr.run('clear_cookies', {}, 'dev-1')
            self.assertTrue(cleared['cleared'])
            self.assertEqual(driver.cleared, 1)

            # cross-origin jump stops auto_loop safely.
            driver.state = {
                'url': 'https://shop.example.com/item',
                'title': '예제샵',
                'excerpt': '상품 목록',
                'gate': None,
                'buttons': [{'id': 0, 'label': '외부 링크'}],
                'inputs': [],
                'screenshot_b64': 'FAKEJPG',
            }
            obs2 = mgr.run('open', {'site': added['id']}, 'dev-1')
            client.answer_with_instructions.return_value = json.dumps({
                'decision': 'click', 'target_id': 0, 'value': None, 'reason': '이동',
            })
            driver.click = lambda _tid, guard=None: {
                'url': 'https://other-external.example.net/',
                'title': '외부',
                'excerpt': '다른 사이트',
                'gate': None,
                'buttons': [],
                'inputs': [],
                'screenshot_b64': 'JPG',
            }
            loop_res = mgr.run('act', {'kind': 'auto_loop', 'snapshot_id': obs2['snapshot_id'], 'goal': '상품 찾기', 'site': added['id']}, 'dev-1')
            self.assertTrue(loop_res['cross_origin'])

            # Commerce playbook & assistant tone/name instruction checks.
            self.assertIn('절대 삭제하거나 수량을 바꾸지 말고', get_site_playbook('coupang'))
            inst = build_agent_instructions(prefs=memory.get_prefs(), extra_sites=custom.get_map())
            self.assertIn('비서알파', inst)
            self.assertIn('반말', inst)
            self.assertIsNotNone(validate_agent_action({'tool': 'web_session', 'site': added['id']}, extra_sites=custom.get_map()))

    def test_http_routes_sites_gate_status_focus_clear_and_briefing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Ledger(str(root / 'tasks.sqlite'))
            code = db.issue_pair_code()
            token = db.pair(code, 'iPhone 15')['token']
            discord_token = db.create_device('Discord', role='discord')['token']

            custom = CustomSiteStore(root, resolver=_public_dns)
            driver = _FakeDriver()
            mgr = WebSessionManager(root / 'WebSessionBrowser', custom_sites=custom, ip_resolver=_public_dns, driver=driver)
            server = listener('127.0.0.1', 0, db, Mock(), web_session=mgr, custom_sites=custom)
            import threading
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            port = server.server_address[1]
            try:
                def call(method, path, body=None, tok=token):
                    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                    headers = {'Authorization': f'Bearer {tok}'}
                    raw = None
                    if body is not None:
                        headers['Content-Type'] = 'application/json'
                        raw = json.dumps(body).encode('utf-8')
                    conn.request(method, path, body=raw, headers=headers)
                    resp = conn.getresponse()
                    data = json.loads(resp.read().decode('utf-8'))
                    conn.close()
                    return resp.status, data

                st, res_sites = call('GET', '/v1/web-session/sites')
                self.assertEqual(st, 200)
                self.assertGreaterEqual(len(res_sites['sites']), 18)

                st, added = call('POST', '/v1/web-session/sites_add', {'url': 'ohou.se', 'label': '오늘의집'})
                self.assertEqual(st, 200)
                sid = added['site']['id']

                st, gs = call('GET', '/v1/web-session/gate_status')
                self.assertEqual(st, 200)
                self.assertIn('gate', gs)

                st, focused = call('POST', '/v1/web-session/focus', {})
                self.assertEqual(st, 200)
                self.assertTrue(focused['focused'])

                st, cleared = call('POST', '/v1/web-session/clear_cookies', {})
                self.assertEqual(st, 200)
                self.assertTrue(cleared['cleared'])

                st, deleted = call('POST', '/v1/web-session/sites_delete', {'id': sid})
                self.assertEqual(st, 200)
                self.assertTrue(deleted['deleted'])

                st, br = call('GET', '/v1/briefing/today')
                self.assertEqual(st, 200)
                self.assertIn('lines', br)
                self.assertFalse(br['dismissed'])

                st, dis = call('POST', '/v1/briefing/dismiss', {})
                self.assertEqual(st, 200)
                self.assertTrue(dis['dismissed'])

                # Discord role is rejected on mobile-only briefing/web_session routes (403).
                st_disc, _ = call('GET', '/v1/briefing/today', tok=discord_token)
                self.assertEqual(st_disc, 403)
            finally:
                server.shutdown()
                server.server_close()

    def test_gate_status_returns_cached_on_transient_driver_error_and_subdomain_logged_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = CustomSiteStore(root, resolver=_public_dns)
            added = custom.add_site({'url': 'ohou.se', 'label': '오늘의집'})

            class _FlakyLightDriver(_FakeDriver):
                def __init__(self):
                    super().__init__()
                    self.raise_on_light = True

                def observe_light(self):
                    if self.raise_on_light:
                        raise RuntimeError('Execution context was destroyed during navigation')
                    return super().observe_light()

            driver = _FlakyLightDriver()
            mgr = WebSessionManager(root / 'WebSessionBrowser', custom_sites=custom, ip_resolver=_public_dns, driver=driver)
            mgr.run('open', {'site': added['id']}, 'mobile-1')
            # Simulate redirect onto a subdomain before observing.
            driver.state['url'] = 'https://store.ohou.se/cart'
            obs = mgr.run('observe', {}, 'mobile-1')
            self.assertEqual(obs['host'], 'store.ohou.se')

            # Subdomain confirmation (store.ohou.se) marks ohou.se logged_in=True, without leaking to naver.com shared hosts.
            sites = {s['id']: s for s in mgr.run('sites', {}, 'mobile-1')['sites']}
            self.assertTrue(sites[added['id']]['logged_in'])

            # Transient Playwright navigation error in observe_light must return cached 200 payload instead of 500.
            mgr._last_gate = 'captcha'
            mgr._last_host = 'store.ohou.se'
            gs = mgr.run('gate_status', {}, 'mobile-1')
            self.assertEqual(gs, {'running': True, 'gate': 'captcha', 'host': 'store.ohou.se', 'cached': True})

    def test_korail_sold_out_reason_next_train_and_pre_checkout_screenshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class _KorailDriver(_FakeDriver):
                def __init__(self):
                    super().__init__()
                    self.step = 'list'
                    self._last_url = 'https://www.korail.com/ticket/search/general'

                def open_url(self, url):
                    self.running = True
                    self.step = 'list'
                    self._last_url = url
                    return self.observe()

                def observe(self):
                    if self.step == 'pre_checkout':
                        return {
                            'url': 'https://www.korail.com/ticket/reservation/confirm',
                            'title': '코레일 예매 앞단 · 운임 및 좌석 확인',
                            'excerpt': 'KTX 015 서울(08:35) → 부산(11:10) 일반실 5호차 12A 59,800원 결제 직전',
                            'gate': None,
                            'buttons': [
                                {'id': 10, 'label': '결제 진행하기', 'commit': True, 'payment': True},
                            ],
                            'inputs': [],
                            'screenshot_b64': 'KORAIL_PRECHECKOUT_SHOT',
                        }
                    return {
                        'url': self._last_url,
                        'title': '코레일 승차권 예매 · 서울 → 부산',
                        'excerpt': '08:05 KTX 011 일반실 매진 특실 매진 · 08:35 KTX 015 일반실 예약가능',
                        'gate': None,
                        'buttons': [
                            {'id': 1, 'label': 'KTX 015 (08:35) 일반실 선택'},
                            {'id': 2, 'label': 'KTX-산천 019 (09:10) 일반실 선택'},
                        ],
                        'inputs': [],
                        'rail_rows': [
                            {
                                'train': 'KTX 011',
                                'departure': '08:05',
                                'arrival': '10:40',
                                'standard': '매진',
                                'first': '매진',
                                'waitlist': '마감',
                                'fare': '59,800원',
                                'bookButtonId': None,
                            },
                            {
                                'train': 'KTX 015',
                                'departure': '08:35',
                                'arrival': '11:10',
                                'standard': '예약가능',
                                'first': '매진',
                                'waitlist': '마감',
                                'fare': '59,800원',
                                'bookButtonId': 1,
                            },
                        ],
                        'screenshot_b64': 'KORAIL_LIST_SHOT',
                    }

                def click(self, target_id, guard=None):
                    self.step = 'pre_checkout'
                    return self.observe()

            mgr = WebSessionManager(root / 'WebSessionBrowser', ip_resolver=_public_dns, driver=_KorailDriver())
            obs1 = mgr.run('open', {'site': 'korail', 'query': '08:05 서울 부산'}, 'mobile-1')
            self.assertEqual(obs1['screenshot_b64'], 'KORAIL_LIST_SHOT')
            rail1 = obs1['rail_analysis']
            self.assertEqual(rail1['status'], 'sold_out')
            self.assertIn('08:05 KTX 011', rail1['sold_out_reason'])
            self.assertEqual(rail1['next_available']['train'], 'KTX 015')
            self.assertEqual(rail1['next_available']['button_id'], 1)

            act = mgr.run('act', {'kind': 'click', 'snapshot_id': obs1['snapshot_id'], 'target_id': 1}, 'mobile-1')
            obs2 = act['observation']
            self.assertEqual(obs2['gate'], None)
            self.assertEqual(obs2['screenshot_b64'], 'KORAIL_PRECHECKOUT_SHOT')
            self.assertEqual(obs2['rail_analysis']['status'], 'pre_checkout')
            self.assertTrue(obs2['buttons'][0]['payment'])

    def test_korail_anti_automation_code_4003_surfaces_captcha_gate_and_open_goal_clock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class _KorailGateAndGoalDriver(_FakeDriver):
                def __init__(self):
                    super().__init__()
                    self.blocked = True
                    self._last_url = 'https://www.korail.com/ticket/search/list'

                def open_url(self, url, goal=''):
                    self.running = True
                    self._last_url = url
                    return self.observe()

                def observe(self):
                    if self.blocked:
                        return {
                            'url': self._last_url,
                            'title': '열차 목록>승차권 예매>예매>승차권',
                            'excerpt': '안내 메시지 자동화된 요청으로 감지되어 차단되었습니다. CODE : -4003',
                            'gate': None,
                            'buttons': [],
                            'inputs': [],
                            'screenshot_b64': 'BLOCKED_SHOULD_STRIP',
                        }
                    return {
                        'url': self._last_url,
                        'title': '코레일 · 2026-12-05 부산 → 서울',
                        'excerpt': '15:10 KTX 042 일반실 매진 특실 매진 · 15:35 KTX-산천 046 일반실 예약가능',
                        'gate': None,
                        'buttons': [
                            {'id': 1, 'label': 'KTX-산천 046 (15:35) 일반실 선택'},
                        ],
                        'inputs': [],
                        'rail_rows': [
                            {
                                'train': 'KTX 040',
                                'departure': '14:35',
                                'arrival': '17:15',
                                'standard': '매진',
                                'first': '매진',
                                'waitlist': '마감',
                                'fare': '59,800원',
                                'bookButtonId': None,
                            },
                            {
                                'train': 'KTX 042',
                                'departure': '15:10',
                                'arrival': '17:48',
                                'standard': '매진',
                                'first': '매진',
                                'waitlist': '마감',
                                'fare': '59,800원',
                                'bookButtonId': None,
                            },
                            {
                                'train': 'KTX-산천 046',
                                'departure': '15:35',
                                'arrival': '18:15',
                                'standard': '예약가능',
                                'first': '매진',
                                'waitlist': '마감',
                                'fare': '59,800원',
                                'bookButtonId': 1,
                            },
                        ],
                        'screenshot_b64': 'DEC5_LIST_SHOT',
                    }

            drv = _KorailGateAndGoalDriver()
            mgr = WebSessionManager(root / 'WebSessionBrowser', ip_resolver=_public_dns, driver=drv)
            obs_blocked = mgr.run(
                'open',
                {
                    'site': 'korail',
                    'query': '2026-12-05 부산 서울 15:00',
                    'goal': '12월 5일 부산에서 서울 오는거 15시 이후 기차 예매해줘',
                },
                'dev1',
            )
            self.assertEqual(obs_blocked['gate'], 'captcha')
            self.assertNotIn('rail_analysis', obs_blocked)
            with self.assertRaises(LedgerError) as ctx:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs_blocked['snapshot_id'], 'target_id': 1}, 'dev1')
            self.assertEqual(ctx.exception.status, 409)

            drv.blocked = False
            obs_clear = mgr.run('observe', {}, 'dev1')
            self.assertEqual(obs_clear['gate'], None)
            self.assertEqual(obs_clear['screenshot_b64'], 'DEC5_LIST_SHOT')
            rail = obs_clear['rail_analysis']
            self.assertEqual(rail['status'], 'sold_out')
            self.assertIn('15:10 KTX 042', rail['sold_out_reason'])
            self.assertEqual(rail['next_available']['departure'], '15:35')
            self.assertEqual(rail['next_available']['train'], 'KTX-산천 046')

    def test_korail_detour_filter_standing_tier_deadline_and_myticket_refund_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class _SmartRailDriver(_FakeDriver):
                def __init__(self):
                    super().__init__()
                    self.mode = 'list'

                def open_url(self, url, goal=''):
                    self.running = True
                    return self.observe()

                def observe(self):
                    if self.mode == 'reservation_list':
                        return {
                            'url': 'https://www.korail.com/ticket/reservation/list',
                            'title': '예약승차권 조회 · 취소',
                            'excerpt': 'KTX 042 2026년12월05일(토) 부산 → 서울 (14:20 ~ 16:53) 일반실 7호차 8D (역방향) 결제기한: 2026. 12. 03. 14:31',
                            'gate': None,
                            'buttons': [
                                {'id': 0, 'label': '예약취소', 'commit': True, 'payment': False},
                                {'id': 1, 'label': '결제/발권', 'commit': True, 'payment': False},
                            ],
                            'inputs': [],
                            'rail_hold': {
                                'paymentDeadline': '2026. 12. 03. 14:31',
                                'heldCount': 1,
                                'seatDetail': '일반실 7호차 8D (역방향)',
                            },
                            'screenshot_b64': 'HOLD_LIST_SHOT',
                        }
                    if self.mode == 'myticket_list':
                        return {
                            'url': 'https://www.korail.com/ticket/myticket/list',
                            'title': '승차권 확인',
                            'excerpt': '발권 완료 승차권 1매',
                            'gate': None,
                            'buttons': [
                                {'id': 0, 'label': '승차권 반환', 'commit': True, 'payment': False},
                            ],
                            'inputs': [],
                            'screenshot_b64': 'MYTICKET_SHOT',
                        }
                    return {
                        'url': 'https://www.korail.com/ticket/search/list',
                        'title': '열차 목록',
                        'excerpt': 'KTX 150 매진 · KTX 110 구포정차 3시간 23분 · KTX-산천 048 2시간 50분 입석+좌석 · KTX 154 2시간 33분 일반실 54,000원',
                        'gate': None,
                        'buttons': [
                            {'id': 1, 'label': 'KTX 110 (15:17) 입석+좌석 선택'},
                            {'id': 2, 'label': 'KTX-산천 048 (16:09) 입석+좌석 선택'},
                            {'id': 3, 'label': 'KTX 154 (17:15) 일반실 54,000원'},
                        ],
                        'inputs': [],
                        'rail_rows': [
                            {'train': 'KTX 150', 'departure': '15:06', 'arrival': '17:44', 'standard': '매진', 'first': '매진', 'waitlist': '마감', 'bookButtonId': None},
                            {'train': 'KTX 110', 'departure': '15:17', 'arrival': '18:40', 'via': '구포정차', 'standard': '입석+좌석', 'first': '매진', 'waitlist': '가능', 'bookButtonId': 1},
                            {'train': 'KTX 산천 048', 'departure': '16:09', 'arrival': '18:59', 'standard': '입석+좌석', 'first': '매진', 'waitlist': '마감', 'bookButtonId': 2},
                            {'train': 'KTX 154', 'departure': '17:15', 'arrival': '19:48', 'standard': '예약가능', 'first': '매진', 'waitlist': '마감', 'fare': '54,000원', 'bookButtonId': 3},
                        ],
                        'screenshot_b64': 'SMART_LIST_SHOT',
                    }

            drv = _SmartRailDriver()
            mgr = WebSessionManager(root / 'WebSessionBrowser', ip_resolver=_public_dns, driver=drv)
            obs_list = mgr.run('open', {'site': 'korail', 'goal': '12월 5일 부산→서울 15시 이후 더 짧은 거'}, 'dev1')
            rail = obs_list['rail_analysis']
            self.assertEqual(rail['status'], 'sold_out')
            self.assertEqual(rail['best_full_seat']['train'], 'KTX 154')
            self.assertEqual(rail['best_standing_mix']['train'], 'KTX 산천 048')
            self.assertEqual(rail['next_available']['train'], 'KTX 154')
            self.assertTrue(rail['alternatives'][-1]['detour_slow'])
            self.assertEqual(rail['alternatives'][-1]['train'], 'KTX 110')

            drv.mode = 'reservation_list'
            obs_hold = mgr.run('observe', {}, 'dev1')
            self.assertEqual(obs_hold['rail_analysis']['status'], 'pre_checkout')
            self.assertEqual(obs_hold['rail_analysis']['payment_deadline'], '2026. 12. 03. 14:31')
            self.assertEqual(obs_hold['rail_analysis']['seat_detail'], '일반실 7호차 8D (역방향)')
            pay_btn = next(b for b in obs_hold['buttons'] if b['label'] == '결제/발권')
            self.assertTrue(pay_btn['payment'])
            with self.assertRaises(LedgerError) as ctx_pay:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs_hold['snapshot_id'], 'target_id': pay_btn['id']}, 'dev1')
            self.assertEqual(ctx_pay.exception.status, 403)

            drv.mode = 'myticket_list'
            obs_paid = mgr.run('observe', {}, 'dev1')
            self.assertNotIn('rail_analysis', obs_paid)
            self.assertTrue(obs_paid['buttons'][0]['payment'])
            with self.assertRaises(LedgerError) as ctx_refund:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs_paid['snapshot_id'], 'target_id': 0}, 'dev1')
            self.assertEqual(ctx_refund.exception.status, 403)

    def test_superpowers_review_dom_js_precheckout_inversion_srt_and_button_cap(self):
        # 1) Standalone issuance / ticket change buttons must be payment-blocked (403);
        # unpaid cancel stays commit-only (409). SRT issued-ticket path must return None.
        self.assertEqual(_classify_button('발권하기'), (True, True))
        self.assertEqual(_classify_button('즉시발권'), (True, True))
        self.assertEqual(_classify_button('승차권 변경'), (True, True))
        self.assertEqual(_classify_button('열차시간 변경'), (True, True))
        self.assertEqual(_classify_button('승차권 전달'), (True, True))
        self.assertEqual(_classify_button('예약취소'), (True, False))

        srt_issued = analyze_rail_observation(
            {
                'url': 'https://etk.srail.kr/hpg/hta/02/selectReservationList.do',
                'rail_rows': [{'train': 'SRT 340', 'departure': '15:10', 'arrival': '17:38', 'standard': '예약가능'}],
            },
            'etk.srail.kr',
            '승차권 확인/변경/반환',
            '발권완료',
            [{'id': 0, 'label': '승차권 반환', 'commit': True, 'payment': True}],
        )
        self.assertIsNone(srt_issued)

        chrome = resolve_chrome_executable()
        if chrome is None or not playwright_available():
            self.skipTest('Chrome and Playwright required for DOM JS fixture execution')

        from playwright.sync_api import sync_playwright

        header_links = ''.join(f'<a href="#nav{i}">예매 안내 {i}</a>' for i in range(18))
        pages = {
            'https://www.korail.com/ticket/search/general': f"""<!doctype html>
<html><head><title>레츠코레일 승차권 예매</title></head><body>
<header><nav>{header_links}<a href="#x">운임/요금</a><a href="#y">예약승차권 조회</a></nav></header>
<main><section>승차권 조회 조건 입력</section></main>
<footer>결제기한 안내: 기한 내 미결제 시 자동 취소됩니다.</footer>
</body></html>""",
            'https://www.korail.com/ticket/search/list': f"""<!doctype html>
<html><head><title>열차 조회 결과</title></head><body>
<header><nav>{header_links}</nav></header>
<main><table><tbody>
  <tr><td>KTX 012</td><td>8:05</td><td>8:50</td><td>45분</td><td>일반실 매진</td><td>특실 매진</td><td>예약대기 마감</td></tr>
  <tr><td>KTX 110</td><td>08:20</td><td>09:32</td><td>구포경유</td><td><button>54,000원</button></td><td>특실 매진</td><td>마감</td></tr>
  <tr><td>KTX 산천 048</td><td>08:30</td><td>09:16</td><td>46분</td><td><button>59,800원</button></td><td>특실 매진임박</td><td>마감</td></tr>
</tbody></table></main>
</body></html>""",
            'https://www.korail.com/ticket/reservation/list': """<!doctype html>
<html><head><title>예약승차권 조회 및 결제</title></head><body>
<main>
  <div>결제기한 2026.12.03 14:31</div>
  <div>결제기한: 2026.12.03 14:35</div>
  <table><tbody>
    <tr><td>2026-12-05 KTX 042</td><td>부산 14:20</td><td>서울 16:53</td><td>일반실 7호차 8D (창측)</td><td><button>결제/발권</button><button>예약취소</button></td></tr>
    <tr><td>2026-12-05 KTX 046</td><td>부산 14:47</td><td>서울 17:22</td><td>일반실 2호차 1A</td><td><button>예약취소</button></td></tr>
  </tbody></table>
</main>
</body></html>""",
            'https://etk.srail.kr/mrs/rotinf.do': """<!doctype html>
<html><head><title>SRT 일반승차권 조회</title></head><body>
<main><table>
  <thead><tr><th>열차</th><th>출발</th><th>도착</th><th>특실</th><th>일반실</th><th>예약대기</th></tr></thead>
  <tbody><tr><td>SRT 340</td><td>15:10</td><td>17:38</td><td><a role="button">예약하기</a></td><td>매진</td><td><a role="button">신청하기</a></td></tr></tbody>
</table></main>
</body></html>""",
        }

        def eval_fixture(url: str) -> tuple[dict, dict | None]:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True, executable_path=str(chrome))
                page = browser.new_page(viewport={'width': 1280, 'height': 800})

                def _route(route):
                    req_url = route.request.url
                    html = pages.get(req_url, '<html><body></body></html>')
                    route.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)

                page.route('https://www.korail.com/**', _route)
                page.route('https://etk.srail.kr/**', _route)
                page.goto(url, wait_until='domcontentloaded')
                raw = page.evaluate(_INSPECT_DOM_JS)
                browser.close()
            buttons = []
            for item in raw.get('buttons') or []:
                commit, pay = _classify_button(item['label'])
                buttons.append({'id': item['id'], 'label': item['label'], 'commit': commit, 'payment': pay})
            host = 'etk.srail.kr' if 'srail.kr' in url else 'www.korail.com'
            return raw, analyze_rail_observation(raw, host, raw['title'], raw['excerpt'], buttons, goal='8시 이후')

        raw_blank, obs_blank = eval_fixture('https://www.korail.com/ticket/search/general')
        self.assertIsNone(raw_blank['railHold'])
        self.assertIsNone(obs_blank)

        raw_list, obs_list = eval_fixture('https://www.korail.com/ticket/search/list')
        self.assertIsNotNone(obs_list)
        # 18 header nav links must not evict "59,800원" table buttons.
        row_048 = next(r for r in raw_list['railRows'] if '048' in r['train'])
        self.assertIsInstance(row_048['bookButtonId'], int)
        self.assertEqual(row_048['first'], '예약가능')
        # Intermediate 45m vs 72m (+27m) with 구포경유 must flag detour_slow and prefer KTX 산천 048.
        self.assertEqual(obs_list['requested']['train'], 'KTX 012')
        self.assertEqual(obs_list['next_available']['train'], 'KTX 산천 048')
        row_110 = next(a for a in obs_list['alternatives'] if '110' in a['train'])
        self.assertTrue(row_110['detour_slow'])
        self.assertEqual(row_110['via'], '구포경유')

        raw_hold, obs_hold = eval_fixture('https://www.korail.com/ticket/reservation/list')
        self.assertIsNotNone(obs_hold)
        self.assertEqual(obs_hold['stage'], 'pre_checkout')
        self.assertEqual(obs_hold['status'], 'pre_checkout')
        self.assertEqual(obs_hold['held_count'], 2)
        self.assertIn('7호차 8D', obs_hold['seat_detail'] or '')
        self.assertTrue(obs_hold['multi_hold_warning'])

        raw_srt, obs_srt = eval_fixture('https://etk.srail.kr/mrs/rotinf.do')
        self.assertEqual(len(raw_srt['railRows']), 1)
        srt_row = raw_srt['railRows'][0]
        self.assertEqual(srt_row['standard'], '매진')
        self.assertEqual(srt_row['first'], '예약가능')
        self.assertEqual(srt_row['waitlist'], '가능')
        self.assertEqual(obs_srt['next_available']['tier'], 'full_seat')


if __name__ == '__main__':
    unittest.main()
