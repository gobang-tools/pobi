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
        # Simulates DOM drift between the server's re-observe and the real click.
        self.live_buttons = {}
        self.live_inputs = {}
        # Target ids whose click dies inside the browser driver (Playwright timeout, navigation mid-read).
        self.fail_clicks = set()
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

    def click(self, target_id, guard=None):
        if target_id in self.fail_clicks:
            raise RuntimeError('Locator.click: Timeout 5000ms exceeded.')
        if guard is not None:
            live = self.live_buttons.get(target_id) or next(b for b in self.state['buttons'] if b['id'] == target_id)
            if not guard(str(live.get('label') or ''), str(live.get('ctx') or '')):
                raise LedgerError(409, ws._SCREEN_CHANGED)
        self.clicks.append(target_id)
        return dict(self.state)

    def fill(self, target_id, value, *, submit=False, guard=None):
        if guard is not None:
            live = self.live_inputs.get(target_id) or next(i for i in self.state['inputs'] if i['id'] == target_id)
            if not guard(str(live.get('label') or ''), str(live.get('kind') or '')):
                raise LedgerError(409, ws._SCREEN_CHANGED)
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

    def _open_with_state(self, tmp, **state):
        driver = _FakeDriver()
        mgr = ws.WebSessionManager(Path(tmp), driver=driver)
        mgr.run('open', {'site': 'naver_booking', 'query': '성수동 파스타'}, 'dev-1')
        driver.state = {'title': '목록', 'excerpt': '', 'gate': None, 'inputs': [], 'screenshot_b64': None, **state}
        return driver, mgr, mgr.run('observe', {}, 'dev-1')

    def test_rail_row_shift_behind_identical_labels_invalidates_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            same = [{'id': 0, 'label': '좌석선택'}, {'id': 1, 'label': '좌석선택'}]
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://www.korail.com/ticket/search/list',
                buttons=same,
                rail_rows=[
                    {'train': 'KTX 101', 'departure': '08:05', 'arrival': '10:45', 'bookButtonId': 0},
                    {'train': 'KTX 103', 'departure': '08:35', 'arrival': '11:15', 'bookButtonId': 1},
                ],
            )
            # KTX 101 departs: every row moves up one slot, button labels and ids stay identical.
            driver.state = {
                **driver.state,
                'rail_rows': [
                    {'train': 'KTX 103', 'departure': '08:35', 'arrival': '11:15', 'bookButtonId': 0},
                    {'train': 'KTX 105', 'departure': '09:05', 'arrival': '11:45', 'bookButtonId': 1},
                ],
            }
            with self.assertRaises(LedgerError) as stale:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(stale.exception.status, 409)
            self.assertEqual(driver.clicks, [])

    def test_row_context_shift_behind_duplicate_labels_invalidates_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/list',
                buttons=[
                    {'id': 0, 'label': '선택', 'ctx': '오후 6시 2명 선택'},
                    {'id': 1, 'label': '선택', 'ctx': '오후 7시 2명 선택'},
                ],
            )
            driver.state = {
                **driver.state,
                'buttons': [
                    {'id': 0, 'label': '선택', 'ctx': '오후 7시 2명 선택'},
                    {'id': 1, 'label': '선택', 'ctx': '오후 8시 2명 선택'},
                ],
            }
            with self.assertRaises(LedgerError) as stale:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(stale.exception.status, 409)
            self.assertEqual(driver.clicks, [])

    def test_context_noise_around_unique_label_keeps_snapshot_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/1',
                buttons=[{'id': 0, 'label': '오후 7시', 'ctx': '오후 7시 · 3명이 보고 있어요'}],
            )
            driver.state = {**driver.state, 'buttons': [{'id': 0, 'label': '오후 7시', 'ctx': '오후 7시 · 5명이 보고 있어요'}]}
            res = mgr.run('act', {'kind': 'click', 'snapshot_id': obs['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(res['acted'], '“오후 7시” 선택 완료')
            self.assertEqual(driver.clicks, [0])
            self.assertNotIn('ctx', obs['buttons'][0])

    def test_click_is_refused_when_reused_node_was_relabelled_after_reobserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/1',
                buttons=[{'id': 0, 'label': '다음'}],
            )
            # SPA keeps the tagged node and swaps its text right after the server re-observed it.
            driver.live_buttons = {0: {'label': '결제하기'}}
            with self.assertRaises(LedgerError) as drift:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(drift.exception.status, 409)
            self.assertEqual(driver.clicks, [])

            driver.live_buttons = {}
            mgr.run('act', {'kind': 'click', 'snapshot_id': obs['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(driver.clicks, [0])

    def test_click_is_refused_when_duplicate_label_row_changed_after_reobserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/list',
                buttons=[
                    {'id': 0, 'label': '선택', 'ctx': '오후 6시 2명 선택'},
                    {'id': 1, 'label': '선택', 'ctx': '오후 7시 2명 선택'},
                ],
            )
            driver.live_buttons = {0: {'label': '선택', 'ctx': '오후 7시 2명 선택'}}
            with self.assertRaises(LedgerError) as drift:
                mgr.run('act', {'kind': 'click', 'snapshot_id': obs['snapshot_id'], 'target_id': 0}, 'dev-1')
            self.assertEqual(drift.exception.status, 409)
            self.assertEqual(driver.clicks, [])

    def test_ai_step_click_is_refused_when_node_was_relabelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/1',
                buttons=[{'id': 0, 'label': '다음'}],
            )
            client = Mock()
            client.answer_with_instructions.return_value = json.dumps({'decision': 'click', 'target_id': 0, 'reason': '다음 단계'})
            driver.live_buttons = {0: {'label': '예약 확정하기'}}
            with self.assertRaises(LedgerError) as drift:
                mgr._ai_step(obs, '예약', None, client=client, sub=object())
            self.assertEqual(drift.exception.status, 409)
            self.assertEqual(driver.clicks, [])

    def test_fill_plan_picks_select_option_by_label_value_or_unique_part(self):
        options = [
            {'label': '성인 1명', 'value': '1'},
            {'label': '성인 2명', 'value': '2'},
            {'label': '매진', 'value': '9', 'disabled': True},
        ]
        self.assertEqual(ws._fill_plan('select', '성인 2명', options), ('select', 1))
        self.assertEqual(ws._fill_plan('select', '2', options), ('select', 1))
        self.assertEqual(ws._fill_plan('select', '2명', options), ('select', 1))
        # Ambiguous, missing and disabled choices are refused with the choices the page really offers.
        for value in ('성인', '3명', '매진'):
            with self.subTest(value=value), self.assertRaises(LedgerError) as miss:
                ws._fill_plan('select', value, options)
            self.assertEqual(miss.exception.status, 400)
            self.assertIn('성인 1명', str(miss.exception))
            self.assertNotIn('매진', str(miss.exception).split('고를 수 있는 값')[-1])

    def test_fill_plan_rewrites_korean_dates_and_times_into_native_input_formats(self):
        cases = [
            ('date', '2026.12.25', '2026-12-25'),
            ('date', '2026년 12월 5일', '2026-12-05'),
            ('date', '20261225', '2026-12-25'),
            ('date', '2026/1/9', '2026-01-09'),
            ('date', '2026. 12. 25.', '2026-12-25'),
            ('time', '오후 7시 30분', '19:30'),
            ('time', '9:05', '09:05'),
            ('datetime-local', '2026-12-25 오후 7시', '2026-12-25T19:00'),
            ('datetime-local', '2026-12-25T08:30', '2026-12-25T08:30'),
            ('month', '2026년 3월', '2026-03'),
            ('month', '2026-11', '2026-11'),
            ('week', '2026-W07', '2026-W07'),
            ('number', '1,200', '1200'),
            ('number', '-2.5', '-2.5'),
            ('text', '성수동 파스타', '성수동 파스타'),
            ('search', '파스타', '파스타'),
            ('textarea', '창가 자리 부탁드려요', '창가 자리 부탁드려요'),
        ]
        for kind, value, expected in cases:
            with self.subTest(kind=kind, value=value):
                self.assertEqual(ws._fill_plan(kind, value), ('fill', expected))

    def test_fill_plan_refuses_values_the_control_cannot_hold(self):
        # A date without a year is not guessed: the wrong year would silently search the wrong day.
        bad = [
            ('date', '12월 25일'), ('date', '2026-02-30'), ('date', '내일'),
            ('time', '저녁쯤'), ('time', '25:00'),
            ('datetime-local', '2026-12-25'), ('month', '2026-13'), ('week', '2026-W60'),
            ('number', '두 개'), ('number', '1e309'), ('number', 'nan'), ('number', '１２'),
        ]
        for kind, value in bad:
            with self.subTest(kind=kind, value=value), self.assertRaises(LedgerError) as refused:
                ws._fill_plan(kind, value)
            self.assertEqual(refused.exception.status, 400)

    def test_fill_plan_reaches_options_deep_in_a_long_select(self):
        stations = [{'label': f'터미널 {n}', 'value': str(n)} for n in range(300)]
        self.assertEqual(ws._fill_plan('select', '터미널 287', stations), ('select', 287))
        self.assertIn('slice(0, 500)', ws._LIVE_INPUT_JS)

    def test_ai_step_fill_runs_when_input_still_matches_its_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/1',
                buttons=[],
                inputs=[{'id': 0, 'label': '식당 검색', 'kind': 'search'}],
            )
            client = Mock()
            client.answer_with_instructions.return_value = json.dumps(
                {'decision': 'fill', 'target_id': 0, 'value': '파스타', 'reason': '검색어 입력'})
            res = mgr._ai_step(obs, '파스타 찾기', None, client=client, sub=object())
            self.assertEqual(res['acted'], '“식당 검색” 입력 완료')
            self.assertEqual(driver.fills, [(0, '파스타', True)])

    def test_fill_plan_refuses_kinds_without_a_handler(self):
        for kind in ('color', 'range', 'password', 'file', 'checkbox', ''):
            with self.subTest(kind=kind), self.assertRaises(LedgerError) as refused:
                ws._fill_plan(kind, '1')
            self.assertEqual(refused.exception.status, 409)

    def test_inspector_only_lists_kinds_that_fill_can_handle(self):
        listed = set(json.loads(ws._INSPECT_DOM_JS.split('const fillKinds = ', 1)[1].split(';', 1)[0]))
        self.assertEqual(listed, set(ws._FILL_KINDS))
        self.assertIn('select', listed)
        self.assertFalse(listed & {'password', 'file', 'hidden', 'checkbox', 'radio', 'color', 'range'})

    def test_fill_is_refused_when_reused_input_was_relabelled_after_reobserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/1',
                buttons=[],
                inputs=[{'id': 0, 'label': '식당 검색', 'kind': 'search'}],
            )
            driver.live_inputs = {0: {'label': '요청사항', 'kind': 'search'}}
            with self.assertRaises(LedgerError) as drift:
                mgr.run('act', {'kind': 'fill', 'snapshot_id': obs['snapshot_id'], 'target_id': 0, 'value': '파스타'}, 'dev-1')
            self.assertEqual(drift.exception.status, 409)
            self.assertEqual(driver.fills, [])

    def test_fill_is_refused_when_reused_input_changed_kind_after_reobserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/1',
                buttons=[],
                inputs=[{'id': 0, 'label': '날짜', 'kind': 'date'}],
            )
            driver.live_inputs = {0: {'label': '날짜', 'kind': 'text'}}
            with self.assertRaises(LedgerError) as drift:
                mgr.run('act', {'kind': 'fill', 'snapshot_id': obs['snapshot_id'], 'target_id': 0, 'value': '2026-12-25'}, 'dev-1')
            self.assertEqual(drift.exception.status, 409)
            self.assertEqual(driver.fills, [])

    def test_fill_goes_through_when_input_still_matches_its_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/1',
                buttons=[],
                inputs=[{'id': 0, 'label': '인원', 'kind': 'select'}],
            )
            res = mgr.run('act', {'kind': 'fill', 'snapshot_id': obs['snapshot_id'], 'target_id': 0, 'value': '2명'}, 'dev-1')
            self.assertEqual(res['acted'], '“인원” 입력 완료')
            self.assertEqual(driver.fills, [(0, '2명', False)])

    def test_ai_step_fill_is_refused_when_input_was_relabelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, obs = self._open_with_state(
                tmp,
                url='https://m.place.naver.com/restaurant/1',
                buttons=[],
                inputs=[{'id': 0, 'label': '식당 검색', 'kind': 'search'}],
            )
            client = Mock()
            client.answer_with_instructions.return_value = json.dumps(
                {'decision': 'fill', 'target_id': 0, 'value': '파스타', 'reason': '검색어 입력'})
            driver.live_inputs = {0: {'label': '요청사항', 'kind': 'search'}}
            with self.assertRaises(LedgerError) as drift:
                mgr._ai_step(obs, '파스타 찾기', None, client=client, sub=object())
            self.assertEqual(drift.exception.status, 409)
            self.assertEqual(driver.fills, [])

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
                'url': 'https://app.catchtable.co.kr/',
                'title': '캐치테이블 예약',
                'excerpt': '강남 식당 18:00 자리 조회',
                'buttons': [
                    {'id': 0, 'label': '조회하기'},
                    {'id': 1, 'label': '18:00 2인 선택'},
                    {'id': 2, 'label': '예약 확정하기'},
                ],
                'inputs': [{'id': 0, 'label': '식당명', 'kind': 'text'}],
            })
            gemini = Mock()
            client = Mock()
            client.status.return_value = {'connected': True}
            gemini._client.return_value = client
            mgr = ws.WebSessionManager(Path(tmp), gemini=gemini, driver=driver)

            obs = mgr.run('open', {'site': 'catchtable'}, 'dev-1')
            # Queue a steer note before starting auto_loop (should reject URL/PII and accept valid Korean note).
            with self.assertRaises(LedgerError):
                mgr.run('steer', {'note': 'https://evil.example'}, 'dev-1')
            st_res = mgr.run('steer', {'note': '18시 30분 자리도 확인해 줘'}, 'dev-1')
            self.assertEqual(st_res['queued'], True)

            seen_prompts = []

            def fake_step(instructions, prompt, history=None):
                seen_prompts.append((instructions, prompt))
                if len(seen_prompts) == 1:
                    return json.dumps({'decision': 'click', 'target_id': 0, 'reason': '자리 조회'})
                if len(seen_prompts) == 2:
                    return json.dumps({'decision': 'click', 'target_id': 1, 'reason': '18:00 2인 선택'})
                return json.dumps({'decision': 'click', 'target_id': 2, 'reason': '예약 확정 직전 승인 대기'})

            client.answer_with_instructions.side_effect = fake_step
            loop_res = mgr.run('act', {
                'kind': 'auto_loop',
                'snapshot_id': obs['snapshot_id'],
                'goal': '강남 식당 금요일 18시 캐치테이블 찾아줘',
                'max_steps': 5,
                'site': 'catchtable',
            }, 'dev-1')

            self.assertEqual(driver.clicks, [0, 1])
            self.assertEqual(len(loop_res['steps']), 3)
            self.assertEqual(loop_res['pending_approval']['target_id'], 2)
            self.assertEqual(loop_res['pending_approval']['label'], '예약 확정하기')
            # First step consumed the live steer note and selective catchtable playbook.
            self.assertIn('18시 30분 자리도 확인해 줘', seen_prompts[0][1])
            self.assertIn('캐치테이블', seen_prompts[0][0])

            # Gate on subsequent step stops loop safely without clicking further.
            driver2 = _FakeDriver()
            mgr2 = ws.WebSessionManager(Path(tmp) / 'm2', gemini=gemini, driver=driver2)
            obs2 = mgr2.run('open', {'site': 'catchtable'}, 'dev-1')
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

    def _kobus_loop(self, tmp, plan, *, on_call=None):
        driver = _FakeDriver()
        driver.state.update({
            'url': 'https://app.catchtable.co.kr/',
            'title': '캐치테이블 예약',
            'excerpt': '강남 식당 18:00 자리 조회',
            'buttons': [
                {'id': 0, 'label': '조회하기'},
                {'id': 1, 'label': '18:00 2인 선택'},
                {'id': 2, 'label': '시간 보기'},
            ],
            'inputs': [],
        })
        gemini, client = Mock(), Mock()
        client.status.return_value = {'connected': True}
        gemini._client.return_value = client
        calls = [0]

        def answer(instructions, prompt, history=None):
            calls[0] += 1
            if on_call is not None:
                on_call(calls[0], driver)
            return json.dumps({'decision': 'click', 'target_id': plan[calls[0] - 1], 'reason': f'{calls[0]}번째 판단'})

        client.answer_with_instructions.side_effect = answer
        mgr = ws.WebSessionManager(Path(tmp), gemini=gemini, driver=driver)
        obs = mgr.run('open', {'site': 'catchtable'}, 'dev-1')
        body = {'kind': 'auto_loop', 'snapshot_id': obs['snapshot_id'], 'goal': '강남 식당 18시 예약', 'max_steps': 4, 'site': 'catchtable'}
        return driver, mgr, body, calls

    def test_auto_loop_keeps_executed_steps_when_later_click_dies_in_driver(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, body, calls = self._kobus_loop(tmp, [0, 1, 2])
            driver.fail_clicks = {1}
            with self.assertLogs(level='WARNING') as logs:
                res = mgr.run('act', body, 'dev-1')

            self.assertIn('step 2 failed (RuntimeError)', logs.output[0])
            self.assertEqual(driver.clicks, [0])
            self.assertEqual(calls[0], 2)
            self.assertEqual([s['step'] for s in res['steps']], [1, 2])
            self.assertEqual(res['steps'][0]['acted'], '“조회하기” 선택 완료')
            self.assertIsNone(res['steps'][1]['acted'])
            self.assertEqual(res['acted'], '“조회하기” 선택 완료')
            self.assertIn('다시 확인', res['reason'])
            self.assertNotIn('Timeout', res['reason'])
            self.assertIsNone(res['pending_approval'])
            self.assertTrue(res['observation']['snapshot_id'])
            self.assertFalse(mgr.run('progress', {}, 'dev-1')['active'])

    def test_auto_loop_keeps_executed_steps_when_later_click_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            def relabel_before_second_click(call, driver):
                if call == 2:
                    driver.live_buttons = {1: {'label': '결제하기'}}

            driver, mgr, body, calls = self._kobus_loop(tmp, [0, 1, 2], on_call=relabel_before_second_click)
            res = mgr.run('act', body, 'dev-1')

            self.assertEqual(driver.clicks, [0])
            self.assertEqual(len(res['steps']), 2)
            self.assertEqual(res['steps'][0]['acted'], '“조회하기” 선택 완료')
            self.assertIsNone(res['steps'][1]['acted'])
            self.assertEqual(res['reason'], ws._SCREEN_CHANGED)

    def test_auto_loop_first_step_refusal_still_reports_its_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, body, calls = self._kobus_loop(tmp, [0, 1, 2])
            driver.live_buttons = {0: {'label': '결제하기'}}
            with self.assertRaises(LedgerError) as refused:
                mgr.run('act', body, 'dev-1')
            self.assertEqual(refused.exception.status, 409)
            self.assertEqual(driver.clicks, [])

    def test_auto_loop_first_step_driver_failure_stops_with_reason_instead_of_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, mgr, body, calls = self._kobus_loop(tmp, [0, 1, 2])
            driver.fail_clicks = {0}
            with self.assertLogs(level='WARNING') as logged:
                res = mgr.run('act', body, 'dev-1')

            self.assertEqual(driver.clicks, [])
            self.assertIsNone(res['acted'])
            self.assertEqual(len(res['steps']), 1)
            self.assertIsNone(res['steps'][0]['acted'])
            self.assertIn('다시 확인', res['reason'])
            self.assertTrue(any('RuntimeError' in line for line in logged.output))
            self.assertFalse(any('Timeout' in line for line in logged.output))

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

    def test_naver_place_search_url_uses_percent20_and_strips_schedule_tokens(self):
        url = ws.build_naver_place_search_url(
            '강남 아웃백 스테이크하우스 토요일 저녁 7시 2명',
            '강남 아웃백 토요일 저녁 7시 2명 네이버 예약해줘',
        )
        self.assertNotIn('+', url)
        self.assertIn('https://m.place.naver.com/restaurant/list?query=', url)
        self.assertIn('%20', url)
        from urllib.parse import unquote
        decoded = unquote(url.split('query=', 1)[1])
        self.assertEqual(decoded, '강남 아웃백 스테이크하우스')
        # Keep digits that are part of the venue name itself (e.g. 7번가 피자)
        url2 = ws.build_naver_place_search_url('7번가 피자 강남점 내일 오후 6시 30분 3명 예약', '')
        self.assertNotIn('+', url2)
        self.assertEqual(unquote(url2.split('query=', 1)[1]), '7번가 피자 강남점')

    def test_format_observation_drops_readonly_inputs_and_inspect_js_exposes_picker(self):
        self.assertIn('meta.readonly', ws._INSPECT_DOM_JS)
        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            driver.state = {
                'url': 'https://www.korail.com/ticket/search/general',
                'title': '코레일 승차권예매',
                'excerpt': '출발 서울 도착 부산 출발일 2026-12-07(월) 08:00 열차 조회',
                'gate': None,
                'buttons': [{'id': 0, 'label': '열차 조회'}],
                'inputs': [
                    {'id': 0, 'label': '출발일', 'kind': 'text', 'readonly': True, 'value': '2026-12-07(월) 08:00'},
                    {'id': 1, 'label': '메모', 'kind': 'text', 'readonly': False, 'value': ''},
                ],
                'screenshot_b64': 'FAKEJPG',
            }
            mgr = ws.WebSessionManager(Path(tmp) / 'wb', driver=driver)
            obs = mgr.run('open', {'site': 'korail'}, 'dev-1')
            self.assertEqual([i['label'] for i in obs['inputs']], ['메모'])

    def test_wait_for_settled_dom_waits_past_loading_spinner(self):
        class _FakePage:
            def __init__(self):
                self.url = 'https://m.place.naver.com/restaurant/list?query=%EA%B0%95%EB%82%A8'
                self.waits = 0
                self.frames = [
                    {'excerpt': '로딩중', 'buttons': [], 'inputs': [], 'hasCaptcha': False, 'hasPassword': False, 'hasOtp': False},
                    {'excerpt': '로딩중', 'buttons': [], 'inputs': [], 'hasCaptcha': False, 'hasPassword': False, 'hasOtp': False},
                    {'excerpt': '강남 아웃백 스테이크하우스', 'buttons': [{'id': 0, 'label': '아웃백 강남점'}], 'inputs': [], 'hasCaptcha': False, 'hasPassword': False, 'hasOtp': False},
                    {'excerpt': '강남 아웃백 스테이크하우스', 'buttons': [{'id': 0, 'label': '아웃백 강남점'}], 'inputs': [], 'hasCaptcha': False, 'hasPassword': False, 'hasOtp': False},
                ]
                self.idx = 0

            def evaluate(self, _js):
                val = self.frames[min(self.idx, len(self.frames) - 1)]
                self.idx += 1
                return val

            def wait_for_timeout(self, _ms):
                self.waits += 1

        driver = ws._PlaywrightCdpDriver(Path('/tmp/unused-settle-test'), 9399, headless=True)
        page = _FakePage()
        settled = driver._wait_for_settled_dom(page, max_wait_ms=2000, poll_ms=10)
        self.assertGreaterEqual(page.waits, 2)
        self.assertEqual(len(settled['buttons']), 1)
        self.assertEqual(settled['buttons'][0]['label'], '아웃백 강남점')

    def test_recipe_loop_dismisses_modal_skips_matched_slot_and_stops_pre_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            driver.state = {
                'url': 'https://www.korail.com/ticket/search/general',
                'title': '코레일 승차권예매',
                'excerpt': '2027년 설 연휴 안내 출발 서울 도착 부산 출발일 2026-12-11(금) 18:00 열차 조회',
                'gate': None,
                'buttons': [
                    {'id': 0, 'label': '창닫기'},
                    {'id': 1, 'label': '출발역: 서울'},
                    {'id': 2, 'label': '도착역: 부산'},
                    {'id': 3, 'label': '출발일: 2026-12-11(금) 18:00'},
                    {'id': 4, 'label': '열차 조회'},
                ],
                'inputs': [],
                'screenshot_b64': 'FAKEJPG',
            }
            orig_click = driver.click

            def smart_click(tid, *, guard=None):
                res = orig_click(tid, guard=guard)
                if tid == 0:
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '출발역: 서울'},
                        {'id': 1, 'label': '도착역: 부산'},
                        {'id': 2, 'label': '출발일: 2026-12-11(금) 18:00'},
                        {'id': 3, 'label': '열차 조회'},
                    ]
                    driver.state['excerpt'] = '출발 서울 도착 부산 출발일 2026-12-11(금) 18:00 열차 조회'
                elif tid == 3:
                    driver.state['url'] = 'https://www.korail.com/ticket/reservation/confirm'
                    driver.state['excerpt'] = 'KTX 105 서울 18:00 → 부산 20:35 운임 59,800원 좌석 확인 결제하기'
                    driver.state['buttons'] = [{'id': 0, 'label': '결제하기'}]
                return dict(driver.state)

            driver.click = smart_click

            class _StubHub:
                def is_zero_cost_locked(self):
                    return True

                def has_usable_model(self):
                    return True

                def generate_structured(self, _inst, _prompt):
                    return json.dumps({'decision': 'done', 'reason': '확인 완료'})

            mgr = ws.WebSessionManager(Path(tmp) / 'wb', driver=driver, model_hub=_StubHub())
            opened = mgr.run(
                'open',
                {'site': 'korail', 'query': '2026-12-11 서울 부산 18:00', 'goal': '2026-12-11 서울→부산 18:00 이후 KTX'},
                'dev-1',
            )
            res = mgr.run(
                'act',
                {
                    'kind': 'auto_loop',
                    'snapshot_id': opened['snapshot_id'],
                    'goal': '2026-12-11 서울→부산 18:00 이후 KTX',
                    'provider': 'hub',
                    'site': 'korail',
                },
                'dev-1',
            )
            # Dismissed modal (0) -> skipped origin/dest/date (already matched!) -> clicked 열차 조회 (3) -> stopped at pre_checkout!
            self.assertEqual(driver.clicks, [0, 3])
            self.assertFalse(res.get('drift_detected'))
            self.assertIsNone(res.get('pending_approval'))
            self.assertIn('recipe_used', res)
            self.assertEqual(res['recipe_used'], 'korail')

    def test_recipe_loop_detects_drift_after_two_consecutive_misses_without_blind_click(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            driver.state = {
                'url': 'https://www.korail.com/ticket/search/general',
                'title': '개편된 코레일 화면',
                'excerpt': '전혀 다른 새 UI 텍스트',
                'gate': None,
                'buttons': [{'id': 0, 'label': '알수없는버튼'}],
                'inputs': [],
                'screenshot_b64': 'FAKEJPG',
            }

            class _StubHub:
                def is_zero_cost_locked(self):
                    return True

                def has_usable_model(self):
                    return True

                def generate_structured(self, _inst, _prompt):
                    return json.dumps({'decision': 'done', 'reason': '버튼 없음'})

            mgr = ws.WebSessionManager(Path(tmp) / 'wb', driver=driver, model_hub=_StubHub())
            opened = mgr.run(
                'open',
                {'site': 'korail', 'query': '2026-12-11 서울 부산 18:00', 'goal': '2026-12-11 서울→부산 18:00 이후 KTX'},
                'dev-1',
            )
            res = mgr.run(
                'act',
                {
                    'kind': 'auto_loop',
                    'snapshot_id': opened['snapshot_id'],
                    'goal': '2026-12-11 서울→부산 18:00 이후 KTX',
                    'provider': 'hub',
                    'site': 'korail',
                },
                'dev-1',
            )
            self.assertEqual(driver.clicks, [])
            self.assertTrue(res.get('drift_detected'))
            self.assertIn('화면이 바뀌었', res.get('reason') or '')

    def test_wait_for_settled_dom_raises_on_persistent_eval_error_and_stops_immediately_on_cc(self):
        class _BrokenPage:
            url = 'https://pay.example.com/'
            waits = 0

            def evaluate(self, _js):
                raise RuntimeError('eval blocked')

            def wait_for_timeout(self, _ms):
                self.waits += 1

        class _CcPage:
            url = 'https://shop.example.com/pay'
            waits = 0

            def evaluate(self, _js):
                return {'excerpt': '결제', 'buttons': [], 'inputs': [], 'hasCaptcha': False, 'hasPassword': False, 'hasOtp': False, 'hasCc': True}

            def wait_for_timeout(self, _ms):
                self.waits += 1

        driver = ws._PlaywrightCdpDriver(Path('/tmp/unused-settle-err'), 9399, headless=True)
        with self.assertRaises(LedgerError) as err:
            driver._wait_for_settled_dom(_BrokenPage(), max_wait_ms=30, poll_ms=5)
        self.assertEqual(err.exception.status, 502)

        cc_page = _CcPage()
        res = driver._wait_for_settled_dom(cc_page, max_wait_ms=2000, poll_ms=50)
        self.assertTrue(res['hasCc'])
        self.assertEqual(cc_page.waits, 0)

    def test_calendar_available_label_not_commit_and_korail_8003_triggers_captcha_gate(self):
        commit_avail, pay_avail = ws._classify_button('12. 12. (토) 예약가능')
        self.assertFalse(commit_avail)
        self.assertFalse(pay_avail)
        commit_confirm, _ = ws._classify_button('예약 확정하기')
        self.assertTrue(commit_confirm)
        commit_plain, _ = ws._classify_button('예약하기')
        self.assertTrue(commit_plain)
        self.assertIsNotNone(ws._CAPTCHA_TEXT.search('자동화된 요청으로 감지되어 차단되었습니다. CODE : -8003'))

    def test_naver_booking_recipe_clicks_exact_party_day_and_time_without_ambiguity(self):
        self.assertIn('_cell_', ws._INSPECT_DOM_JS)
        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            driver.state = {
                'url': 'https://m.place.naver.com/restaurant/list?query=%EA%B0%95%EB%82%A8%20%EC%95%84%EC%9B%83%EB%B0%B1',
                'title': '네이버 플레이스',
                'excerpt': '아웃백 강남롯데점',
                'gate': None,
                'buttons': [{'id': 0, 'label': '아웃백 강남롯데점'}],
                'inputs': [],
                'screenshot_b64': 'FAKEJPG',
            }
            orig_click = driver.click
            stage = {'n': 0}

            def flow_click(tid, *, guard=None):
                orig_click(tid, guard=guard)
                stage['n'] += 1
                if stage['n'] == 1:
                    driver.state['url'] = 'https://m.place.naver.com/restaurant/123/home'
                    driver.state['buttons'] = [{'id': 0, 'label': '인원, 날짜, 시간으로 검색'}]
                elif stage['n'] == 2:
                    driver.state['url'] = 'https://m.place.naver.com/restaurant/123/booking#realTimeBookingModal'
                    driver.state['excerpt'] = '예약하기 인원을 선택해 주세요 날짜 · 시간을 선택해 주세요'
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '12명'},
                        {'id': 1, 'label': '2명'},
                        {'id': 2, 'label': '12:00'},
                        {'id': 3, 'label': '12'},
                    ]
                elif stage['n'] == 3:
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '12명'},
                        {'id': 1, 'label': '2명', 'selected': True},
                        {'id': 2, 'label': '12:00'},
                        {'id': 3, 'label': '12'},
                    ]
                elif stage['n'] == 4:
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '17:00'},
                        {'id': 1, 'label': '7:00'},
                        {'id': 2, 'label': '다음'},
                    ]
                elif stage['n'] == 5:
                    driver.state['url'] = 'https://booking.naver.com/booking/6/bizes/123'
                    driver.state['excerpt'] = '예약 확인 2026-12-12 19:00 2명'
                    driver.state['buttons'] = [{'id': 0, 'label': '예약 확정'}]
                return dict(driver.state)

            driver.click = flow_click

            class _StubHub:
                def is_zero_cost_locked(self):
                    return True

                def has_usable_model(self):
                    return True

                def generate_structured(self, _inst, _prompt):
                    return json.dumps({'decision': 'click', 'target_id': 0, 'reason': '매장 선택'})

            mgr = ws.WebSessionManager(Path(tmp) / 'wb', driver=driver, model_hub=_StubHub())
            opened = mgr.run(
                'open',
                {'site': 'naver_booking', 'query': '강남 아웃백', 'goal': '강남 아웃백 2026-12-12 저녁 7시 2명 네이버 예약해줘'},
                'dev-1',
            )
            res = mgr.run(
                'act',
                {
                    'kind': 'auto_loop',
                    'snapshot_id': opened['snapshot_id'],
                    'goal': '강남 아웃백 2026-12-12 저녁 7시 2명 네이버 예약해줘',
                    'provider': 'hub',
                    'max_steps': 8,
                    'site': 'naver_booking',
                },
                'dev-1',
            )
            # Store(0) -> 인원/날짜/시간 검색(0) -> exact 2명(1) -> exact 12(3, NOT 12명/12:00) -> exact 7:00(1, NOT 17:00) -> stops pre_confirm!
            self.assertEqual(driver.clicks, [0, 0, 1, 3, 1])
            self.assertFalse(res.get('drift_detected'))
            self.assertEqual(res['observation']['naver_booking_analysis']['status'], 'pre_confirm')

    def test_payment_gate_ignores_kobus_info_notices_but_blocks_real_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = ws.WebSessionManager(Path(tmp) / 'wb', driver=_FakeDriver())
            # kobus.co.kr/main.do top nav & notice banner must NOT false-trigger payment gate
            info_obs = mgr._format_observation(
                {
                    'url': 'https://www.kobus.co.kr/main.do',
                    'title': '고속버스통합예매',
                    'excerpt': '이용안내 예매 안내 결제수단 안내 승차권 환불안내 비회원 카드 결제 중단 안내 2026.02.24',
                    'buttons': [
                        {'id': 0, 'label': '출발지 선택'},
                        {'id': 1, 'label': '도착지 선택'},
                        {'id': 2, 'label': '조회하기'},
                    ],
                    'inputs': [],
                }
            )
            self.assertIsNone(info_obs['gate'])

            # Real checkout / payment choice / card number / hasCc MUST still trigger payment gate
            for raw in (
                {
                    'url': 'https://www.kobus.co.kr/mrs/stplcfmpym.do',
                    'title': '결제정보입력',
                    'excerpt': '결제 수단 선택 신용카드 카드 번호 입력',
                    'buttons': [{'id': 0, 'label': '결제하기'}],
                    'inputs': [],
                },
                {
                    'url': 'https://www.kobus.co.kr/mrs/pay.do',
                    'title': '결제',
                    'excerpt': '신용카드 결제 진행',
                    'buttons': [{'id': 0, 'label': '확인'}],
                    'inputs': [],
                    'hasCc': True,
                },
            ):
                pay_obs = mgr._format_observation(raw)
                self.assertEqual(pay_obs['gate'], 'payment')

    def test_kobus_recipe_full_flow_dismisses_stacked_popups_and_stops_at_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _FakeDriver()
            driver.state.update({
                'url': 'https://www.kobus.co.kr/main.do',
                'title': '고속버스통합예매',
                'excerpt': '이용안내 결제수단 안내 비회원 카드 결제 중단 안내',
                'buttons': [
                    {'id': 0, 'label': '닫기'},
                    {'id': 1, 'label': '닫기'},
                    {'id': 2, 'label': '닫기'},
                ],
                'inputs': [],
            })
            clicked_labels = []
            popups_left = [3]

            def kobus_click(tid, guard=None):
                btn = next(b for b in driver.state['buttons'] if b['id'] == tid)
                lbl = btn['label']
                clicked_labels.append(lbl)
                driver.clicks.append(tid)
                if lbl == '닫기':
                    popups_left[0] -= 1
                    if popups_left[0] > 0:
                        driver.state['buttons'] = [{'id': i, 'label': '닫기'} for i in range(popups_left[0])]
                    else:
                        driver.state['buttons'] = [
                            {'id': 0, 'label': '출발지 선택'},
                            {'id': 1, 'label': '도착지 선택'},
                            {'id': 2, 'label': '가는날 선택 달력'},
                            {'id': 3, 'label': '조회하기'},
                        ]
                elif lbl == '출발지 선택':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '서울경부'},
                        {'id': 1, 'label': '센트럴시티(서울)'},
                        {'id': 2, 'label': '선택완료'},
                    ]
                elif lbl == '서울경부':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '서울경부', 'selected': True},
                        {'id': 1, 'label': '선택완료'},
                    ]
                elif lbl == '선택완료' and '도착지 선택' not in clicked_labels:
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '출발지 서울경부'},
                        {'id': 1, 'label': '도착지 선택'},
                        {'id': 2, 'label': '가는날 선택 달력'},
                        {'id': 3, 'label': '조회하기'},
                    ]
                elif lbl == '도착지 선택':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '선택완료'},
                        {'id': 1, 'label': '부산사상'},
                        {'id': 2, 'label': '부산'},
                    ]
                elif lbl == '부산':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '선택완료'},
                        {'id': 1, 'label': '부산', 'selected': True},
                    ]
                elif lbl == '선택완료':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '출발지 서울경부'},
                        {'id': 1, 'label': '도착지 부산'},
                        {'id': 2, 'label': '가는날 선택 달력'},
                        {'id': 3, 'label': '조회하기'},
                    ]
                elif lbl == '가는날 선택 달력':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '11'},
                        {'id': 1, 'label': '12'},
                    ]
                elif lbl == '11':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '출발지 서울경부'},
                        {'id': 1, 'label': '도착지 부산'},
                        {'id': 2, 'label': '가는날 선택 달력'},
                        {'id': 3, 'label': '조회하기'},
                    ]
                elif lbl == '조회하기':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '취소'},
                        {'id': 1, 'label': '동의'},
                    ]
                elif lbl == '동의':
                    driver.state['url'] = 'https://www.kobus.co.kr/mrs/alcnSrch.do'
                    driver.state['title'] = '예매정보입력(배차조회) | 고속버스통합예매'
                    driver.state['excerpt'] = '배차조회 2026. 12. 11. 금 출발 서울경부 도착 부산 요금정보 우등 43,300 원'
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '15'},
                        {'id': 1, 'label': '17'},
                        {'id': 2, 'label': '18 : 05 (주)천일고속 프리미엄 9 석'},
                    ]
                elif lbl == '17':
                    driver.state['buttons'] = [
                        {'id': 0, 'label': '17', 'selected': True},
                        {'id': 1, 'label': '17 : 50 (주)동양고속 프리미엄 11 석'},
                        {'id': 2, 'label': '18 : 05 (주)천일고속 프리미엄 9 석'},
                    ]
                return dict(driver.state)

            driver.click = kobus_click
            mgr = ws.WebSessionManager(Path(tmp) / 'wb', driver=driver)
            opened = mgr.run('open', {'site': 'kobus', 'goal': '2026-12-11 오후 6시 서울에서 부산 고속버스 예매해줘'}, 'dev-1')
            res = mgr.run(
                'act',
                {
                    'kind': 'auto_loop',
                    'snapshot_id': opened['snapshot_id'],
                    'goal': '2026-12-11 오후 6시 서울에서 부산 고속버스 예매해줘',
                    'provider': 'hub',
                    'max_steps': 8,
                    'site': 'kobus',
                },
                'dev-1',
            )
            self.assertEqual(
                clicked_labels,
                ['닫기', '닫기', '닫기', '출발지 선택', '서울경부', '선택완료', '도착지 선택', '부산', '선택완료', '가는날 선택 달력', '11', '조회하기', '동의', '17'],
            )
            self.assertEqual(res['recipe_used'], 'kobus')
            self.assertFalse(res['drift_detected'])
            self.assertIsNone(res['pending_approval'])
            self.assertIn('배차조회', res['reason'])



class StandaloneChromeTest(unittest.TestCase):
    """The standalone server launches and owns its Chrome on 9336."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.db = Ledger(str(self.root / 'tasks.sqlite'))

    def test_standalone_server_keeps_launching_driver_on_default_port(self):
        from unittest.mock import patch as _patch
        import event_browser
        with _patch.dict('os.environ', {}, clear=False) as env:
            env.pop('POBI_WEB_SESSION_PORT', None)
            srv = listener('127.0.0.1', 0, self.db, threading.Event())
        self.addCleanup(srv.server_close)
        self.assertIs(type(srv.web_session._driver), ws._PlaywrightCdpDriver)
        self.assertEqual(srv.web_session._driver.port, ws.DEFAULT_PORT)
        self.assertEqual(ws.DEFAULT_PORT, 9336)
        self.assertIs(srv.applications.browser, event_browser)


if __name__ == '__main__':
    unittest.main()
