"""RED->GREEN tests for declarative Zero-Network Mini-Apps, 0600 Vault (max 32), live data binding,
and sanitized .pobiapp/.pobiapp template sharing."""
from __future__ import annotations

from datetime import datetime, timedelta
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
from agent_memory import AgentMemory, KST  # noqa: E402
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
                start_at=(datetime.now(KST) + timedelta(hours=3)).isoformat(timespec='seconds'),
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

    def test_pstack_p1_p2_p3_coercion_safe_korean_syntax_and_subscription_lock(self):
        from subscription_chat import SubscriptionChat  # noqa: E402

        # P2: Harmless Korean angle brackets & checklist words MUST pass, while HTML/PII still fail
        ok_spec = validate_mini_app_spec({
            'title': '하루 건강 루틴',
            'theme': 'mint',
            'icon_emoji': '💧',
            'blocks': [
                {
                    'id': 'c1',
                    'type': 'checklist',
                    'title': '물 <2L> 마시기',
                    'items': ['내 카드 챙기기', '비상 연락처 적기', '점심 <한식 vs 일식> 고르기'],
                },
            ],
        })
        self.assertEqual(ok_spec['theme'], 'mint')
        self.assertEqual(ok_spec['icon_emoji'], '💧')

        # P1 + P3: Markdown-fenced Gemini JSON with aliases + 1 broken block + real SubscriptionChat lock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = SubscriptionChat(root, 'gemini')
            client = Mock()
            client.status.return_value = {'connected': True, 'plan': 'Google AI Pro'}
            client.answer_with_instructions.return_value = (
                '```json\n'
                + json.dumps({
                    'title': '제주 감성 2박3일 보드',
                    'description': '아기자기한 여행 체크와 숙소 정산',
                    'category': 'travel',
                    'theme': 'peach',
                    'icon_emoji': '🏝️',
                    'blocks': [
                        {
                            'id': 'pack',
                            'type': 'checklist',
                            'title': '짐 챙기기',
                            'tasks': [{'label': '🪪 신분증 챙기기'}, {'text': '📷 카메라'}],
                        },
                        {
                            'id': 'bad_blk',
                            'type': 'unknown_iframe',
                            'title': '무시될 블록',
                        },
                        {
                            'id': 'split1',
                            'type': 'split_calc',
                            'title': '숙소 N빵',
                            'total': '84,000원',
                            'people': '3',
                        },
                        {
                            'id': 'cafe_log',
                            'type': 'tracker_log',
                            'title': '카페 도장',
                            'unit': '곳',
                            'daily_target': 5,
                        },
                        {
                            'id': 'split2',
                            'type': 'split_calc',
                            'title': '식비 N빵',
                            'total_krw': 120000,
                            'default_people': 4,
                        },
                    ],
                }, ensure_ascii=False)
                + '\n```'
            )
            sub._client = lambda: client  # type: ignore[method-assign]

            mgr = MiniAppManager(root, gemini=sub)
            app = mgr.generate({'prompt': '제주도 2박3일 아기자기한 여행 보드 만들어줘'})
            self.assertEqual(app['generated_by'], 'gemini')
            self.assertEqual(app['theme'], 'peach')
            self.assertEqual(app['icon_emoji'], '🏝️')
            self.assertEqual(len(app['blocks']), 4)
            self.assertEqual(app['blocks'][0]['items'], ['🪪 신분증 챙기기', '📷 카메라'])
            self.assertEqual(app['blocks'][1]['total_krw'], 84000)
            self.assertEqual(app['blocks'][1]['people'], 3)
            self.assertEqual(app['blocks'][2]['target'], 5)
            self.assertEqual(app['blocks'][3]['people'], 4)

            # Verify SubscriptionChat._operation lock serializes and blocks when already held
            self.assertTrue(sub._operation.acquire(blocking=False))
            try:
                with self.assertRaises(LedgerError) as e_lock:
                    sub.generate_structured('inst', 'prompt', lock_timeout=0.05)
                self.assertEqual(e_lock.exception.status, 429)
            finally:
                sub._operation.release()

    def test_coerces_overlong_block_strings_source_aliases_and_strict_ai(self):
        from subscription_chat import SubscriptionChat  # noqa: E402

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = SubscriptionChat(root, 'gemini')
            client = Mock()
            client.status.return_value = {'connected': True, 'plan': 'Google AI Pro'}
            client.answer_with_instructions.return_value = json.dumps({
                'title': '길이가 아주 긴 맞춤 미니앱 제목 테스트 ' * 3,
                'description': '설명도 아주 길게 나올 때 자르기 테스트 ' * 5,
                'category': 'daily',
                'blocks': [
                    {
                        'type': 'checklist',
                        'title': '제목 ' + ('길어짐' * 20),
                        'subtitle': '부제 ' + ('길어짐' * 35),
                        'items': ['체크항목 ' + ('아주긴텍스트' * 15)],
                    },
                    {
                        'type': 'decision_picker',
                        'title': '결정 고르기',
                        'options': ['선택지A ' + ('긴문자' * 12), '선택지B ' + ('긴문자' * 12)],
                    },
                    {
                        'type': 'tracker_log',
                        'title': '물 마시기',
                        'unit': '아주긴단위문자열가나다라마바사아자차카',
                        'target': 8,
                    },
                    {
                        'type': 'comparison_table',
                        'title': '가격 비교',
                        'columns': ['아주긴컬럼명가나다라마바사아자차카타파하가나다', '메모'],
                        'rows': [['긴셀값 ' + ('가' * 60), '짧음']],
                    },
                    {
                        'type': 'live_source_bind',
                        'title': '내 일정',
                        'source': 'calendar',
                    },
                ],
            }, ensure_ascii=False)
            sub._client = lambda: client  # type: ignore[method-assign]
            mgr = MiniAppManager(root, gemini=sub)
            app = mgr.generate({'prompt': '긴 문자열과 캘린더 연동 미니앱 만들어줘', 'strict_ai': True})
            self.assertEqual(app['generated_by'], 'gemini')
            self.assertEqual(len(app['blocks']), 5)
            self.assertEqual(app['blocks'][4]['source'], 'reservation_ledger')

            # strict_ai=True MUST raise LedgerError(502) instead of silent offline fallback when AI fails
            client.answer_with_instructions.return_value = 'JSON 아님'
            with self.assertRaises(LedgerError) as err:
                mgr.generate({'prompt': '엄격 모드 실패 확인', 'strict_ai': True})
            self.assertEqual(err.exception.status, 502)

            # Minor LLM domain/sensitive-word drift in generated items MUST be sanitized cleanly rather than dropping to hub/offline
            client.answer_with_instructions.return_value = json.dumps({
                'title': '해외여행 준비 (skyscanner.com 참고 금지)',
                'description': '안전한 체크리스트 <script>alert(1)</script>',
                'category': 'travel',
                'blocks': [
                    {
                        'type': 'checklist',
                        'title': '출발 전 챙기기',
                        'items': [
                            '🪪 신분증 챙기기',
                            '여권번호 사본 사진 찍기',
                            '예약 확인 (korail.com)',
                            '🔋 보조배터리',
                        ],
                    },
                ],
            }, ensure_ascii=False)
            sanitized_app = mgr.generate({'prompt': '해외여행 체크리스트 만들어줘', 'strict_ai': True})
            self.assertEqual(sanitized_app['generated_by'], 'gemini')
            self.assertGreaterEqual(len(sanitized_app['blocks'][0]['items']), 2)
            self.assertNotIn('skyscanner.com', sanitized_app['title'])
            self.assertNotIn('<script>', sanitized_app['description'])

            # Korean shorthand "비번" (password) must also trigger 400 sensitive rejection
            with self.assertRaises(LedgerError) as pw_err:
                mgr.generate({'prompt': '넷플릭스 정산 계산기 만들고 로그인 비번은 PobiPass!2026 으로 박아놔줘'})
            self.assertEqual(pw_err.exception.status, 400)
