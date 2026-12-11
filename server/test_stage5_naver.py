"""Stage 5 RED->GREEN tests: Korean Naver Super-Hub (N1-N5), 2-tab hop + Akamai fallback (T2),
NID_AUT cookie login verification (T3), lock-free 1s progress (L1), and ±2h schedule conflict briefing (L2-L3)."""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import partial
import http.client
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from agent_chat import ALLOWED_SITES, build_agent_instructions, validate_agent_action  # noqa: E402
from agent_memory import KST, AgentMemory, get_site_playbook  # noqa: E402
from briefing import BriefingManager  # noqa: E402
from custom_sites import CustomSiteStore  # noqa: E402
from dining_reservations import DiningReservations  # noqa: E402
from ledger import Ledger  # noqa: E402
from service import listener  # noqa: E402
from watch_jobs import WatchManager  # noqa: E402
from web_session import (  # noqa: E402
    _INSPECT_DOM_JS,
    WebSessionManager,
    _PlaywrightCdpDriver,
    analyze_naver_booking_observation,
    analyze_naver_search_observation,
    analyze_naver_shopping_observation,
    build_naver_place_search_url,
    playwright_available,
    resolve_chrome_executable,
)


def _public_dns(host, port, type=socket.SOCK_STREAM):  # noqa: A002
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]


class _MutableNaverDriver:
    def __init__(self, *, naver_cookies=False):
        self.running = True
        self.parent_url = None
        self.naver_cookies = naver_cookies
        self.state = {
            'url': 'https://msearch.shopping.naver.com/search/all?query=detergent',
            'title': '네이버 쇼핑 : 무향 세제',
            'excerpt': '가격비교 5곳',
            'gate': None,
            'buttons': [
                {'id': 0, 'label': '광고 파워링크 세제 9,900원'},
                {'id': 1, 'label': '쿠팡 11,400원 무료배송 로켓배송 최저가'},
                {'id': 2, 'label': '스마트스토어 11,900원 무료배송 네이버페이 590원 적립'},
                {'id': 3, 'label': '11번가 12,300원 배송비 2,500원'},
            ],
            'inputs': [],
            'screenshot_b64': 'PARENTJPG',
        }
        self.parent_state = dict(self.state)

    def is_running(self):
        return self.running

    def open_url(self, url, goal=''):
        self.running = True
        self.parent_url = None
        self.state = {
            **self.parent_state,
            'url': url,
            'gate': None,
        }
        self.parent_state = dict(self.state)
        return dict(self.state)

    def observe(self):
        return dict(self.state)

    def observe_light(self):
        return {**self.state, 'screenshot_b64': None, 'running': self.running}

    def has_naver_auth_cookies(self):
        return bool(self.naver_cookies)

    def has_back_tab(self):
        return bool(self.parent_url)

    def get_parent_url(self):
        return self.parent_url

    def click(self, target_id, guard=None):
        return dict(self.state)

    def fill(self, target_id, value, *, submit=False, guard=None):
        return dict(self.state)

    def back_tab(self):
        if not self.parent_url:
            return None
        self.parent_url = None
        self.state = dict(self.parent_state)
        return dict(self.state)

    def clear_cookies(self):
        self.naver_cookies = False
        self.parent_url = None
        return {'cleared': True}

    def close_tab(self):
        self.running = False
        return True


