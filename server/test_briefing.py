"""Tests for read-only BriefingManager and daily/weekly/monthly recurring WatchManager schedules."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from agent_memory import AgentMemory  # noqa: E402
from briefing import BriefingManager  # noqa: E402
from watch_jobs import WatchManager, compute_next_check_at  # noqa: E402

KST = timezone(timedelta(hours=9))


class BriefingAndRoutinesTests(unittest.TestCase):
    def test_daily_weekly_monthly_schedule_calculation(self):
        ref = datetime(2026, 12, 3, 9, 30, tzinfo=KST)  # Thursday
        daily_later = compute_next_check_at({'schedule_kind': 'daily', 'run_hour_kst': 8, 'run_minute_kst': 0}, now=ref)
        self.assertEqual(daily_later.date().isoformat(), '2026-12-04')
        self.assertEqual((daily_later.hour, daily_later.minute), (8, 0))

        weekly_fri = compute_next_check_at({'schedule_kind': 'weekly', 'weekday': '금요일', 'run_hour_kst': 18, 'run_minute_kst': 0}, now=ref)
        self.assertEqual(weekly_fri.date().isoformat(), '2026-12-04')

        monthly_dom = compute_next_check_at({'schedule_kind': 'monthly', 'day_of_month': 1, 'run_hour_kst': 9, 'run_minute_kst': 15}, now=ref)
        self.assertEqual(monthly_dom.date().isoformat(), '2027-01-01')

    def test_briefing_aggregates_locally_tolerates_failing_sources_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            memory = AgentMemory(root)
            watches = WatchManager(root, memory=memory)
            watches.create({'preset': 'favorite_bus', 'schedule_kind': 'weekly', 'weekday': '금요일', 'run_hour_kst': 8}, 'dev-1')

            broken_dining = Mock()
            broken_dining.active_summary.side_effect = RuntimeError('db locked')
            apps = Mock()
            apps.list.return_value = {'events': [{'id': 'ev-1', 'application': {'state': 'scheduled'}}]}
            catalog = {
                'ev-1': {
                    'title': 'AI 해커톤 마감',
                    'closes_at': '2026-12-04T18:00:00+09:00',
                },
            }

            briefings = BriefingManager(
                root,
                memory=memory,
                watches=watches,
                dining=broken_dining,
                applications=apps,
                events_catalog=catalog,
            )
            now = datetime(2026, 12, 3, 8, 5, tzinfo=KST)
            first = briefings.maybe_generate_daily(now=now)
            self.assertIsNotNone(first)
            self.assertEqual(first['watches']['watching'], 1)
            self.assertEqual(first['events']['active'], 1)
            self.assertEqual(len(first['events']['closing_soon']), 1)
            self.assertTrue(first['finance_check_available'])
            self.assertFalse(first['dismissed'])
            self.assertEqual((root / 'briefing_state.json').stat().st_mode & 0o777, 0o600)

            # Second call same day does not duplicate generation.
            self.assertIsNone(briefings.maybe_generate_daily(now=now + timedelta(minutes=10)))

            # Dismiss persists in build_today.
            dismissed = briefings.dismiss(now=now)
            self.assertTrue(dismissed['dismissed'])
            today = briefings.build_today(now=now)
            self.assertTrue(today['dismissed'])

            cfg = briefings.configure({'enabled': False, 'hour_kst': 9})
            self.assertEqual(cfg, {'enabled': False, 'hour_kst': 9})
            self.assertIsNone(briefings.maybe_generate_daily(now=now + timedelta(days=1)))


if __name__ == '__main__':
    unittest.main()
