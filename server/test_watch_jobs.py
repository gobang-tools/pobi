from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from agent_memory import AgentMemory  # noqa: E402
from ledger import LedgerError  # noqa: E402
from watch_jobs import WatchManager  # noqa: E402

KST = timezone(timedelta(hours=9))


class WatchJobsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.memory = AgentMemory(self.root)
        self.web_session = Mock()
        self.mgr = WatchManager(self.root, memory=self.memory, web_session=self.web_session)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_favorite_bus_watch_persists_0600_and_rejects_pii(self):
        watch = self.mgr.create({'preset': 'favorite_bus', 'interval_min': 15}, 'dev-1')
        self.assertEqual(watch['site'], 'kobus')
        self.assertEqual(watch['origin'], '강릉')
        self.assertEqual(watch['destination'], '서울')
        self.assertEqual(watch['weekday'], '금요일')
        self.assertEqual(watch['time'], '18:00')
        self.assertEqual(watch['state'], 'watching')
        self.assertEqual((self.root / 'watches.json').stat().st_mode & 0o777, 0o600)

        with self.assertRaises(LedgerError) as err:
            self.mgr.create({'site': 'kobus', 'goal': '비밀번호 1234로 예매'})
        self.assertEqual(err.exception.status, 400)

    def test_check_now_and_dispatch_due_never_auto_clicks_commit_and_detects_gates(self):
        watch = self.mgr.create({'preset': 'favorite_bus', 'interval_min': 5}, 'dev-1')
        # Simulate target page with commit button -> stages ready_for_approval, NEVER calls click/act.
        self.web_session.run.return_value = {
            'host': 'www.kobus.co.kr',
            'title': '고속버스 배차조회',
            'excerpt': '강릉 -> 서울경부 18:00 우등 잔여 4석',
            'gate': None,
            'buttons': [{'id': 0, 'label': '예매 확정', 'commit': True, 'payment': False}],
            'inputs': [],
            'snapshot_id': 'snap-1',
        }
        checked = self.mgr.check_now(watch['id'])
        self.assertEqual(checked['state'], 'ready_for_approval')
        self.assertIn('고속버스 배차조회', checked['last_summary'])
        self.web_session.run.assert_called_once()

        # Simulate login/captcha gate -> transitions to attention_needed.
        self.web_session.run.return_value = {
            'host': 'www.kobus.co.kr',
            'title': '보안 확인',
            'excerpt': '',
            'gate': 'captcha',
            'buttons': [],
            'inputs': [],
            'snapshot_id': 'snap-2',
        }
        toggled = self.mgr.toggle(watch['id'], paused=False)
        self.assertEqual(toggled['state'], 'watching')
        # Make it due in the past and dispatch_due
        now = datetime.now(KST) + timedelta(minutes=10)
        count = self.mgr.dispatch_due(now=now)
        self.assertEqual(count, 1)
        listed = self.mgr.list_watches()
        self.assertEqual(listed[0]['state'], 'attention_needed')

    def test_toggle_delete_and_optional_openclaw_cron_sync(self):
        watch = self.mgr.create({'preset': 'favorite_bus'}, 'dev-1')
        paused = self.mgr.toggle(watch['id'], paused=True)
        self.assertEqual(paused['state'], 'paused')
        self.assertEqual(self.mgr.dispatch_due(now=datetime.now(KST) + timedelta(hours=2)), 0)

        fake_bin = self.root / 'openclaw'
        fake_bin.write_text('#!/bin/sh\n')
        with patch('watch_jobs.resolve_openclaw_binary', return_value=fake_bin), \
             patch('watch_jobs.subprocess.run', return_value=subprocess.CompletedProcess([], 0, stdout='{"ok":true}', stderr='')) as mock_run:
            synced = self.mgr.sync_openclaw_cron(watch['id'])
            self.assertTrue(synced['synced'])
            self.assertEqual(mock_run.call_args.args[0][1:3], ['cron', 'add'])

        deleted = self.mgr.delete(watch['id'])
        self.assertEqual(deleted, {'deleted': True, 'id': watch['id']})
        self.assertEqual(self.mgr.list_watches(), [])


if __name__ == '__main__':
    unittest.main()
