"""Tests for AI-First agent prompt construction, action allowlist validation, and HTTP routing."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import agent_chat  # noqa: E402
from ledger import Ledger, LedgerError  # noqa: E402
from service import listener  # noqa: E402
from subscription_chat import SubscriptionChat  # noqa: E402


class AgentChatUnitTests(unittest.TestCase):
    def test_build_instructions_includes_readiness_and_json_contract(self):
        items = [
            {'id': 'gemini', 'label': 'Gemini 구독 대화', 'ready': True, 'note': 'Google AI Ultra'},
            {'id': 'pobi_chrome', 'label': '포비 전용 Chrome', 'ready': True, 'note': '준비됨'},
        ]
        instructions = agent_chat.build_agent_instructions(
            items,
            next_bus={'origin': '강릉', 'destination': '서울', 'weekday': '금요일', 'time': '18:00', 'date': '2026-12-04', 'party': 1, 'site': 'kobus'},
            recent_facts=['어제 성수동 식당 조회함'],
        )
        self.assertIn('gemini', instructions)
        self.assertIn('pobi_chrome', instructions)
        self.assertIn('[READY]', instructions)
        self.assertIn('web_session', instructions)
        self.assertIn('bus_booking', instructions)
        self.assertIn('watch_create', instructions)
        self.assertIn('강릉 → 서울 금요일 18:00 (다가오는 날짜 2026-12-04)', instructions)
        self.assertIn('어제 성수동 식당 조회함', instructions)
        self.assertIn('dining_heyyumi', instructions)

        bus_res = agent_chat.parse_agent_response(json.dumps({
            'answer': '단골 금요일 18시 강릉→서울 고속버스를 준비했어요.',
            'action': {'tool': 'bus_booking', 'site': '고속버스', 'origin': '강릉', 'destination': '서울', 'weekday': '금요일', 'time': '18:00'},
        }, ensure_ascii=False))
        self.assertEqual(bus_res['action'], {
            'tool': 'bus_booking',
            'site': 'kobus',
            'origin': '강릉',
            'destination': '서울',
            'weekday': '금요일',
            'time': '18:00',
        })

    def test_parse_agent_response_handles_clean_fenced_plain_and_sanitizes_actions(self):
        clean = agent_chat.parse_agent_response(json.dumps({
            'answer': '성수동 캐치테이블 웹에서 바로 찾아볼게요.',
            'action': {'tool': 'web_session', 'site': '캐치테이블', 'query': '성수동 파스타', 'party': '2', 'extra': 'ignored'},
        }, ensure_ascii=False))
        self.assertEqual(clean['answer'], '성수동 캐치테이블 웹에서 바로 찾아볼게요.')
        self.assertEqual(clean['action'], {
            'tool': 'web_session',
            'site': 'catchtable',
            'query': '성수동 파스타',
            'party': 2,
        })

        fenced = agent_chat.parse_agent_response(
            '여기에 응답이 있습니다.\n```json\n'
            '{"answer": "헤이유미로 실시간 빈자리를 확인할게요.", "action": {"tool": "dining_heyyumi", "venue": "성수동", "party": 2}}\n'
            '```',
        )
        self.assertEqual(fenced['action'], {'tool': 'dining_heyyumi', 'venue': '성수동', 'party': 2})

        plain = agent_chat.parse_agent_response('오늘 날씨가 맑네요. 외출하기 좋아요.')
        self.assertEqual(plain, {'answer': '오늘 날씨가 맑네요. 외출하기 좋아요.', 'action': None})

        bad_tool = agent_chat.parse_agent_response(json.dumps({
            'answer': '안내만 드릴게요.',
            'action': {'tool': 'shell_exec', 'query': 'rm -rf /'},
        }))
        self.assertEqual(bad_tool, {'answer': '안내만 드릴게요.', 'action': None})

        pii_action = agent_chat.parse_agent_response(json.dumps({
            'answer': '확인해 보세요.',
            'action': {'tool': 'web_session', 'site': 'catchtable', 'query': '010-1234-5678'},
        }))
        self.assertEqual(pii_action['action'], {'tool': 'web_session', 'site': 'catchtable'})

        with self.assertRaises(LedgerError) as empty_err:
            agent_chat.parse_agent_response('   ')
        self.assertEqual(empty_err.exception.status, 502)

    def test_subscription_agent_rejects_pii_and_enforces_lock_and_status(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('chatgpt', 'gemini', 'openclaw'):
                with self.subTest(provider=name):
                    chat = SubscriptionChat(Path(folder), name)
                    provider = Mock()
                    provider.status.return_value = {'connected': False}
                    with patch.object(chat, '_client', return_value=provider):
                        with self.assertRaises(LedgerError) as pii:
                            chat.answer_agent({'prompt': '비밀번호 1234 알려줘', 'confirm_external': True})
                        self.assertEqual(pii.exception.status, 400)
                        provider.status.assert_not_called()

                        with self.assertRaises(LedgerError) as disconnected:
                            chat.answer_agent({'prompt': '성수동 식당 예약', 'confirm_external': True})
                        self.assertEqual(disconnected.exception.status, 409)

                        provider.status.return_value = {'connected': True}
                        provider.answer_with_instructions.return_value = json.dumps({
                            'answer': '전용 Chrome에서 열어드릴게요.',
                            'action': {'tool': 'web_session', 'site': 'catchtable', 'query': '성수동'},
                        })
                        res = chat.answer_agent(
                            {'prompt': '캐치테이블에서 성수동 식당 찾아줘', 'confirm_external': True},
                            readiness_items=[{'id': 'pobi_chrome', 'label': 'Chrome', 'ready': True, 'note': '준비됨'}],
                        )
                        self.assertEqual(res['answer'], '전용 Chrome에서 열어드릴게요.')
                        self.assertEqual(res['action'], {'tool': 'web_session', 'site': 'catchtable', 'query': '성수동'})

    def test_busy_lock_returns_429(self):
        with tempfile.TemporaryDirectory() as folder:
            chat = SubscriptionChat(Path(folder), 'gemini')
            started, release = threading.Event(), threading.Event()
            provider = Mock()
            provider.status.return_value = {'connected': True}

            def slow_agent(instructions, prompt, history):
                started.set()
                self.assertTrue(release.wait(3))
                return '{"answer": "완료", "action": null}'

            provider.answer_with_instructions.side_effect = slow_agent
            with patch.object(chat, '_client', return_value=provider):
                out = []
                t = threading.Thread(
                    target=lambda: out.append(chat.answer_agent({'prompt': '첫 질문', 'confirm_external': True})),
                )
                t.start()
                self.assertTrue(started.wait(2))
                try:
                    with self.assertRaises(LedgerError) as err:
                        chat.answer_agent({'prompt': '둘째 질문', 'confirm_external': True})
                    self.assertEqual(err.exception.status, 429)
                finally:
                    release.set()
                    t.join(3)
                self.assertEqual(out, [{'answer': '완료', 'action': None}])


class AgentChatHttpTests(unittest.TestCase):
    def test_http_agent_routes_enforce_auth_role_and_forward_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            db = Ledger(folder / 'ledger.sqlite')
            mobile = db.create_device('iPhone 15 Pro Max', role='mobile')
            dm = db.create_device('Discord DM', role='discord')

            fake_chat = Mock()
            fake_chat.status.return_value = {'connected': False}
            fake_chat.answer_agent.return_value = {
                'answer': 'GPT 비서 안내',
                'action': {'tool': 'rail_korail', 'origin': '서울', 'destination': '부산'},
            }
            fake_gemini = Mock()
            fake_gemini.status.return_value = {'connected': True, 'plan': 'Google AI Ultra'}
            fake_gemini.answer_agent.return_value = {
                'answer': 'Gemini 비서 안내',
                'action': {'tool': 'web_session', 'site': 'catchtable', 'query': '성수동'},
            }

            srv = listener('127.0.0.1', 0, db, threading.Event(), chat=fake_chat, gemini=fake_gemini)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            port = srv.server_address[1]

            def send(path, token=None, body=None):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                headers = {'Content-Type': 'application/json'}
                if token:
                    headers['Authorization'] = f'Bearer {token}'
                conn.request('POST', path, json.dumps(body or {}), headers)
                resp = conn.getresponse()
                data = json.loads(resp.read())
                conn.close()
                return resp.status, data

            payload = {'prompt': '성수동 예약해줘', 'confirm_external': True}
            self.assertEqual(send('/v1/chat/gemini/agent', body=payload)[0], 401)
            self.assertEqual(send('/v1/chat/gemini/agent', token=dm['token'], body=payload)[0], 403)

            with patch('readiness.collect_readiness', return_value=[{'id': 'pobi_chrome', 'ready': True}]):
                st, gdata = send('/v1/chat/gemini/agent', token=mobile['token'], body=payload)
                self.assertEqual(st, 200)
                self.assertEqual(gdata['action']['tool'], 'web_session')

                st2, cdata = send('/v1/chat/agent', token=mobile['token'], body=payload)
                self.assertEqual(st2, 200)
                self.assertEqual(cdata['action']['tool'], 'rail_korail')


if __name__ == '__main__':
    unittest.main()
