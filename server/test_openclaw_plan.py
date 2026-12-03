import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from ledger import LedgerError  # noqa: E402
from openclaw_plan import OpenClawPlan, resolve_openclaw_binary  # noqa: E402


class OpenClawPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolve_openclaw_binary_prefers_env_then_which_then_known_paths(self):
        fake_bin = self.root / 'openclaw'
        fake_bin.write_text('#!/bin/sh\n')
        fake_bin.chmod(0o755)
        with patch.dict(os.environ, {'POBI_OPENCLAW_BIN': str(fake_bin)}, clear=False):
            self.assertEqual(resolve_openclaw_binary(), fake_bin)

        with patch.dict(os.environ, {'POBI_OPENCLAW_BIN': ''}, clear=False), \
             patch('openclaw_plan.shutil.which', return_value=str(fake_bin)):
            self.assertEqual(resolve_openclaw_binary(), fake_bin)

    def test_status_when_missing_or_disconnected_or_ready(self):
        plan = OpenClawPlan(self.root, gateway_probe=lambda _p: True)
        with patch('openclaw_plan.resolve_openclaw_binary', return_value=None):
            st = plan.status()
            self.assertEqual(st['connected'], False)
            self.assertEqual(st['installed'], False)

        fake_bin = self.root / 'openclaw'
        fake_bin.write_text('#!/bin/sh\n')
        with patch('openclaw_plan.resolve_openclaw_binary', return_value=fake_bin):
            st = plan.status()
            self.assertEqual(st['connected'], True)
            self.assertEqual(st['installed'], True)
            self.assertEqual(st['agent'], 'main')

            dis = plan.disconnect()
            self.assertEqual(dis, {'connected': False})
            self.assertTrue((self.root / 'openclaw-disconnected').is_file())
            self.assertEqual((self.root / 'openclaw-disconnected').stat().st_mode & 0o777, 0o600)
            self.assertFalse(plan.status()['connected'])

            con = plan.connect()
            self.assertEqual(con['connected'], True)
            self.assertFalse((self.root / 'openclaw-disconnected').exists())

        down_plan = OpenClawPlan(self.root, gateway_probe=lambda _p: False)
        with patch('openclaw_plan.resolve_openclaw_binary', return_value=fake_bin):
            with self.assertRaises(LedgerError) as err:
                down_plan.connect()
            self.assertEqual(err.exception.status, 409)

    def test_answer_with_instructions_parses_payload_envelopes_and_strips_proxies(self):
        fake_bin = self.root / 'openclaw'
        fake_bin.write_text('#!/bin/sh\n')
        plan = OpenClawPlan(self.root, gateway_probe=lambda _p: True)

        observed_env = {}

        def fake_run(argv, **kwargs):
            observed_env.update(kwargs.get('env') or {})
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout=json.dumps({
                    'result': {
                        'payloads': [{'text': '{"answer": "단골 금요일 버스 준비됐어요.", "action": {"tool": "bus_booking"}}'}],
                    },
                }),
                stderr='',
            )

        with patch('openclaw_plan.resolve_openclaw_binary', return_value=fake_bin), \
             patch.dict(os.environ, {'http_proxy': 'http://127.0.0.1:9999', 'HTTPS_PROXY': 'http://127.0.0.1:9999'}, clear=False), \
             patch('openclaw_plan.subprocess.run', side_effect=fake_run) as run_mock:
            out = plan.answer_with_instructions('지침', '단골 버스 예약해줘', [{'role': 'user', 'text': '안녕'}])
            self.assertIn('단골 금요일 버스', out)
            argv = run_mock.call_args.args[0]
            self.assertEqual(argv[:4], [str(fake_bin), 'agent', '--session-key', 'agent:main:pobi-mobile'])
            self.assertIn('--json', argv)
            self.assertNotIn('http_proxy', observed_env)
            self.assertNotIn('HTTPS_PROXY', observed_env)
            self.assertIn('.npm-global/bin', observed_env.get('PATH', ''))

        # Fallback top-level payloads and text envelopes
        with patch('openclaw_plan.resolve_openclaw_binary', return_value=fake_bin), \
             patch('openclaw_plan.subprocess.run', return_value=subprocess.CompletedProcess([], 0, stdout='{"payloads":[{"text":"직접 응답"}]}', stderr='')):
            self.assertEqual(plan.answer_free('질문', []), '직접 응답')

        with patch('openclaw_plan.resolve_openclaw_binary', return_value=fake_bin), \
             patch('openclaw_plan.subprocess.run', return_value=subprocess.CompletedProcess([], 0, stdout='{"text":"단일 텍스트"}', stderr='')):
            self.assertEqual(plan.answer('질문', '사실'), '단일 텍스트')


if __name__ == '__main__':
    unittest.main()
