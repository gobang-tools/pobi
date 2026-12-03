"""RED->GREEN tests for declarative Zero-Network Mini-Apps, 0600 Vault (max 32), live data binding,
and sanitized .pobiapp/.pobiapp template sharing."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from agent_chat import ALLOWED_TOOLS, validate_agent_action  # noqa: E402
from agent_memory import AgentMemory  # noqa: E402
from free_chat import contains_sensitive_text  # noqa: E402
from ledger import Ledger, LedgerError  # noqa: E402
from mini_apps import (  # noqa: E402
    MAX_MINI_APPS,
    MAX_PINNED,
    MINIAPP_FORMAT,
    MiniAppManager,
    starter_templates,
    validate_mini_app_spec,
)
from reservation_ledger import ReservationLedger  # noqa: E402
from service import listener  # noqa: E402
from watch_jobs import WatchManager  # noqa: E402


class MiniAppsTests(unittest.TestCase):
    def test_schema_validation_rejects_scripts_urls_pii_and_unknown_blocks(self):
        # Reject unknown block type
        with self.assertRaises(LedgerError) as e_blk:
            validate_mini_app_spec({
                'title': '수상한 앱',
                'blocks': [{'id': 'b1', 'type': 'webview', 'title': '웹'}],
            })
        self.assertEqual(e_blk.exception.status, 400)

        # Reject HTML/inline handlers/bare domains/20+ digit IDs/block ID PII (C1/C2/M1)
        for bad_text in (
            '<script>alert(1)</script>',
            '<img src=x onerror=alert(1)>',
            '<svg onload=alert(1)>',
            'vbscript:msgbox(1)',
            'steal.com',
            'https://evil.example/steal',
            'javascript:void(0)',
            '12345678901234567890',
        ):
            with self.assertRaises(LedgerError):
                validate_mini_app_spec({
                    'title': '공유 앱',
                    'blocks': [{'id': 'c1', 'type': 'checklist', 'title': bad_text, 'items': ['준비']}],
                })

        with self.assertRaises(LedgerError):
            validate_mini_app_spec({
                'title': '공유 앱',
                'blocks': [{'id': '12345678901234', 'type': 'checklist', 'title': '정상', 'items': ['준비']}],
            })
        with self.assertRaises(LedgerError):
            validate_mini_app_spec({
                'title': '정상',
                'blocks': [{'id': 'c1', 'type': 'checklist', 'title': '정상', 'items': [None]}],
            })

        # Reject PII inside schema fields
        with self.assertRaises(LedgerError):
            validate_mini_app_spec({
                'title': '연락처 010-1234-5678 메모',
                'blocks': [{'id': 'c1', 'type': 'checklist', 'title': '메모', 'items': ['전화']}],
            })

        # Reject unauthorized live_source_bind source
        with self.assertRaises(LedgerError):
            validate_mini_app_spec({
                'title': '내부 데이터',
                'blocks': [{'id': 'l1', 'type': 'live_source_bind', 'title': '비밀', 'source': 'chrome_cookies'}],
            })

        # Reject > 12 blocks
        with self.assertRaises(LedgerError):
            validate_mini_app_spec({
                'title': '과다 블록',
                'blocks': [{'id': f'b{i}', 'type': 'checklist', 'title': f'항목 {i}', 'items': ['하나']} for i in range(13)],
            })

    def test_starter_templates_llm_generate_fallback_zero_13digit_and_0600_vault(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem = AgentMemory(root)
            watches = WatchManager(root, memory=mem)
            rledger = ReservationLedger(root)
            rledger.upsert_slot(
                slot_id='naver:1',
                kind='naver_booking',
                title='준오헤어 강남점',
                start_at='2026-12-06T14:00:00+09:00',
                location_query='준오헤어 강남점',
            )
            gemini = Mock()
            client = Mock()
            client.status.return_value = {'connected': True}
            client.answer_with_instructions.return_value = json.dumps({
                'title': '제주도 2박3일 준비 보드',
                'description': '준비물 체크와 N빵 정산을 한 화면에서 처리해요.',
                'category': 'travel',
                'blocks': [
                    {'id': 'b1', 'type': 'checklist', 'title': '가방 챙기기', 'items': ['여권/신분증', '충전기']},
                    {'id': 'b2', 'type': 'split_calc', 'title': '숙소 N빵', 'total_krw': 320000, 'people': 4},
                ],
            }, ensure_ascii=False)
            gemini._client.return_value = client

            mgr = MiniAppManager(root, gemini=gemini, memory=mem, watches=watches, ledger=rledger)
            self.assertEqual(len(starter_templates()), 3)

            # 1) Create offline from starter template (0 LLM calls)
            client.answer_with_instructions.reset_mock()
            t_app = mgr.generate({'template_id': 'naver_outing_pack'})
            client.answer_with_instructions.assert_not_called()
            self.assertTrue(t_app['id'].startswith('app_'))
            self.assertEqual(len(t_app['id']), 16)
            self.assertIsNone(contains_sensitive_text(json.dumps(t_app, ensure_ascii=False)))

            # Live source hydration checks reservation_ledger & favorite_bus
            live_blocks = [b for b in t_app['blocks'] if b['type'] == 'live_source_bind']
            self.assertTrue(live_blocks)
            self.assertTrue(any('준오헤어 강남점' in json.dumps(b.get('live_data'), ensure_ascii=False) for b in live_blocks))

            # 2) Generate via LLM prompt
            llm_app = mgr.generate({'prompt': '제주도 2박3일 준비물 체크리스트랑 더치페이 계산기 만들어줘', 'pinned': True})
            self.assertEqual(llm_app['title'], '제주도 2박3일 준비 보드')
            self.assertTrue(llm_app['pinned'])
            self.assertIsNone(contains_sensitive_text(json.dumps(llm_app, ensure_ascii=False)))

            # 3) Fallback safely when LLM disconnects or returns invalid JSON
            client.status.return_value = {'connected': False}
            fb_app = mgr.generate({'prompt': '회식 더치페이 계산기 만들어줘'})
            self.assertTrue(any(b['type'] == 'split_calc' for b in fb_app['blocks']))

            # 4) Verify 0600 file permission on mini_apps.json
            mode = os.stat(root / 'mini_apps.json').st_mode & 0o777
            self.assertEqual(mode, 0o600)

    def test_state_pin_limit_max_32_and_export_strips_personal_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mgr = MiniAppManager(root)
            app = mgr.generate({'template_id': 'dutch_pay_calc'})
            updated = mgr.update_state({
                'id': app['id'],
                'pinned': True,
                'state': {
                    'checked': {'b1:0': True},
                    'split': {'total_krw': 87000, 'people': 3},
                    'logs': [{'note': '김치찌개 점심', 'value': '29000'}],
                },
            })
            self.assertTrue(updated['pinned'])
            self.assertEqual(updated['state']['split']['total_krw'], 87000)

            # Export .pobiapp JSON MUST strip personal state, logs, id, and live_data!
            exported = mgr.export_template({'id': app['id']})
            self.assertEqual(exported['format'], MINIAPP_FORMAT)
            tpl = exported['template']
            self.assertNotIn('id', tpl)
            self.assertNotIn('state', tpl)
            self.assertNotIn('live_data', json.dumps(tpl, ensure_ascii=False))
            self.assertNotIn('김치찌개', json.dumps(tpl, ensure_ascii=False))
            self.assertNotIn('87000', json.dumps(tpl, ensure_ascii=False))

            # Import back cleanly (also accepts pobi-miniapp-v1)
            tpl_pobi = dict(tpl, format='pobi-miniapp-v1')
            imported = mgr.import_template({'template': tpl_pobi})
            self.assertNotEqual(imported['id'], app['id'])
            self.assertEqual(imported['state'], {})

            # Pin limit capped at MAX_PINNED (2)
            a2 = mgr.generate({'template_id': 'naver_outing_pack', 'pinned': True})
            a3 = mgr.generate({'template_id': 'trip_seat_checklist'})
            with self.assertRaises(LedgerError) as e_pin:
                mgr.update_state({'id': a3['id'], 'pinned': True})
            self.assertEqual(e_pin.exception.status, 409)
            self.assertTrue(a2['pinned'])

            # Cap at MAX_MINI_APPS (32)
            while len(mgr.list_apps()['apps']) < MAX_MINI_APPS:
                mgr.generate({'template_id': 'trip_seat_checklist'})
            with self.assertRaises(LedgerError) as e_cap:
                mgr.generate({'template_id': 'trip_seat_checklist'})
            self.assertEqual(e_cap.exception.status, 409)

    def test_http_routes_agent_tool_and_32kb_body_limit(self):
        self.assertIn('mini_app', ALLOWED_TOOLS)
        act = validate_agent_action({'tool': 'mini_app', 'prompt': '더치페이 계산기'})
        self.assertIsNotNone(act)
        self.assertEqual(act['tool'], 'mini_app')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Ledger(str(root / 'tasks.sqlite'))
            code = db.issue_pair_code()
            token = db.pair(code, 'iPhone 15')['token']

            srv = listener('127.0.0.1', 0, db, threading.Event())
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                conn = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=5)
                headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}

                conn.request('GET', '/v1/mini-apps', headers={'Authorization': f'Bearer {token}'})
                r_list = conn.getresponse()
                self.assertEqual(r_list.status, 200)
                list_data = json.loads(r_list.read().decode())
                self.assertEqual(len(list_data['templates']), 3)

                payload = json.dumps({'template_id': 'dutch_pay_calc'}).encode()
                conn.request('POST', '/v1/mini-apps/generate', body=payload, headers={**headers, 'Content-Length': str(len(payload))})
                r_gen = conn.getresponse()
                self.assertEqual(r_gen.status, 200)
                created = json.loads(r_gen.read().decode())
                self.assertEqual(created['category'], 'money')

                # Reject oversized >32KB payload cleanly (413)
                huge = json.dumps({'template': {'title': 'x', 'blocks': [{'id': 'b', 'type': 'checklist', 'title': 'y', 'items': ['z' * 40000]}]}}).encode()
                conn.request('POST', '/v1/mini-apps/import-template', body=huge, headers={**headers, 'Content-Length': str(len(huge))})
                r_big = conn.getresponse()
                self.assertEqual(r_big.status, 413)
                r_big.read()

                # Delete cleanly
                d_body = json.dumps({'id': created['id']}).encode()
                conn.request('POST', '/v1/mini-apps/delete', body=d_body, headers={**headers, 'Content-Length': str(len(d_body))})
                r_del = conn.getresponse()
                self.assertEqual(r_del.status, 200)
                self.assertTrue(json.loads(r_del.read().decode())['deleted'])
                conn.close()
            finally:
                srv.shutdown()
                srv.server_close()
