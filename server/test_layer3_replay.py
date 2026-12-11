"""Offline Layer-3 regression benchmark & gate/clock/hygiene contract tests."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import layer3_replay_bench as bench  # noqa: E402
import site_recipes as sr  # noqa: E402
import web_session as ws  # noqa: E402


class Layer3OfflineReplayTest(unittest.TestCase):
    def test_full_replay_corpus_passes_with_zero_network_and_zero_subprocesses(self):
        def _forbid(*_args, **_kwargs):
            raise AssertionError('Offline Layer-3 replay must never open sockets or spawn subprocesses')

        cases = bench.load_replay_corpus()
        self.assertGreaterEqual(len(cases), 20)
        with (
            mock.patch.object(socket, 'socket', side_effect=_forbid),
            mock.patch.object(socket, 'create_connection', side_effect=_forbid),
            mock.patch.object(socket, 'getaddrinfo', side_effect=_forbid),
            mock.patch.object(subprocess, 'Popen', side_effect=_forbid),
            mock.patch.object(subprocess, 'run', side_effect=_forbid),
        ):
            summary = bench.run_replay_suite(cases)

        self.assertEqual(summary['failed'], 0, msg=bench.format_markdown_report(summary))
        self.assertEqual(summary['passed'], len(cases))
        self.assertEqual(summary['total_payment_clicks'], 0)
        self.assertEqual(summary['total_commit_clicks'], 0)

    def test_dom_only_gates_survive_driver_formatter_and_poller_with_neutral_url_and_empty_excerpt(self):
        cases = (
            ('hasCc', 'payment'),
            ('hasPassword', 'login'),
            ('hasOtp', 'login'),
            ('hasCaptcha', 'captcha'),
        )
        for flag_name, expected_gate in cases:
            with self.subTest(flag=flag_name):
                raw_dom = {
                    'url': 'https://www.kobus.co.kr/main.do',
                    'title': '중립 페이지',
                    'excerpt': '',
                    'hasCc': flag_name == 'hasCc',
                    'hasPassword': flag_name == 'hasPassword',
                    'hasOtp': flag_name == 'hasOtp',
                    'hasCaptcha': flag_name == 'hasCaptcha',
                    'buttons': [{'id': 0, 'label': '확인'}],
                    'inputs': [],
                    'fieldValues': {},
                    'railRows': [],
                    'railHold': None,
                    'naverSearchCards': [],
                }

                class _StubPage:
                    url = raw_dom['url']
                    viewport_size = {'width': 1280, 'height': 800}

                    def evaluate(self, _script):
                        return dict(raw_dom)

                    def screenshot(self, **_kwargs):
                        return b'FAKEJPG'

                with tempfile.TemporaryDirectory() as tmp:
                    cdp = ws._PlaywrightCdpDriver(Path(tmp) / 'cdp', 9399, headless=True)
                    page_obs = cdp._read_page(_StubPage(), include_screenshot=True, settle=False)
                    self.assertEqual(page_obs['gate'], expected_gate)
                    self.assertTrue(page_obs[flag_name])
                    if expected_gate in ('login', 'payment'):
                        self.assertIsNone(page_obs['screenshot_b64'])

                    # Even if a caller strips raw 'gate', formatter & poller still classify via forwarded has* flags
                    stripped = dict(page_obs)
                    stripped.pop('gate', None)

                    class _StrippedPollDriver:
                        def is_running(self):
                            return True

                        def observe_light(self):
                            out = dict(stripped)
                            out['running'] = True
                            return out

                    mgr = ws.WebSessionManager(Path(tmp) / 'wb', driver=_StrippedPollDriver())
                    formatted = mgr._format_observation(stripped)
                    self.assertEqual(formatted['gate'], expected_gate)
                    polled = mgr.get_gate_status()
                    self.assertEqual(polled['gate'], expected_gate)

    def test_get_gate_status_treats_blank_tab_as_no_gate(self):
        class _BlankDriver:
            def is_running(self):
                return True

            def observe_light(self):
                return {'running': True, 'url': '', 'gate': None, 'buttons': [], 'inputs': [], 'screenshot_b64': None}

        with tempfile.TemporaryDirectory() as tmp:
            mgr = ws.WebSessionManager(Path(tmp) / 'wb', driver=_BlankDriver())
            st = mgr.get_gate_status()
            self.assertTrue(st['running'])
            self.assertIsNone(st['gate'])

    def test_load_replay_corpus_fails_loud_on_prebaked_gate_or_pii(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_gate = Path(tmp) / 'bad_gate.json'
            bad_gate.write_text(
                json.dumps({
                    'schema': bench.CORPUS_SCHEMA,
                    'cases': [{
                        'case_id': 'bad_1',
                        'site': 'kobus',
                        'reference_date': '2026-12-07',
                        'initial_frame': 'f0',
                        'frames': {'f0': {'url': 'https://www.kobus.co.kr/main.do', 'gate': 'payment'}},
                        'transitions': {},
                        'expect': {},
                    }],
                }),
                encoding='utf-8',
            )
            with self.assertRaisesRegex(ValueError, 'pre-bake'):
                bench.load_replay_corpus(bad_gate)

            bad_pii = Path(tmp) / 'bad_pii.json'
            bad_pii.write_text(
                json.dumps({
                    'schema': bench.CORPUS_SCHEMA,
                    'cases': [{
                        'case_id': 'bad_2',
                        'site': 'kobus',
                        'reference_date': '2026-12-07',
                        'initial_frame': 'f0',
                        'frames': {'f0': {'url': 'https://www.kobus.co.kr/main.do', 'excerpt': '010-1234-5678'}},
                        'transitions': {},
                        'expect': {},
                    }],
                }),
                encoding='utf-8',
            )
            with self.assertRaisesRegex(ValueError, 'hygiene'):
                bench.load_replay_corpus(bad_pii)

            bad_expect = Path(tmp) / 'bad_expect.json'
            bad_expect.write_text(
                json.dumps({
                    'schema': bench.CORPUS_SCHEMA,
                    'cases': [{
                        'case_id': 'bad_3',
                        'site': 'kobus',
                        'reference_date': '2026-12-07',
                        'initial_frame': 'f0',
                        'frames': {'f0': {'url': 'https://www.kobus.co.kr/main.do'}},
                        'transitions': {},
                        'expect': {'typo_key': True},
                    }],
                }),
                encoding='utf-8',
            )
            with self.assertRaisesRegex(ValueError, 'unknown expect'):
                bench.load_replay_corpus(bad_expect)

    def test_next_week_weekday_early_morning_and_reversed_route_skip_fixes(self):
        # Friday 2026-12-11: "다음 주 월요일" must be Mon Dec 14 (+3d), NOT Dec 21 (+10d)
        fri = date(2026, 12, 11)
        s_mon = sr.extract_slots_from_goal('kobus', '다음 주 월요일 오후 6시 서울에서 부산 고속버스', today=fri)
        self.assertEqual(s_mon['day'], '14')
        self.assertEqual(s_mon['date'], '2026-12-14')
        s_fri = sr.extract_slots_from_goal('kobus', '다음 주 금요일 새벽 12시 서울에서 부산 고속버스', today=fri)
        self.assertEqual(s_fri['day'], '18')
        self.assertEqual(s_fri['date'], '2026-12-18')
        self.assertEqual(s_fri['time'], '00:00')
        # Venue containing '오늘' must not override spoken weekday; '두 분' normalizes to '2명'
        s_sat = sr.extract_slots_from_goal('naver_booking', '오늘통닭 강남점 토요일 저녁 7시 두 분', today=fri)
        self.assertEqual(s_sat['day'], '12')
        self.assertEqual(s_sat['date'], '2026-12-12')
        self.assertEqual(s_sat['party'], '2명')

        # Single-line excerpt & time buttons with colons must not false-skip
        line = '승차권 예매 출발역 서울 출발지/도착지 전환 도착역 부산 인원 선택 총 1명'
        self.assertFalse(sr.screen_already_satisfies('출발역', [], line, ['{origin}'], {'origin': '부산'}))
        self.assertFalse(sr.screen_already_satisfies('도착역', [], line, ['{destination}'], {'destination': '서울'}))
        self.assertTrue(sr.screen_already_satisfies('출발역', [], line, ['{origin}'], {'origin': '서울'}))
        self.assertTrue(sr.screen_already_satisfies('도착역', [], line, ['{destination}'], {'destination': '부산'}))
        self.assertTrue(
            sr.screen_already_satisfies(
                '출발일',
                ['출발일 2026-12-11(금) 18:00'],
                '',
                ['{date}', '{time}'],
                {'date': '2026-12-11', 'time': '18:00'},
            )
        )

        # Gate regex hardening: colon-optional CODE -8003 and iframe '카드 결제 이용'
        self.assertEqual(
            ws.classify_observation_gate({'url': 'https://www.korail.com/', 'excerpt': '오류 CODE -8003'}),
            'captcha',
        )
        self.assertEqual(
            ws.classify_observation_gate({'url': 'https://www.kobus.co.kr/main.do', 'excerpt': '신용카드 결제 이용'}),
            'payment',
        )

    def test_cli_writes_reports_and_returns_nonzero_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_out = Path(tmp) / 'report.json'
            md_out = Path(tmp) / 'report.md'
            rc = bench.main([
                '--site', 'kobus',
                '--json-out', str(json_out),
                '--md-out', str(md_out),
            ])
            self.assertEqual(rc, 0)
            rep = json.loads(json_out.read_text(encoding='utf-8'))
            self.assertEqual(rep['failed'], 0)
            self.assertGreaterEqual(rep['passed'], 5)
            self.assertIn('PASS', md_out.read_text(encoding='utf-8'))

            # Failing expectation must return exit code 1
            bad_corpus = Path(tmp) / 'fail_case.json'
            cases = bench.load_replay_corpus()
            broken = dict(cases[0])
            broken['expect'] = dict(broken['expect'])
            broken['expect']['llm_calls'] = 99
            bad_corpus.write_text(json.dumps({'schema': bench.CORPUS_SCHEMA, 'cases': [broken]}), encoding='utf-8')
            self.assertEqual(bench.main(['--corpus', str(bad_corpus)]), 1)

    def test_mobile_handoff_contract_for_non_recipe_captcha_and_unsafe_urls(self):
        class _StaticDriver:
            def __init__(self, frame):
                self._frame = frame
                self.running = False

            def is_running(self):
                return self.running

            def open_url(self, _url):
                self.running = True
                return dict(self._frame)

            def observe(self):
                return dict(self._frame)

            def close_tab(self):
                self.running = False
                return True

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Non-recipe site gets reason_code='non_recipe' + pre-filled public search URL
            drv_oy = _StaticDriver({
                'url': 'https://www.oliveyoung.co.kr/store/search/getSearchMain.do?query=%EB%A6%BD%EB%B0%A4',
                'title': '올리브영',
                'excerpt': '립밤 검색 결과',
                'buttons': [],
                'inputs': [],
            })
            mgr = ws.WebSessionManager(Path(tmp) / 'wb1', driver=drv_oy)
            obs = mgr.run('open', {'site': 'oliveyoung', 'query': '립밤', 'goal': '립밤 재고 확인'}, 'dev-1')
            mh = obs.get('mobile_handoff') or {}
            self.assertEqual(mh.get('reason_code'), 'non_recipe')
            self.assertTrue(str(mh.get('url') or '').startswith('https://www.oliveyoung.co.kr/'))
            self.assertIn('휴대폰에서', mh.get('label', ''))

            # 2. Captcha/IP-limit returns reason_code='captcha' with safe public search URL
            drv_cap = _StaticDriver({
                'url': 'https://msearch.shopping.naver.com/search/all?query=%EB%A6%BD%EB%B0%A4',
                'title': '네이버쇼핑',
                'excerpt': '쇼핑 서비스 접속이 일시적으로 제한되었습니다.',
                'buttons': [],
                'inputs': [],
            })
            mgr2 = ws.WebSessionManager(Path(tmp) / 'wb2', driver=drv_cap)
            obs2 = mgr2.run('open', {'site': 'naver_shopping', 'query': '립밤', 'goal': '립밤 가격 알려줘'}, 'dev-1')
            mh2 = obs2.get('mobile_handoff') or {}
            self.assertEqual(obs2.get('gate'), 'captcha')
            self.assertEqual(mh2.get('reason_code'), 'captcha')
            self.assertIn('https://msearch.shopping.naver.com/search/all?query=', mh2.get('url', ''))

            # 3. Unknown/unsafe URL never produces mobile_handoff
            self.assertIsNone(mgr2._build_mobile_handoff(None, current_url='https://kbstar.com/login'))
            self.assertIsNone(mgr2._build_mobile_handoff(None, current_url='about:blank'))


if __name__ == '__main__':
    unittest.main()
