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

from agent_chat import build_compact_agent_instructions  # noqa: E402
from agent_memory import AgentMemory, KST  # noqa: E402
from briefing import BriefingManager  # noqa: E402
from delegation_engine import DelegationManager  # noqa: E402
from harness_constitution import (  # noqa: E402
    build_first_meeting_onboarding,
    classify_task_tier,
    infer_korean_implicit_context,
)
from ledger import Ledger, LedgerError  # noqa: E402
from mini_apps import MiniAppManager  # noqa: E402
from model_hub import ModelHub  # noqa: E402
from reservation_ledger import ReservationLedger  # noqa: E402
from service import listener  # noqa: E402


class Stage8CeoDelegationTests(unittest.TestCase):
    def test_harness_constitution_korean_implicit_context_and_compact_budget(self):
        prefs = {
            'work_style': 'ceo_delegate',
            'favorite_bus': {'origin': '강릉', 'destination': '서울', 'weekday': '금요일', 'time': '18:00'},
            'preferred_areas': ['강남', '합정'],
            'rail_origin': '서울',
        }
        ctx = infer_korean_implicit_context('포비야 그거 해줘', prefs=prefs, recent_facts=['지난주 부산 KTX 이용'])
        self.assertTrue(ctx['matched'])
        self.assertIn('단골이동', ctx['compact_hint'])

        deep_ctx = infer_korean_implicit_context('자기 전에 3가지 세팅해놔', prefs=prefs)
        self.assertTrue(deep_ctx['suggest_delegation'])
        self.assertEqual(classify_task_tier('자기 전에 3가지 세팅해놔'), 'deep')
        self.assertEqual(classify_task_tier('오늘 서울 날씨'), 'fast')

        compact = build_compact_agent_instructions(
            prefs=prefs,
            recent_facts=['부산 출장 완료'],
            mcp_tools=[{'server_id': 's1', 'name': f't_{i}', 'description': '조회 도구', 'read_only': True} for i in range(5)],
            implicit_context=ctx,
        )
        self.assertLess(len(compact), 1400)
        self.assertIn('아부금지', compact)
        self.assertIn('ceo_delegate', compact)

        onb = build_first_meeting_onboarding(prefs)
        self.assertEqual(len(onb['trust_promises']), 3)
        self.assertEqual(len(onb['work_styles']), 3)
        self.assertTrue(any(q['mode'] == 'overnight' for q in onb['quick_delegations']))

    def test_model_hub_task_aware_routing_respects_zero_cost_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dotenv = root / '.openclaw.env'
            dotenv.write_text('GROQ_API_KEY="gsk_fast_0001"\nGEMINI_API_KEY="AIza_deep_0001"\n', encoding='utf-8')
            os.chmod(dotenv, 0o600)

            seen_urls = []

            def fake_http(method, url, *, payload=None, headers=None, timeout=25.0):
                seen_urls.append(url)
                if 'api.groq.com' in url:
                    return 200, {'choices': [{'message': {'content': '{"answer": "Groq 빠른 응답", "action": null}'}}]}
                if 'generativelanguage.googleapis.com' in url:
                    return 200, {'candidates': [{'content': {'parts': [{'text': '{"answer": "Gemini 깊은 분석 응답", "action": null}'}]}}]}
                return 503, {}

            mem = AgentMemory(root)
            hub = ModelHub(
                root,
                memory=mem,
                dotenv_path=dotenv,
                http_fn=fake_http,
                resolver=lambda h, p, **kw: [(2, 1, 6, '', ('93.184.216.34', 443))],
            )
            hub.upsert_custom({
                'label': 'Paid Claude',
                'protocol': 'anthropic',
                'base_url': 'https://api.anthropic.com/v1',
                'model': 'claude-sonnet-4-6',
                'api_key': 'sk-ant-paid-key-1234',
                'tier': 'paid',
            })
            hub.update_config({
                'zero_cost_lock': True,
                'fallback_chain': ['groq_free', 'gemini_free'],
            })

            fast_res = hub.answer_agent({'prompt': '오늘 날씨 어때', 'confirm_external': True})
            self.assertEqual(fast_res['provider_used'], 'groq_free')
            self.assertEqual(fast_res['task_tier'], 'fast')

            deep_res = hub.answer_agent({'prompt': '꼬인 환불과 일정 대안을 종합 비교 분석해줘', 'confirm_external': True})
            self.assertEqual(deep_res['provider_used'], 'gemini_free')
            self.assertEqual(deep_res['task_tier'], 'deep')
            self.assertFalse(any('anthropic.com' in u for u in seen_urls))

            traces = hub.recent_traces(limit=2)
            self.assertEqual(traces[0]['task_tier'], 'deep')

    def test_delegation_parallel_execution_tenacity_retry_and_zero_bypass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem = AgentMemory(root)
            rledger = ReservationLedger(root)
            briefings = BriefingManager(root, memory=mem, ledger=rledger)
            apps = MiniAppManager(root, memory=mem, ledger=rledger)

            mock_hub = Mock()
            calls = []

            def flaky_answer(data):
                calls.append(data['prompt'])
                if len(calls) == 1:
                    raise RuntimeError('429 transient error')
                return {'answer': '재시도 끝에 대안 2가지를 정리했습니다.'}

            mock_hub.answer_agent.side_effect = flaky_answer

            mgr = DelegationManager(
                root,
                model_hub=mock_hub,
                memory=mem,
                briefings=briefings,
                ledger=rledger,
                mini_apps=apps,
            )

            with self.assertRaises(LedgerError) as sec_err:
                mgr.create_batch({'prompt': '비밀번호 password1234 넣고 예매해줘', 'mode': 'now'})
            self.assertEqual(sec_err.exception.status, 403)

            batch = mgr.create_batch({
                'prompt': (
                    '오늘 일정 브리핑 정리\n'
                    '이번 주 부산 KTX 예매 준비\n'
                    '렌트카 환불 꼬인 문제 대안 조사\n'
                    '주말 모임 N빵 미니앱 만들기'
                ),
                'mode': 'now',
            })
            self.assertEqual(batch['parallel_peak'], 4)
            self.assertEqual(batch['state'], 'needs_approval')
            self.assertGreaterEqual(batch['delegation_multiplier'], 1.0)
            self.assertGreaterEqual(batch['estimated_minutes_saved'], 20)

            by_kind = {t['kind']: t for t in batch['tasks']}
            self.assertEqual(by_kind['briefing']['state'], 'done')
            self.assertEqual(by_kind['mini_app_draft']['state'], 'done')
            self.assertEqual(by_kind['booking_prep']['state'], 'needs_approval')
            self.assertTrue(by_kind['booking_prep']['requires_approval'])
            self.assertEqual(by_kind['research']['state'], 'done')
            self.assertEqual(by_kind['research']['attempts'], 2)
            self.assertIn('대안', by_kind['research']['summary'])

            approved = mgr.approve_task(batch['id'], by_kind['booking_prep']['id'], True)
            self.assertEqual(approved['state'], 'done')

    def test_overnight_delegation_dispatch_briefing_and_http_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Ledger(str(root / 'tasks.sqlite'))
            token = db.create_device('iPhone', role='mobile')['token']
            srv = listener('127.0.0.1', 0, db, threading.Event())
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            port = srv.server_address[1]

            def call(method: str, path: str, body=None):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
                raw = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else b''
                conn.request(method, path, body=raw if method == 'POST' else None, headers=headers)
                resp = conn.getresponse()
                payload = json.loads(resp.read().decode('utf-8'))
                conn.close()
                return resp.status, payload

            try:
                st, style_out = call('POST', '/v1/delegations/style', {'work_style': 'warm_partner'})
                self.assertEqual(st, 200)
                self.assertEqual(style_out['work_style'], 'warm_partner')

                st, created = call('POST', '/v1/delegations/create', {
                    'prompt': '내일 일정 브리핑\n단골 버스 예매 준비',
                    'mode': 'overnight',
                    'run_at_kst': '02:00',
                })
                self.assertEqual(st, 200)
                self.assertEqual(created['state'], 'scheduled')

                st, status_res = call('GET', '/v1/delegations')
                self.assertEqual(st, 200)
                self.assertEqual(status_res['stats']['overnight_queued'], 1)

                from datetime import datetime, timedelta  # noqa: E402
                future = datetime.now(KST) + timedelta(days=2)
                dispatched = srv.delegations.dispatch_due(now=future)
                self.assertEqual(len(dispatched), 1)
                self.assertTrue(dispatched[0]['overnight_dispatched'])

                dig = srv.briefings.build_today(now=future)
                self.assertIsNotNone(dig['delegations'])
                self.assertEqual(dig['delegations']['overnight_completed'], 1)
                self.assertEqual(dig['delegations']['needs_approval'], 1)

                prep_task = next(item for item in dispatched[0]['tasks'] if item['state'] == 'needs_approval')
                st, app_res = call('POST', '/v1/delegations/approve', {
                    'batch_id': dispatched[0]['id'],
                    'task_id': prep_task['id'],
                    'approved': True,
                })
                self.assertEqual(st, 200)
                self.assertEqual(app_res['state'], 'done')
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == '__main__':
    unittest.main()
