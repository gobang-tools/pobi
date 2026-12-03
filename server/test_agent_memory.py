from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest

from agent_memory import (
    DEFAULT_FAVORITE_BUS,
    AgentMemory,
    compute_next_weekday_date,
    get_site_playbook,
)
from ledger import LedgerError

KST = timezone(timedelta(hours=9))


class AgentMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.memory = AgentMemory(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_favorite_bus_is_seeded_on_first_read(self):
        prefs = self.memory.get_prefs()
        bus = prefs['favorite_bus']
        self.assertEqual(bus['origin'], '강릉')
        self.assertEqual(bus['destination'], '서울')
        self.assertEqual(bus['weekday'], '금요일')
        self.assertEqual(bus['time'], '18:00')
        self.assertEqual(bus['party'], 1)
        self.assertEqual(bus['site'], 'kobus')
        self.assertEqual(bus, DEFAULT_FAVORITE_BUS)
        mode = (self.root / 'user_prefs.json').stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_next_favorite_bus_date_calculation(self):
        # Thursday 2026-12-03 07:30 KST -> Friday 2026-12-04
        thu = datetime(2026, 12, 3, 7, 30, tzinfo=KST)
        self.assertEqual(compute_next_weekday_date('금요일', '18:00', now=thu), '2026-12-04')
        # Friday 2026-12-04 17:00 KST (before 18:00) -> same Friday 2026-12-04
        fri_before = datetime(2026, 12, 4, 17, 0, tzinfo=KST)
        self.assertEqual(compute_next_weekday_date('금요일', '18:00', now=fri_before), '2026-12-04')
        # Friday 2026-12-04 19:00 KST (after 18:00) -> next Friday 2026-12-11
        fri_after = datetime(2026, 12, 4, 19, 0, tzinfo=KST)
        self.assertEqual(compute_next_weekday_date('금요일', '18:00', now=fri_after), '2026-12-11')

        summary = self.memory.next_favorite_bus(now=thu)
        self.assertEqual(summary['date'], '2026-12-04')
        self.assertEqual(summary['origin'], '강릉')
        self.assertEqual(summary['destination'], '서울')
        self.assertEqual(summary['time'], '18:00')

    def test_update_prefs_persists_allowed_fields_and_rejects_sensitive_input(self):
        updated = self.memory.update_prefs({
            'favorite_bus': {
                'origin': '서울',
                'destination': '강릉',
                'weekday': '일요일',
                'time': '19:30',
                'party': 2,
                'site': 'tmoney_bus',
            },
            'dining_party': 3,
            'preferred_areas': ['합정', '서촌'],
            'ignored_unknown_field': 'drop-me',
        })
        self.assertEqual(updated['favorite_bus']['origin'], '서울')
        self.assertEqual(updated['favorite_bus']['destination'], '강릉')
        self.assertEqual(updated['favorite_bus']['weekday'], '일요일')
        self.assertEqual(updated['favorite_bus']['time'], '19:30')
        self.assertEqual(updated['favorite_bus']['party'], 2)
        self.assertEqual(updated['favorite_bus']['site'], 'tmoney_bus')
        self.assertEqual(updated['dining_party'], 3)
        self.assertEqual(updated['preferred_areas'], ['합정', '서촌'])
        self.assertNotIn('ignored_unknown_field', updated)

        with self.assertRaises(LedgerError) as ctx:
            self.memory.update_prefs({
                'favorite_bus': {'origin': '비밀번호 1234', 'destination': '서울'}
            })
        self.assertEqual(ctx.exception.status, 400)

        with self.assertRaises(LedgerError) as ctx2:
            self.memory.update_prefs({'preferred_areas': ['010-1234-5678']})
        self.assertEqual(ctx2.exception.status, 400)

    def test_selective_site_playbooks(self):
        self.assertIn('고속버스', get_site_playbook('kobus'))
        self.assertIn('시외버스', get_site_playbook('tmoney_bus'))
        self.assertIn('캐치테이블', get_site_playbook('catchtable'))
        self.assertIn('네이버', get_site_playbook('naver_booking'))
        self.assertIn('코레일', get_site_playbook('korail'))
        self.assertIn('서울시', get_site_playbook('yeyak_seoul'))
        self.assertEqual(get_site_playbook('unknown_site'), '')

    def test_flush_turn_deduplicates_skips_pii_decays_old_and_caps_at_24(self):
        now = datetime(2026, 12, 3, 7, 30, tzinfo=KST)
        # Sensitive turn is ignored safely without writing PII
        self.memory.flush_turn('내 카드번호 1234-5678-9012-3456으로 결제', '처리 불가', now=now)
        self.assertEqual(self.memory.recent_facts(now=now), [])

        # Inject >24 facts plus one expired >30d item
        old_ts = (now - timedelta(days=35)).isoformat()
        raw_items = [{'fact': '오래된 기억', 'ts': old_ts, 'tool': 'readiness'}]
        for i in range(26):
            raw_items.append({
                'fact': f'버스 조회 기록 #{i}',
                'ts': (now - timedelta(hours=26 - i)).isoformat(),
                'tool': 'bus_booking',
            })
        (self.root / 'session_memory.json').write_text(json.dumps(raw_items, ensure_ascii=False))
        os.chmod(self.root / 'session_memory.json', 0o600)

        # Flushing duplicate of newest should keep max 24 and exclude >30d item
        self.memory.flush_turn(
            '강릉에서 서울 금요일 18시 단골 버스 찾아줘',
            '고속버스 조건을 준비했어요.',
            action={'tool': 'bus_booking', 'origin': '강릉', 'destination': '서울', 'time': '18:00'},
            now=now,
        )
        all_rows = json.loads((self.root / 'session_memory.json').read_text())
        self.assertLessEqual(len(all_rows), 24)
        facts = self.memory.recent_facts(limit=5, now=now)
        self.assertTrue(any('강릉' in f and '서울' in f for f in facts))
        self.assertFalse(any('오래된 기억' in f for f in facts))


if __name__ == '__main__':
    unittest.main()