class Stage5NaverTests(unittest.TestCase):
    def test_naver_place_category_urls_and_chat_allowlist(self):
        self.assertEqual(
            build_naver_place_search_url('강남 준오헤어', ''),
            'https://m.place.naver.com/hairshop/list?query=%EA%B0%95%EB%82%A8%20%EC%A4%80%EC%98%A4%ED%97%A4%EC%96%B4',
        )
        self.assertEqual(
            build_naver_place_search_url('서초 치과', '스케일링'),
            'https://m.place.naver.com/hospital/list?query=%EC%84%9C%EC%B4%88%20%EC%B9%98%EA%B3%BC',
        )
        self.assertEqual(
            build_naver_place_search_url('홍대 루나', '네일'),
            'https://m.place.naver.com/nailshop/list?query=%ED%99%8D%EB%8C%80%20%EB%A3%A8%EB%82%98',
        )
        self.assertEqual(
            build_naver_place_search_url('여의도 공방', ''),
            'https://m.place.naver.com/place/list?query=%EC%97%AC%EC%9D%98%EB%8F%84%20%EA%B3%B5%EB%B0%A9',
        )
        for sid in ('naver_shopping', 'naver_search', '11st', 'gmarket'):
            self.assertIn(sid, ALLOWED_SITES)
        self.assertEqual(validate_agent_action({'tool': 'web_session', 'site': '네이버쇼핑'})['site'], 'naver_shopping')
        self.assertEqual(validate_agent_action({'tool': 'web_session', 'site': '스마트스토어'})['site'], 'naver_shopping')
        self.assertEqual(validate_agent_action({'tool': 'web_session', 'site': '네이버검색'})['site'], 'naver_search')
        self.assertEqual(validate_agent_action({'tool': 'web_session', 'site': '11번가'})['site'], '11st')
        self.assertEqual(validate_agent_action({'tool': 'web_session', 'site': '지마켓'})['site'], 'gmarket')

    def test_naver_booking_preconfirm_stop_and_pay_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gemini = Mock()
            client = Mock()
            client.status.return_value = {'connected': True}
            gemini._client.return_value = client
            driver = _MutableNaverDriver()
            mgr = WebSessionManager(root / 'WebSessionBrowser', gemini=gemini, ip_resolver=_public_dns, driver=driver)

            driver.state = {
                'url': 'https://booking.naver.com/booking/13/bizes/12345/items/67890',
                'title': '준오헤어 강남점 · 네이버 예약 확인',
                'excerpt': '준오헤어 강남점 예약자 확인 2026-12-06 14:00 김디자이너 네이버페이 결제 전 확인 예약 확정하기',
                'gate': None,
                'buttons': [{'id': 0, 'label': '예약 확정하기'}],
                'inputs': [],
                'screenshot_b64': 'PRECONFIRMJPEG',
            }
            booking = analyze_naver_booking_observation(
                driver.state,
                'booking.naver.com',
                driver.state['title'],
                driver.state['excerpt'],
                driver.state['buttons'],
            )
            self.assertIsNotNone(booking)
            self.assertEqual(booking['status'], 'pre_confirm')
            self.assertEqual(booking['selected_date'], '2026-12-06')
            self.assertEqual(booking['selected_time'], '14:00')
            self.assertTrue(booking['npay_badge'])

            mgr.run('open', {'site': 'naver_booking', 'query': '강남 준오헤어'}, 'dev-1')
            driver.state = {
                'url': 'https://booking.naver.com/booking/13/bizes/12345/items/67890',
                'title': '준오헤어 강남점 · 네이버 예약 확인',
                'excerpt': '준오헤어 강남점 예약자 확인 2026-12-06 14:00 김디자이너 네이버페이 결제 전 확인 예약 확정하기',
                'gate': None,
                'buttons': [{'id': 0, 'label': '예약 확정하기'}],
                'inputs': [],
                'screenshot_b64': 'PRECONFIRMJPEG',
            }
            obs = mgr.run('observe', {}, 'dev-1')
            self.assertEqual(obs['naver_booking_analysis']['status'], 'pre_confirm')
            # _auto_loop stops BEFORE clicking pay.naver.com and preserves screenshot_b64
            loop = mgr.run(
                'act',
                {'kind': 'auto_loop', 'snapshot_id': obs['snapshot_id'], 'goal': '12월 6일 14시 예약', 'site': 'naver_booking'},
                'dev-1',
            )
            self.assertIsNotNone(loop['observation']['screenshot_b64'])
            self.assertIn('확인', loop['reason'])
            client.answer_with_instructions.assert_not_called()

            # MM월 DD일 pre_confirm date must upsert into ReservationLedger
            driver.state['excerpt'] = '준오헤어 강남점 12월 7일 15:30 예약 확인'
            mgr.run('observe', {}, 'dev-1')
            from reservation_ledger import ReservationLedger  # noqa: E402
            slots = ReservationLedger(root).upcoming_slots(now=datetime(2026, 12, 3, 12, 0, tzinfo=KST))
            self.assertTrue(any('15:30' in s['start_at'] for s in slots))

            # Spoofed domain place.naver.com.evil.example must NEVER emit naver_booking_analysis!
            spoofed = analyze_naver_booking_observation(
                {'url': 'https://place.naver.com.evil.example/booking'},
                'place.naver.com.evil.example',
                '가짜 예약',
                '예약 확인 16:00',
                [{'id': 0, 'label': '예약 확정'}],
            )
            self.assertIsNone(spoofed)

            # Offline clear_cookies removes modern Chrome Default/Network/Cookies
            prof_net = root / 'WebSessionBrowser' / 'profile' / 'Default' / 'Network'
            prof_net.mkdir(parents=True, exist_ok=True)
            net_cookies = prof_net / 'Cookies'
            net_cookies.write_text('nid', encoding='utf-8')
            from web_session import _PlaywrightCdpDriver  # noqa: E402
            real_drv = _PlaywrightCdpDriver(root / 'WebSessionBrowser', port=9499, headless=True)
            real_drv.is_running = lambda: False
            real_drv.clear_cookies()
            self.assertFalse(net_cookies.exists())

            # Visiting pay.naver.com must still trigger payment gate and scrub screenshot_b64
            driver.state['url'] = 'https://order.pay.naver.com/orderSheet/123'
            pay_obs = mgr.run('observe', {}, 'dev-1')
            self.assertEqual(pay_obs['gate'], 'payment')
            self.assertIsNone(pay_obs['screenshot_b64'])

    def test_naver_shopping_trusted_hop_akamai_fallback_and_back_tab(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gemini = Mock()
            client = Mock()
            client.status.return_value = {'connected': True}
            gemini._client.return_value = client
            driver = _MutableNaverDriver()
            mgr = WebSessionManager(root / 'WebSessionBrowser', gemini=gemini, ip_resolver=_public_dns, driver=driver)

            obs = mgr.run('open', {'site': 'naver_shopping', 'query': '무향 세제'}, 'dev-1')
            shop = obs.get('naver_shopping_analysis')
            self.assertIsNotNone(shop)
            non_ad = [o for o in shop['offers'] if not o['is_sponsored']]
            self.assertEqual(non_ad[0]['vendor'], '쿠팡')
            self.assertEqual(non_ad[0]['effective_total_krw'], 11400)
            self.assertTrue(any(o['vendor'] == '스마트스토어' for o in non_ad))
            self.assertEqual(sum(1 for o in shop['offers'] if o['is_sponsored']), 1)

            # Simulate hopping from naver_shopping to coupang -> Akamai Access Denied
            seen_instructions: list[str] = []

            def _fake_ai(instructions, prompt):
                seen_instructions.append(instructions)
                if len(seen_instructions) == 1:
                    return json.dumps({'decision': 'click', 'target_id': 1, 'value': None, 'reason': '쿠팡 최저가 확인'})
                return json.dumps({'decision': 'needs_user', 'target_id': None, 'value': None, 'reason': '확인'})

            client.answer_with_instructions.side_effect = _fake_ai

            def _click_coupang(_tid, guard=None):
                driver.parent_url = driver.parent_state['url']
                driver.state = {
                    'url': 'https://www.coupang.com/vp/products/123456',
                    'title': 'Access Denied',
                    'excerpt': 'Access Denied Reference #18.abc123.1733200000.9f0a You do not have permission to access on this server.',
                    'gate': None,
                    'buttons': [],
                    'inputs': [],
                    'screenshot_b64': 'AKAMAI',
                }
                return dict(driver.state)

            driver.click = _click_coupang
            loop = mgr.run(
                'act',
                {'kind': 'auto_loop', 'snapshot_id': obs['snapshot_id'], 'goal': '최저가 비교', 'site': 'naver_shopping'},
                'dev-1',
            )
            self.assertFalse(loop['cross_origin'])
            self.assertEqual(loop['observation']['gate'], 'captcha')
            self.assertEqual(loop['observation'].get('anti_bot_vendor'), 'coupang')
            self.assertTrue(loop['observation'].get('has_back_tab'))
            self.assertEqual(loop['observation'].get('parent_host'), 'msearch.shopping.naver.com')
            self.assertTrue(any(v['vendor'] == '스마트스토어' for v in (loop['observation'].get('fallback_vendors') or [])))

            # Trusted hop onto an accessible child mall (11st) swaps playbook & respects max_hops=1
            driver.parent_url = None
            obs2 = mgr.run('open', {'site': 'naver_shopping', 'query': '무향 세제'}, 'dev-1')
            seen_instructions.clear()
            client.answer_with_instructions.side_effect = None
            client.answer_with_instructions.reset_mock()
            client.answer_with_instructions.side_effect = [
                json.dumps({'decision': 'click', 'target_id': 3, 'value': None, 'reason': '11번가 이동'}),
                json.dumps({'decision': 'click', 'target_id': 9, 'value': None, 'reason': '11번가 장바구니 확인'}),
                json.dumps({'decision': 'needs_user', 'target_id': None, 'value': None, 'reason': '장바구니 담기 준비 완료'}),
            ]

            def _click_11st(tid, guard=None):
                if tid == 3:
                    driver.parent_url = driver.parent_state['url']
                    driver.state = {
                        'url': 'https://www.11st.co.kr/products/77777',
                        'title': '11번가 : 세제',
                        'excerpt': '무향 세제 12,300원',
                        'gate': None,
                        'buttons': [{'id': 9, 'label': '옵션 선택'}],
                        'inputs': [],
                        'screenshot_b64': '11STJPG',
                    }
                else:
                    driver.state['excerpt'] = '옵션 선택됨'
                return dict(driver.state)

            driver.click = _click_11st
            loop2 = mgr.run(
                'act',
                {'kind': 'auto_loop', 'snapshot_id': obs2['snapshot_id'], 'goal': '무향 세제 담아줘', 'site': 'naver_shopping'},
                'dev-1',
            )
            self.assertFalse(loop2['cross_origin'])
            self.assertEqual(loop2['observation']['host'], 'www.11st.co.kr')
            # Second step must have swapped playbook to 11st commerce preservation hint
            calls = client.answer_with_instructions.call_args_list
            self.assertGreaterEqual(len(calls), 2)
            self.assertIn('절대 삭제하거나 수량을 바꾸지 말고', calls[1].args[0])

            # back_tab pops back to parent Naver Shopping comparison list
            backed = mgr.run('back_tab', {}, 'dev-1')
            self.assertEqual(backed['host'], 'msearch.shopping.naver.com')
            self.assertFalse(backed.get('has_back_tab'))

    def test_nid_aut_cookie_badge_source_of_truth_and_infer_specificity(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _MutableNaverDriver(naver_cookies=False)
            mgr = WebSessionManager(Path(tmp) / 'WebSessionBrowser', ip_resolver=_public_dns, driver=driver)

            self.assertEqual(mgr._infer_site_from_host('msearch.shopping.naver.com'), 'naver_shopping')
            self.assertEqual(mgr._infer_site_from_host('smartstore.naver.com'), 'naver_shopping')
            self.assertEqual(mgr._infer_site_from_host('m.search.naver.com'), 'naver_search')
            self.assertEqual(mgr._infer_site_from_host('m.place.naver.com'), 'naver_booking')
            self.assertEqual(mgr._infer_site_from_host('booking.naver.com'), 'naver_booking')
            self.assertEqual(mgr._infer_site_from_host('www.11st.co.kr'), '11st')
            self.assertEqual(mgr._infer_site_from_host('item.gmarket.co.kr'), 'gmarket')

            # Visiting unauthenticated public m.search.naver.com does NOT mark Naver presets logged_in
            driver.state = {
                'url': 'https://m.search.naver.com/search.naver?query=seoul',
                'title': '네이버 통합검색',
                'excerpt': '질문과 답변 요약',
                'gate': None,
                'buttons': [],
                'inputs': [],
                'screenshot_b64': 'JPG',
            }
            mgr.run('open', {'site': 'naver_search', 'query': '서울'}, 'dev-1')
            sites_no_cookie = {s['id']: s for s in mgr.run('sites', {}, 'dev-1')['sites']}
            self.assertFalse(sites_no_cookie['naver_search']['logged_in'])
            self.assertFalse(sites_no_cookie['naver_booking']['logged_in'])

            # Setting NID_AUT + NID_SES cookies flips naver_* logged_in to True and clear_cookies resets it
            driver.naver_cookies = True
            mgr.run('observe', {}, 'dev-1')
            sites_with_cookie = {s['id']: s for s in mgr.run('sites', {}, 'dev-1')['sites']}
            self.assertTrue(sites_with_cookie['naver_booking']['logged_in'])
            self.assertTrue(sites_with_cookie['naver_shopping']['logged_in'])
            self.assertTrue(sites_with_cookie['naver_search']['logged_in'])

            cleared = mgr.run('clear_cookies', {}, 'dev-1')
            sites_after_clear = {s['id']: s for s in cleared['sites']}
            self.assertFalse(sites_after_clear['naver_booking']['logged_in'])

    def test_naver_search_ad_filter_extraction(self):
        raw = {
            'url': 'https://m.search.naver.com/search.naver?query=k9+주차',
            'title': 'K9 주차 : 네이버 검색',
            'excerpt': '지식iN 무료 주차 가능 시간 안내 블로그 후기 2026.11.20',
            'naverSearchCards': [
                {'source_kind': 'ad', 'title': '파워링크 업체광고', 'date': '', 'snippet': '유료 광고', 'is_ad': True},
                {'source_kind': 'kin', 'title': 'K9 주말 무료 주차 되나요?', 'date': '2026.11.20', 'snippet': '평일 2시간 무료입니다.'},
                {'source_kind': 'blog', 'title': '방문 후기 및 주차 팁', 'date': '2026.11.18', 'snippet': '지하 2층이 넓어요.'},
            ],
        }
        analysis = analyze_naver_search_observation(raw, 'm.search.naver.com', raw['title'], raw['excerpt'])
        self.assertIsNotNone(analysis)
        self.assertEqual(analysis['ad_filtered_count'], 1)
        self.assertEqual(len(analysis['cards']), 2)
        self.assertEqual(analysis['cards'][0]['source_kind'], 'kin')

    def test_lock_free_progress_and_http_routes_and_conflict_briefing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Ledger(str(root / 'tasks.sqlite'))
            code = db.issue_pair_code()
            token = db.pair(code, 'iPhone 15')['token']

            driver = _MutableNaverDriver()
            mgr = WebSessionManager(root / 'WebSessionBrowser', ip_resolver=_public_dns, driver=driver)
            mgr._set_progress(active=True, step=2, max_steps=6, phase='observing', host='m.place.naver.com', detail='날짜 선택 확인 중')

            # Simulate self._lock held in another thread; progress MUST NOT block!
            mgr._lock.acquire()
            try:
                t0 = time.monotonic()
                prog = mgr.run('progress', {}, 'dev-1')
                elapsed_ms = (time.monotonic() - t0) * 1000.0
            finally:
                mgr._lock.release()
            self.assertLess(elapsed_ms, 80.0)
            self.assertTrue(prog['active'])
            self.assertEqual(prog['step'], 2)
            self.assertEqual(prog['max_steps'], 6)

            # Schedule conflict briefing (±2h) across favorite_bus / watch / dining / ledger
            mem = AgentMemory(root)
            dining = DiningReservations(root / 'dining')
            now = datetime(2026, 12, 4, 8, 30, tzinfo=KST)  # Friday 08:30 (favorite bus at 18:00)
            watches = WatchManager(root, memory=mem, web_session=mgr)
            from reservation_ledger import ReservationLedger  # noqa: E402
            rledger = ReservationLedger(root)
            rledger.upsert_slot(
                slot_id='rail_1',
                kind='rail',
                title='KTX 018 서울 도착',
                start_at=datetime(2026, 12, 4, 17, 10, tzinfo=KST).isoformat(),
                location_query='서울역',
                status='confirmed',
            )
            briefings = BriefingManager(root, memory=mem, watches=watches, dining=dining, ledger=rledger)
            digest = briefings.build_today(now=now)
            self.assertTrue(digest['conflicts'])
            self.assertTrue(any('충돌' in line or '간격' in line for line in digest['lines']))

            srv = listener('127.0.0.1', 0, db, threading.Event(), memory=mem, watches=watches, briefings=briefings, web_session=mgr)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                conn = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=5)
                conn.request('GET', '/v1/web-session/progress', headers={'Authorization': f'Bearer {token}'})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read().decode())
                self.assertEqual(body['step'], 2)

                conn.request('POST', '/v1/web-session/back_tab', body=b'{}', headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json', 'Content-Length': '2'})
                resp2 = conn.getresponse()
                self.assertEqual(resp2.status, 200)
                body2 = json.loads(resp2.read().decode())
                self.assertIn('backed', body2)
                conn.close()
            finally:
                srv.shutdown()
                srv.server_close()

    def test_playwright_popup_redirect_stack_and_tab_cap(self):
        if not playwright_available() or resolve_chrome_executable() is None:
            self.skipTest('Chrome/Playwright unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent_html = (
                '<!doctype html><html><head><title>네이버 쇼핑 비교</title></head><body>'
                '<a href="/cr-redirect" target="_blank" rel="noopener">스마트스토어 11,900원</a>'
                '</body></html>'
            )
            redirect_html = (
                '<!doctype html><html><head><title>이동중</title>'
                '<script>setTimeout(() => { location.replace("/child-mall"); }, 200);</script>'
                '</head><body>리다이렉트 중...</body></html>'
            )
            child_html = (
                '<!doctype html><html><head><title>스마트스토어 세제</title></head><body>'
                '<button>장바구니 담기</button></body></html>'
            )

            class _Handler(SimpleHTTPRequestHandler):
                def log_message(self, format, *args):  # noqa: A002
                    return

                def do_GET(self):  # noqa: N802
                    body_map = {'/parent': parent_html, '/cr-redirect': redirect_html, '/child-mall': child_html}
                    html = body_map.get(self.path, parent_html).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)

            httpd = ThreadingHTTPServer(('127.0.0.1', 0), partial(_Handler))
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            driver = _PlaywrightCdpDriver(root / 'WebSessionBrowser', port=9447, headless=True)
            try:
                base = f'http://127.0.0.1:{httpd.server_address[1]}'
                obs_parent = driver.open_url(f'{base}/parent')
                btn_id = obs_parent['buttons'][0]['id']
                obs_child = driver.click(btn_id)
                self.assertIn('/child-mall', obs_child['url'])
                self.assertTrue(driver.has_back_tab())
                obs_back = driver.back_tab()
                self.assertIn('/parent', obs_back['url'])
                self.assertFalse(driver.has_back_tab())
            finally:
                driver.shutdown()
                httpd.shutdown()
                httpd.server_close()

    def test_playwright_row_context_binds_snapshot_and_guard_blocks_drifted_click(self):
        if not playwright_available() or resolve_chrome_executable() is None:
            self.skipTest('Chrome/Playwright unavailable')
        from ledger import LedgerError  # noqa: E402

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            html = (
                '<!doctype html><html><head><title>시간 선택</title></head><body><ul id="slots">'
                '<li>오후 6시 2명 <button onclick="document.title=\'clicked-18\'">선택</button></li>'
                '<li>오후 7시 2명 <button onclick="document.title=\'clicked-19\'">선택</button></li>'
                '</ul><div><button id="cta" onclick="document.title=\'clicked-cta\'">다음</button></div>'
                '</body></html>'
            ).encode('utf-8')

            class _Handler(SimpleHTTPRequestHandler):
                def log_message(self, format, *args):  # noqa: A002
                    return

                def do_GET(self):  # noqa: N802
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)

            httpd = ThreadingHTTPServer(('127.0.0.1', 0), partial(_Handler))
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            driver = _PlaywrightCdpDriver(root / 'WebSessionBrowser', port=9448, headless=True)
            mgr = WebSessionManager(root / 'WebSessionBrowser', ip_resolver=_public_dns, driver=driver)

            def mutate(js: str) -> None:
                with driver._context() as ctx:
                    driver._pick_page(ctx).evaluate(js)

            try:
                raw = driver.open_url(f'http://127.0.0.1:{httpd.server_address[1]}/slots')
                picks = [b for b in raw['buttons'] if b['label'] == '선택']
                self.assertEqual([b['ctx'] for b in picks], ['오후 6시 2명 선택', '오후 7시 2명 선택'])
                obs = mgr._format_observation(raw)
                self.assertTrue(all('ctx' not in b for b in obs['buttons']))

                # A refusing guard stops the click before it reaches the page.
                with self.assertRaises(LedgerError) as refused:
                    driver.click(picks[0]['id'], guard=lambda _label, _ctx: False)
                self.assertEqual(refused.exception.status, 409)
                self.assertEqual(driver.observe()['title'], '시간 선택')

                # Same node, same tag, new text: the label the owner approved is gone.
                cta = next(b for b in obs['buttons'] if b['label'] == '다음')
                obs = mgr._format_observation(driver.observe())
                mutate("document.querySelector('#cta').textContent = '결제하기'")
                with self.assertRaises(LedgerError) as drifted:
                    driver.click(cta['id'], guard=mgr._click_guard(cta, obs['snapshot_id']))
                self.assertEqual(drifted.exception.status, 409)
                self.assertEqual(driver.observe()['title'], '시간 선택')
                mutate("document.querySelector('#cta').textContent = '다음'")

                # The list re-renders into the same nodes one slot later: labels, ids and tags are unchanged.
                before = mgr._format_observation(driver.observe())
                first = next(b for b in before['buttons'] if b['label'] == '선택')
                mutate(
                    "const lis = document.querySelectorAll('#slots li');"
                    "lis[0].firstChild.textContent = '오후 7시 2명 ';"
                    "lis[1].firstChild.textContent = '오후 8시 2명 ';"
                )
                with self.assertRaises(LedgerError) as shifted:
                    driver.click(first['id'], guard=mgr._click_guard(first, before['snapshot_id']))
                self.assertEqual(shifted.exception.status, 409)
                self.assertEqual(driver.observe()['title'], '시간 선택')
                after = mgr._format_observation(driver.observe())
                self.assertEqual(after['buttons'], before['buttons'])
                self.assertNotEqual(after['snapshot_id'], before['snapshot_id'])

                # A row that still matches its snapshot clicks, and the guard is handed the live row text.
                seen = []
                target = next(b for b in after['buttons'] if b['label'] == '선택')
                live_guard = mgr._click_guard(target, after['snapshot_id'])
                clicked = driver.click(target['id'], guard=lambda label, ctx: seen.append((label, ctx)) or live_guard(label, ctx))
                self.assertEqual(seen, [('선택', '오후 7시 2명 선택')])
                self.assertEqual(clicked['title'], 'clicked-18')
            finally:
                driver.shutdown()
                httpd.shutdown()
                httpd.server_close()

    def test_playwright_fill_handles_every_listed_input_kind_and_refuses_the_rest(self):
        if not playwright_available() or resolve_chrome_executable() is None:
            self.skipTest('Chrome/Playwright unavailable')
        import time  # noqa: E402
        import web_session as ws  # noqa: E402
        from ledger import LedgerError  # noqa: E402

        # kind -> (what the owner or the model types, what the control must hold afterwards)
        samples = {
            'text': ('성수동', '성수동'),
            'search': ('파스타', '파스타'),
            'email': ('pobi@example.com', 'pobi@example.com'),
            'tel': ('0212345678', '0212345678'),
            'url': ('example.com', 'example.com'),
            'number': ('1,200', '1200'),
            # Enter is still sent to a textarea (search boxes built on one submit with it); a plain one gains a newline.
            'textarea': ('창가 자리', '창가 자리\n'),
            'select': ('2명', '2'),
            'date': ('2026.12.25', '2026-12-25'),
            'time': ('오후 7시 30분', '19:30'),
            'datetime-local': ('2026-12-25 오후 7시', '2026-12-25T19:00'),
            'month': ('2026년 3월', '2026-03'),
            'week': ('2026-W52', '2026-W52'),
        }
        # Every kind the inspector may list must be proven fillable in a real browser.
        self.assertEqual(set(samples), set(ws._FILL_KINDS))

        typed = ['text', 'search', 'email', 'tel', 'url', 'number']
        pages = {
            '/a': (
                ''.join(f'<input type="{k}" aria-label="{k}">' for k in typed)
                + '<textarea aria-label="textarea"></textarea>'
                + '<select aria-label="select" onchange="this.dataset.changed=\'1\'">'
                  '<option value="1">성인 1명</option><option value="2">성인 2명</option>'
                  '<option value="9" disabled>매진</option></select>'
            ),
            '/b': (
                ''.join(f'<input type="{k}" aria-label="{k}">' for k in ('date', 'time', 'datetime-local', 'month', 'week'))
                + '<input type="color" aria-label="color"><input type="range" aria-label="range">'
                + '<input readonly aria-label="달력 날짜" value="12.25">'
                + '<input id="swap" aria-label="바뀔 칸">'
            ),
        }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class _Handler(SimpleHTTPRequestHandler):
                def log_message(self, format, *args):  # noqa: A002
                    return

                def do_GET(self):  # noqa: N802
                    body = ('<!doctype html><html><head><title>입력</title></head><body>'
                            + pages.get(self.path, '') + '</body></html>').encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            httpd = ThreadingHTTPServer(('127.0.0.1', 0), partial(_Handler))
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            driver = _PlaywrightCdpDriver(root / 'WebSessionBrowser', port=9449, headless=True)
            mgr = WebSessionManager(root / 'WebSessionBrowser', ip_resolver=_public_dns, driver=driver)
            base = f'http://127.0.0.1:{httpd.server_address[1]}'

            def page_eval(js: str):
                with driver._context() as ctx:
                    return driver._pick_page(ctx).evaluate(js)

            def held(wid: int):
                return page_eval(f"document.querySelector('[data-pobi-wid=\"in-{wid}\"]').value")

            try:
                seen = set()
                for path in ('/a', '/b'):
                    raw = driver.open_url(base + path)
                    by_label = {i['label']: i for i in raw['inputs']}
                    self.assertNotIn('color', by_label)
                    self.assertNotIn('range', by_label)
                    for kind in [k for k in samples if k in by_label]:
                        inp = by_label[kind]
                        self.assertEqual(inp['kind'], kind)
                        value, expected = samples[kind]
                        # submit=True is what the app always sends; it must not break non-text controls.
                        driver.fill(inp['id'], value, submit=True)
                        self.assertEqual(held(inp['id']), expected, kind)
                        seen.add(kind)
                    if path == '/a':
                        sel = by_label['select']
                        self.assertEqual(page_eval("document.querySelector('select').dataset.changed"), '1')
                        # A choice the page does not offer is a 400 that names the real choices, and nothing changes.
                        for missing in ('3명', '매진'):
                            with self.assertRaises(LedgerError) as miss:
                                driver.fill(sel['id'], missing)
                            self.assertEqual(miss.exception.status, 400)
                            self.assertIn('성인 1명', str(miss.exception))
                            self.assertEqual(held(sel['id']), '2')
                self.assertEqual(seen, set(samples))

                # Still on /b.
                date = by_label['date']
                with self.assertRaises(LedgerError) as malformed:
                    driver.fill(date['id'], '내일')
                self.assertEqual(malformed.exception.status, 400)
                self.assertEqual(held(date['id']), '2026-12-25')

                # A readonly picker field is refused at once instead of timing out inside the driver.
                picker = by_label['달력 날짜']
                started = time.monotonic()
                with self.assertRaises(LedgerError) as readonly:
                    driver.fill(picker['id'], '12.26')
                self.assertEqual(readonly.exception.status, 409)
                self.assertLess(time.monotonic() - started, 2.5)
                self.assertEqual(held(picker['id']), '12.25')

                # A refusing guard stops the fill before the page sees a keystroke.
                swap = by_label['바뀔 칸']
                with self.assertRaises(LedgerError) as refused:
                    driver.fill(swap['id'], '파스타', guard=lambda _label, _kind: False)
                self.assertEqual(refused.exception.status, 409)
                self.assertEqual(held(swap['id']), '')

                # Reused node relabelled after the snapshot: the manager guard sees the live label.
                obs = mgr._format_observation(driver.observe())
                target = next(i for i in obs['inputs'] if i['label'] == '바뀔 칸')
                page_eval("document.querySelector('#swap').setAttribute('aria-label', '요청사항')")
                with self.assertRaises(LedgerError) as relabelled:
                    driver.fill(target['id'], '파스타', guard=mgr._fill_guard(target, obs['snapshot_id']))
                self.assertEqual(relabelled.exception.status, 409)
                self.assertEqual(held(target['id']), '')
                page_eval("document.querySelector('#swap').setAttribute('aria-label', '바뀔 칸')")

                # Reused node turned into a password field: refused even without a guard.
                page_eval("document.querySelector('#swap').type = 'password'")
                with self.assertRaises(LedgerError) as secret:
                    driver.fill(target['id'], '파스타')
                self.assertEqual(secret.exception.status, 409)
                self.assertEqual(held(target['id']), '')
                page_eval("document.querySelector('#swap').type = 'text'")

                # Unchanged input fills through the manager guard, which is handed the live label and kind.
                calls = []
                live_guard = mgr._fill_guard(target, obs['snapshot_id'])
                driver.fill(target['id'], '파스타', guard=lambda label, kind: calls.append((label, kind)) or live_guard(label, kind))
                self.assertEqual(calls, [('바뀔 칸', 'text')])
                self.assertEqual(held(target['id']), '파스타')
            finally:
                driver.shutdown()
                httpd.shutdown()
                httpd.server_close()

    def test_trusted_hop_rejects_sibling_subdomain_and_shared_listener_instances(self):
        from mini_apps import MiniAppManager  # noqa: E402
        from reservation_ledger import ReservationLedger  # noqa: E402

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Ledger(str(root / 'tasks.sqlite'))
            mem = AgentMemory(root)
            custom = CustomSiteStore(root, resolver=_public_dns)
            added = custom.add_site({'url': 'myshop.cafe24.com', 'label': '내카페24'})
            rledger = ReservationLedger(root)
            mgr = WebSessionManager(
                root / 'WebSessionBrowser',
                memory=mem,
                custom_sites=custom,
                reservation_ledger=rledger,
                ip_resolver=_public_dns,
            )
            self.assertEqual(mgr._trusted_hop_site('myshop.cafe24.com'), added['id'])
            self.assertIsNone(mgr._trusted_hop_site('attacker.cafe24.com'))

            mini_mgr = MiniAppManager(root, memory=mem, ledger=rledger)
            http_srv = listener(
                '127.0.0.1',
                0,
                db,
                threading.Event(),
                memory=mem,
                custom_sites=custom,
                web_session=mgr,
                mini_apps=mini_mgr,
                reservation_ledger=rledger,
            )
            tls_srv = listener(
                '127.0.0.1',
                0,
                db,
                threading.Event(),
                remote=True,
                memory=mem,
                custom_sites=custom,
                web_session=mgr,
                mini_apps=mini_mgr,
                reservation_ledger=rledger,
            )
            try:
                self.assertIs(http_srv.reservation_ledger, tls_srv.reservation_ledger)
                self.assertIs(http_srv.reservation_ledger, mgr.reservation_ledger)
                self.assertIs(http_srv.mini_apps, tls_srv.mini_apps)
            finally:
                http_srv.server_close()
                tls_srv.server_close()

    def test_pstack_p6_korean_ampm_time_rail_precheckout_ledger_and_host_fallback_filter(self):
        from reservation_ledger import ReservationLedger  # noqa: E402

        nb = analyze_naver_booking_observation(
            {'url': 'https://booking.naver.com/booking/13/bizes/100', 'buttons': [{'id': 1, 'label': '예약 확정', 'commit': True}]},
            'booking.naver.com',
            '청담 헤어 · 예약 확정',
            '12월 8일 오후 2:30 디자이너 컷 예약 확인',
            [{'id': 1, 'label': '예약 확정', 'commit': True}],
        )
        self.assertIsNotNone(nb)
        self.assertEqual(nb['selected_time'], '14:30')

        nb2 = analyze_naver_booking_observation(
            {'url': 'https://booking.naver.com/booking/13/bizes/100', 'buttons': []},
            'booking.naver.com',
            '청담 헤어 · 시간 선택',
            '12월 8일 오후 2시 30분 선택 가능',
            [],
        )
        self.assertIsNotNone(nb2)
        self.assertEqual(nb2['selected_time'], '14:30')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rledger = ReservationLedger(root)
            driver = _MutableNaverDriver()
            mgr = WebSessionManager(root / 'WebSessionBrowser', reservation_ledger=rledger, ip_resolver=_public_dns, driver=driver)

            # Seed Naver shopping offers, then hop to 11st -> 11번가 must be excluded from fallback_vendors!
            driver.state = {
                'url': 'https://msearch.shopping.naver.com/search/all?query=세제',
                'title': '무향 세제 : 네이버 쇼핑',
                'excerpt': '가격비교',
                'gate': None,
                'buttons': [
                    {'id': 1, 'label': '11번가 11,000원 무료배송'},
                    {'id': 2, 'label': '스마트스토어 11,500원 무료배송'},
                ],
                'inputs': [],
            }
            mgr.run('observe', {}, 'dev-1')
            driver.state = {
                'url': 'https://m.11st.co.kr/products/999',
                'title': '11번가 상품',
                'excerpt': '상세',
                'gate': None,
                'has_back_tab': True,
                'parent_url': 'https://msearch.shopping.naver.com/search/all?query=세제',
                'buttons': [],
                'inputs': [],
            }
            hop_obs = mgr.run('observe', {}, 'dev-1')
            vendors = [v['vendor'] for v in hop_obs.get('fallback_vendors') or []]
            self.assertNotIn('11번가', vendors)
            self.assertIn('스마트스토어', vendors)

            # Rail pre_checkout automatically records rail slot in ReservationLedger
            future_day = datetime.now(KST) + timedelta(days=2)
            dot_day = future_day.strftime('%Y.%m.%d')
            iso_day = future_day.strftime('%Y-%m-%d')
            driver.state = {
                'url': 'https://www.korail.com/ticket/reservation/confirm',
                'title': '코레일 예약승차권 조회 · 결제 직전',
                'excerpt': f'{dot_day} KTX 042 14:20→16:53 일반실 7호차 8D 결제기한: {dot_day} 14:31',
                'gate': None,
                'railRows': [{'train': 'KTX 042', 'departure': '14:20', 'arrival': '16:53', 'standard': '예약가능'}],
                'railHold': {'paymentDeadline': f'{dot_day} 14:31', 'heldCount': 1, 'seatDetail': '일반실 7호차 8D'},
                'buttons': [{'id': 1, 'label': '결제/발권', 'commit': True, 'payment': True}],
                'inputs': [],
            }
            mgr.run('observe', {}, 'dev-1')
            slots = rledger.upcoming_slots()
            self.assertTrue(any(s.get('kind') == 'rail' and f'{iso_day}T14:20:00+09:00' == s.get('start_at') for s in slots))

    def test_playwright_cdp_driver_macos_launches_in_background_with_open_g(self):
        import web_session as ws  # noqa: E402

        chrome_exe = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            drv = _PlaywrightCdpDriver(root / 'WebSessionBrowser', port=9455, headless=False)
            seen_cmds = []
            listener_seq = [
                [],
                ['p424242', 'n127.0.0.1:9455'],
                ['p424242', 'n127.0.0.1:9455'],
            ]

            def fake_listeners():
                return listener_seq.pop(0) if listener_seq else ['p424242', 'n127.0.0.1:9455']

            def fake_run(cmd, **kwargs):
                seen_cmds.append(cmd)
                return Mock(returncode=0)

            orig_is_dir = Path.is_dir

            def fake_is_dir(p: Path) -> bool:
                if p == Path('/Applications/Google Chrome.app'):
                    return True
                return orig_is_dir(p)

            with (
                patch.object(ws.sys, 'platform', 'darwin'),
                patch.object(ws, 'resolve_chrome_executable', return_value=chrome_exe),
                patch.object(ws, 'playwright_available', return_value=True),
                patch.object(Path, 'is_dir', fake_is_dir),
                patch.object(ws.subprocess, 'run', side_effect=fake_run),
                patch.object(drv, '_listeners', side_effect=fake_listeners),
            ):
                drv._ensure_browser()

            self.assertEqual(len(seen_cmds), 1)
            cmd = seen_cmds[0]
            self.assertEqual(cmd[:5], ['/usr/bin/open', '-g', '-n', '-a', '/Applications/Google Chrome.app'])
            self.assertIn('--disable-backgrounding-occluded-windows', cmd)
            self.assertNotIn('--headless=new', cmd)
            self.assertEqual((root / 'WebSessionBrowser' / 'chrome.pid').read_text().strip(), '424242')
