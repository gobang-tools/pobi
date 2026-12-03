"""Tests for isolated Chrome WebSessionManager: safety gates, HMAC locking, AI stepping, and HTTP routes."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import web_session as ws  # noqa: E402
from ledger import Ledger, LedgerError  # noqa: E402
from service import listener  # noqa: E402


class _FakeDriver:
    def __init__(self):
        self.running = False
        self.clicks = []
        self.fills = []
        self.opened = []
        self.state = {
            'url': 'https://m.place.naver.com/restaurant/list?query=%EC%84%B1%EC%88%98%EB%8F%99',
            'title': '성수동 맛집 검색 · 네이버 플레이스',
            'excerpt': '성수동 파스타 010-1234-5678 예약 가능 시간 19:00 user@example.com',
            'gate': None,
            'buttons': [
                {'id': 0, 'label': '오후 7시'},
                {'id': 1, 'label': '예약 확정하기'},
                {'id': 2, 'label': '보증금 결제'},
            ],
            'inputs': [
                {'id': 0, 'label': '식당 검색', 'kind': 'search'},
            ],
            'screenshot_b64': 'FAKEJPG',
        }

    def is_running(self):
        return self.running

    def open_url(self, url):
        self.running = True
        self.opened.append(url)
        return dict(self.state)

    def observe(self):
        return dict(self.state)

    def click(self, target_id):
        self.clicks.append(target_id)
        return dict(self.state)

    def fill(self, target_id, value, *, submit=False):
        self.fills.append((target_id, value, submit))
        return dict(self.state)

    def close_tab(self):
        was = self.running
        self.running = False
        return was


class WebSessionTests(unittest.TestCase):
    def test_url_and_input_safety_guards(self):
        self.assertEqual(ws.classify_url_safety('https://app.catchtable.co.kr/'), None)
        self.assertEqual(ws.classify_url_safety('https://nid.naver.com/nidlogin.login'), 'login')
        self.assertEqual(ws.classify_url_safety('https://pay.naver.com/order'), 'payment')
        self.assertEqual(ws.classify_url_safety('https://ok.kbstar.com/'), 'blocked')
        self.assertEqual(ws.classify_url_safety('http://127.0.0.1:8080/'), 'blocked')

        with self.assertRaises(LedgerError) as err:
            ws.validate_safe_input('https://evil.example')
        self.assertEqual(err.exception.status, 400)

        with self.assertRaises(LedgerError) as pii:
            ws.validate_safe_input('010-1234-5678')
        self.assertEqual(pii.exception.status, 400)

    def test_observation_redacts_pii_and_enforces_snapshot_approval_and_payment_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            mgr = ws.WebSessionManager(Path(tmp), driver=driver)

            obs = mgr.run('open', {'site': 'naver_booking', 'query': '성수동 파스타'}, 'dev-1')
            self.assertEqual(obs['title'], '성수동 맛집 검색 · 네이버 플레이스')
            self.assertNotIn('010-1234-5678', obs['excerpt'])
            self.assertNotIn('user@example.com', obs['excerpt'])
            self.assertIn('[REDACTED]', obs['excerpt'])
            self.assertEqual(obs['screenshot_b64'], 'FAKEJPG')

            # Safe non-commit button clicks immediately with matching snapshot_id.
            res = mgr.run('act', {'kind': 'click', 'snapshot_id': obs['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(res['acted'], '“오후 7시” 선택 완료')
            self.assertEqual(driver.clicks, [0])

            # Payment button is hard blocked (403).
            with self.assertRaises(LedgerError) as pay:
                mgr.run('act', {'kind': 'click', 'snapshot_id': res['observation']['snapshot_id'], 'target_id': 2, 'approved': True}, 'dev-1')
            self.assertEqual(pay.exception.status, 403)

            # Commit button rejects without approved=True (409), succeeds with approved=True.
            with self.assertRaises(LedgerError) as need_ok:
                mgr.run('act', {'kind': 'click', 'snapshot_id': res['observation']['snapshot_id'], 'target_id': 1}, 'dev-1')
            self.assertEqual(need_ok.exception.status, 409)

            # Stale snapshot rejects with 409.
            with self.assertRaises(LedgerError) as stale:
                mgr.run('act', {'kind': 'click', 'snapshot_id': 'stale-id', 'target_id': 0}, 'dev-1')
            self.assertEqual(stale.exception.status, 409)

            res2 = mgr.run('act', {'kind': 'click', 'snapshot_id': res['observation']['snapshot_id'], 'target_id': 1, 'approved': True}, 'dev-1')
            self.assertEqual(driver.clicks, [0, 1])
            self.assertEqual(res2['acted'], '“예약 확정하기” 선택 완료')

            # Safe input fill succeeds.
            res3 = mgr.run('act', {'kind': 'fill', 'snapshot_id': res2['observation']['snapshot_id'], 'target_id': 0, 'value': '파스타', 'submit': True}, 'dev-1')
            self.assertEqual(driver.fills, [(0, '파스타', True)])
            self.assertEqual(res3['acted'], '“식당 검색” 입력 완료')

    def test_gates_halt_automation_and_hide_login_screenshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            mgr = ws.WebSessionManager(Path(tmp), driver=driver)

            driver.state['gate'] = 'login'
            obs_login = mgr.run('open', {'site': 'catchtable'}, 'dev-1')
            self.assertEqual(obs_login['gate'], 'login')
            self.assertIsNone(obs_login['screenshot_b64'])
            self.assertEqual(obs_login['excerpt'], '')
            with self.assertRaises(LedgerError) as halted:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs_login['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(halted.exception.status, 409)

            driver.state['gate'] = 'captcha'
            obs_cap = mgr.run('observe', {}, 'dev-1')
            self.assertEqual(obs_cap['gate'], 'captcha')
            with self.assertRaises(LedgerError) as cap_halt:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs_cap['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(cap_halt.exception.status, 409)

    def test_ai_step_pauses_before_commit_buttons_and_executes_safe_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            gemini = Mock()
            client = Mock()
            client.status.return_value = {'connected': True}
            gemini._client.return_value = client
            mgr = ws.WebSessionManager(Path(tmp), gemini=gemini, driver=driver)

            obs = mgr.run('open', {'site': 'naver_booking'}, 'dev-1')

            # Safe step -> clicks non-commit button 0.
            client.answer_with_instructions.return_value = json.dumps({
                'decision': 'click', 'target_id': 0, 'value': None, 'reason': '오후 7시 시간을 고릅니다.',
            })
            step1 = mgr.run('act', {'kind': 'ai_step', 'snapshot_id': obs['snapshot_id'], 'goal': '오후 7시 예약하기'}, 'dev-1')
            self.assertEqual(step1['acted'], '“오후 7시” 선택 완료')
            self.assertIsNone(step1['pending_approval'])
            self.assertEqual(driver.clicks, [0])

            # Commit step -> NEVER clicks; returns pending_approval!
            client.answer_with_instructions.return_value = json.dumps({
                'decision': 'click', 'target_id': 1, 'value': None, 'reason': '최종 예약 확정 버튼을 누를 차례입니다.',
            })
            step2 = mgr.run('act', {'kind': 'ai_step', 'snapshot_id': step1['observation']['snapshot_id'], 'goal': '예약 확정'}, 'dev-1')
            self.assertIsNone(step2['acted'])
            self.assertEqual(driver.clicks, [0])
            self.assertEqual(step2['pending_approval']['target_id'], 1)
            self.assertEqual(step2['pending_approval']['label'], '예약 확정하기')

    def test_bus_presets_live_steer_and_auto_loop_stop_at_commit_or_gate(self):
        self.assertIn('kobus', ws.SITES)
        self.assertEqual(ws.SITES['kobus']['url'], 'https://www.kobus.co.kr/main.do')
        self.assertIn('tmoney_bus', ws.SITES)
        self.assertEqual(ws.SITES['tmoney_bus']['url'], 'https://txbus.t-money.co.kr/')

        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            driver.state.update({
                'url': 'https://www.kobus.co.kr/main.do',
                'title': '고속버스 티머니 예매',
                'excerpt': '강릉 -> 서울경부 18:00 배차 조회',
                'buttons': [
                    {'id': 0, 'label': '조회하기'},
                    {'id': 1, 'label': '18:00 우등 선택'},
                    {'id': 2, 'label': '예매 확정하기'},
                ],
                'inputs': [{'id': 0, 'label': '출발지', 'kind': 'text'}],
            })
            gemini = Mock()
            client = Mock()
            client.status.return_value = {'connected': True}
            gemini._client.return_value = client
            mgr = ws.WebSessionManager(Path(tmp), gemini=gemini, driver=driver)

            obs = mgr.run('open', {'site': 'kobus'}, 'dev-1')
            # Queue a steer note before starting auto_loop (should reject URL/PII and accept valid Korean note).
            with self.assertRaises(LedgerError):
                mgr.run('steer', {'note': 'https://evil.example'}, 'dev-1')
            st_res = mgr.run('steer', {'note': '18시 30분 우등도 확인해 줘'}, 'dev-1')
            self.assertEqual(st_res['queued'], True)

            seen_prompts = []

            def fake_step(instructions, prompt, history=None):
                seen_prompts.append((instructions, prompt))
                if len(seen_prompts) == 1:
                    return json.dumps({'decision': 'click', 'target_id': 0, 'reason': '배차 조회'})
                if len(seen_prompts) == 2:
                    return json.dumps({'decision': 'click', 'target_id': 1, 'reason': '18:00 우등 선택'})
                return json.dumps({'decision': 'click', 'target_id': 2, 'reason': '예매 확정 직전 승인 대기'})

            client.answer_with_instructions.side_effect = fake_step
            loop_res = mgr.run('act', {
                'kind': 'auto_loop',
                'snapshot_id': obs['snapshot_id'],
                'goal': '강릉에서 서울 금요일 18시 고속버스 찾아줘',
                'max_steps': 5,
                'site': 'kobus',
            }, 'dev-1')

            self.assertEqual(driver.clicks, [0, 1])
            self.assertEqual(len(loop_res['steps']), 3)
            self.assertEqual(loop_res['pending_approval']['target_id'], 2)
            self.assertEqual(loop_res['pending_approval']['label'], '예매 확정하기')
            # First step consumed the live steer note and selective kobus playbook.
            self.assertIn('18시 30분 우등도 확인해 줘', seen_prompts[0][1])
            self.assertIn('고속버스 예매(KOBUS)', seen_prompts[0][0])

            # Gate on subsequent step stops loop safely without clicking further.
            driver2 = _FakeDriver()
            mgr2 = ws.WebSessionManager(Path(tmp) / 'm2', gemini=gemini, driver=driver2)
            obs2 = mgr2.run('open', {'site': 'kobus'}, 'dev-1')
            calls = [0]

            def click_then_gate(instructions, prompt, history=None):
                calls[0] += 1
                if calls[0] == 1:
                    driver2.state['gate'] = 'login'
                    return json.dumps({'decision': 'click', 'target_id': 0, 'reason': '조회'})
                return json.dumps({'decision': 'click', 'target_id': 1, 'reason': 'should not run'})

            client.answer_with_instructions.side_effect = click_then_gate
            gated_res = mgr2.run('act', {
                'kind': 'auto_loop',
                'snapshot_id': obs2['snapshot_id'],
                'goal': '배차 확인',
                'max_steps': 4,
            }, 'dev-1')
            self.assertEqual(calls[0], 1)
            self.assertIsNone(gated_res['pending_approval'])
            self.assertEqual(gated_res['observation']['gate'], 'login')

    def test_http_web_session_routes_enforce_auth_and_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            db = Ledger(folder / 'ledger.sqlite')
            mobile = db.create_device('iPhone 15 Pro Max', role='mobile')
            dm = db.create_device('Discord DM', role='discord')
            driver = _FakeDriver()
            mgr = ws.WebSessionManager(folder / 'wb', driver=driver)

            srv = listener('127.0.0.1', 0, db, threading.Event(), web_session=mgr)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            port = srv.server_address[1]

            def send(method, path, token=None, body=None):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                headers = {'Content-Type': 'application/json'} if body is not None else {}
                if token:
                    headers['Authorization'] = f'Bearer {token}'
                raw = json.dumps(body) if body is not None else None
                conn.request(method, path, raw, headers)
                resp = conn.getresponse()
                data = json.loads(resp.read())
                conn.close()
                return resp.status, data

            self.assertEqual(send('GET', '/v1/web-session/status')[0], 401)
            self.assertEqual(send('GET', '/v1/web-session/status', token=dm['token'])[0], 403)
            st, sdata = send('GET', '/v1/web-session/status', token=mobile['token'])
            self.assertEqual(st, 200)
            self.assertFalse(sdata['running'])

            st2, odata = send('POST', '/v1/web-session/open', token=mobile['token'], body={'site': 'catchtable'})
            self.assertEqual(st2, 200)
            self.assertTrue(driver.running)
            self.assertIn('snapshot_id', odata)

            st3, cdata = send('POST', '/v1/web-session/close_tab', token=mobile['token'], body={})
            self.assertEqual(st3, 200)
            self.assertTrue(cdata['closed'])


if __name__ == '__main__':
    unittest.main()
