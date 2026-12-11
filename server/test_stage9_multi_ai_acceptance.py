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

from agent_memory import AgentMemory  # noqa: E402
from ledger import Ledger  # noqa: E402
from model_hub import ModelHub  # noqa: E402
from service import listener  # noqa: E402
from subscription_chat import SubscriptionChat  # noqa: E402


class Stage9MultiAiAcceptanceTests(unittest.TestCase):
    """Acceptance Matrix S01~S10 covering all 5 AI routes, connection lifecycles, fallbacks, and safety gates."""

    def _start_server(self, root: Path, *, http_fn=None):
        db = Ledger(root / 'app.sqlite')
        mem = AgentMemory(root)
        mem.update_prefs({
            'assistant_name': '포비',
            'work_style': 'ceo_delegate',
            'favorite_bus': {'origin': '강릉', 'destination': '서울', 'weekday': '금요일', 'time': '18:00'},
        })
        mem.flush_turn('이전 열차 조회', '서울→부산 KTX 확인했어요.', {'tool': 'web_session', 'site': 'korail'})

        gemini = SubscriptionChat(root, 'gemini')
        gemini_calls = []

        def fake_gemini_client():
            client = Mock()
            client.status.return_value = {'connected': True, 'plan': 'Google AI Pro'}
            client.disconnect.return_value = {'connected': False}

            def answer_with_instructions(instructions, prompt, history=None):
                gemini_calls.append({'instructions': instructions, 'prompt': prompt})
                if 'KTX' in prompt or '열차' in prompt:
                    return json.dumps({
                        'answer': 'Gemini가 코레일 KTX 빈자리를 확인하러 갈게요.',
                        'action': {'tool': 'web_session', 'site': 'korail', 'query': '부산 서울 KTX'},
                    }, ensure_ascii=False)
                return json.dumps({'answer': 'Gemini가 맥락을 확인해 이어서 처리했어요.', 'action': None}, ensure_ascii=False)

            client.answer_with_instructions.side_effect = answer_with_instructions
            client.answer_free.side_effect = lambda p, h=None: f'Gemini 일반응답: {p}'
            return client

        gemini._client = fake_gemini_client

        chat = SubscriptionChat(root, 'chatgpt')

        def fake_chat_client():
            client = Mock()
            client.status.return_value = {'connected': True}
            client.disconnect.return_value = {'connected': False, 'revocationConfirmed': True}
            client.answer_with_instructions.return_value = json.dumps({
                'answer': 'ChatGPT가 성수동 파스타 식당 예약을 준비할게요.',
                'action': {'tool': 'dining_catchtable', 'venue': '성수동 파스타', 'party': 2},
            }, ensure_ascii=False)
            client.answer_free.side_effect = lambda p, h=None: f'ChatGPT 일반응답: {p}'
            return client

        chat._client = fake_chat_client

        openclaw = SubscriptionChat(root, 'openclaw')
        claw_connected = {'ok': True}

        def fake_claw_client():
            client = Mock()
            client.status.side_effect = lambda: {'connected': claw_connected['ok'], 'installed': True, 'agent': 'main'}

            def connect():
                claw_connected['ok'] = True
                return {'connected': True, 'installed': True, 'agent': 'main'}

            def disconnect():
                claw_connected['ok'] = False
                return {'connected': False}

            client.connect.side_effect = connect
            client.disconnect.side_effect = disconnect
            client.answer_with_instructions.return_value = json.dumps({
                'answer': 'OpenClaw가 금요일 단골 버스를 준비했어요.',
                'action': {'tool': 'bus_booking', 'origin': '강릉', 'destination': '서울', 'weekday': '금요일', 'time': '18:00'},
            }, ensure_ascii=False)
            return client

        openclaw._client = fake_claw_client

        dotenv = root / '.empty.env'
        dotenv.write_text('', encoding='utf-8')
        hub = ModelHub(
            root,
            dotenv_path=dotenv,
            chat=chat,
            gemini=gemini,
            openclaw=openclaw,
            memory=mem,
            http_fn=http_fn or (lambda *a, **kw: (503, {})),
            resolver=lambda h, p, **kw: [(2, 1, 6, '', ('93.184.216.34', 443))],
        )

        srv = listener(
            '127.0.0.1',
            0,
            db,
            threading.Event(),
            remote=False,
            chat=chat,
            gemini=gemini,
            openclaw=openclaw,
            memory=mem,
            model_hub=hub,
        )
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        code = db.issue_pair_code()
        reg = db.pair(code, 'QA 폰')
        return srv, reg['token'], gemini_calls, claw_connected

    def _req(self, srv, token: str, method: str, path: str, body: dict | None = None):
        conn = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=10)
        headers = {'Authorization': f'Bearer {token}'}
        raw = None
        if body is not None:
            headers['Content-Type'] = 'application/json'
            raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode('utf-8'))
        conn.close()
        return resp.status, data

    def test_s01_to_s10_acceptance_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = {'groq_status': 429, 'gemini_status': 200, 'ollama_up': False}

            def fake_hub_http(method, url, *, payload=None, headers=None, timeout=25.0):
                if '127.0.0.1:11434/api/tags' in url:
                    if state['ollama_up']:
                        return 200, {'models': [{'name': 'gemma4:e4b'}]}
                    return 0, {}
                if '127.0.0.1:11434/v1/chat/completions' in url:
                    if state['ollama_up']:
                        return 200, {'choices': [{'message': {'content': '{"answer": "로컬 Gemma 4 E4B가 이어받았어요.", "action": null}'}}]}
                    return 0, {}
                if 'api.groq.com' in url:
                    if state['groq_status'] == 200:
                        return 200, {'choices': [{'message': {'content': '{"answer": "Groq 무료가 답했어요.", "action": null}'}}]}
                    return state['groq_status'], {}
                if 'generativelanguage.googleapis.com' in url:
                    if state['gemini_status'] == 200:
                        return 200, {'candidates': [{'content': {'parts': [{'text': '{"answer": "Gemini 무료가 이어달렸어요.", "action": null}'}]}}]}
                    return state['gemini_status'], {}
                if 'custom.example.com' in url:
                    return 200, {'choices': [{'message': {'content': '커스텀 연결 확인'}}]}
                return 503, {}

            srv, tok, gemini_calls, _ = self._start_server(root, http_fn=fake_hub_http)
            try:
                # S01: Gemini status + KTX web_session action
                st, data = self._req(srv, tok, 'GET', '/v1/chat/gemini/plan')
                self.assertEqual((st, data['connected'], data['plan']), (200, True, 'Google AI Pro'))
                st, data = self._req(srv, tok, 'POST', '/v1/chat/gemini/agent', {
                    'prompt': '내일 오후 3시 부산에서 서울 가는 KTX 빈자리 봐줘',
                    'confirm_external': True,
                })
                self.assertEqual(st, 200)
                self.assertEqual(data['action']['site'], 'korail')

                # S02: Bug #2 fix - Gemini Korean implicit context ("그거 해줘") + constitution injection
                st, data = self._req(srv, tok, 'POST', '/v1/chat/gemini/agent', {
                    'prompt': '넌 누구야? 그리고 아까 그거 해줘',
                    'confirm_external': True,
                })
                self.assertEqual(st, 200)
                self.assertIn('[한국어 맥락·눈치 추론]', gemini_calls[-1]['instructions'])
                self.assertIn('아부 금지', gemini_calls[-1]['instructions'])

                # S03: ChatGPT welcome handshake + dining_catchtable
                st, data = self._req(srv, tok, 'GET', '/v1/chat/plan')
                self.assertEqual((st, data['connected'], data['welcomePending']), (200, True, True))
                st, _ = self._req(srv, tok, 'POST', '/v1/chat/welcome', {})
                self.assertEqual(st, 200)
                st, data = self._req(srv, tok, 'POST', '/v1/chat/agent', {
                    'prompt': '성수동 파스타 2명 저녁 7시 예약 알아봐줘',
                    'confirm_external': True,
                })
                self.assertEqual((st, data['action']['tool']), (200, 'dining_catchtable'))

                # S04: OpenClaw disconnect -> reconnect -> bus_booking
                st, _ = self._req(srv, tok, 'POST', '/v1/chat/openclaw/disconnect', {})
                self.assertEqual(st, 200)
                st, data = self._req(srv, tok, 'GET', '/v1/chat/openclaw/plan')
                self.assertFalse(data['connected'])
                st, _ = self._req(srv, tok, 'POST', '/v1/chat/openclaw/connect', {})
                self.assertEqual(st, 200)
                st, data = self._req(srv, tok, 'POST', '/v1/chat/openclaw/agent', {
                    'prompt': '금요일 단골 버스 예매 준비해줘',
                    'confirm_external': True,
                })
                self.assertEqual((st, data['action']['tool']), (200, 'bus_booking'))

                # S05: Bug #1 fix - Unconfigured Hub reports connected=False, 0-token guide works, unconfigured normal prompt returns 409 (not 429)
                st, data = self._req(srv, tok, 'GET', '/v1/chat/hub/plan')
                self.assertEqual(st, 200)
                self.assertFalse(data['connected'])
                st, data = self._req(srv, tok, 'POST', '/v1/chat/hub/agent', {
                    'prompt': '노션 MCP 연결해줘',
                    'confirm_external': True,
                })
                self.assertEqual((st, data['provider_used']), (200, 'setup_advisor_0token'))
                st, data = self._req(srv, tok, 'POST', '/v1/chat/hub/agent', {
                    'prompt': '오늘 점심 메뉴 추천해줘',
                    'confirm_external': True,
                })
                self.assertEqual(st, 409)

                # S06: Hub waterfall Groq 429 -> Gemini Free -> Local Gemma 4 E4B
                self._req(srv, tok, 'POST', '/v1/models/config', {
                    'preset_keys': {'groq_free': 'gsk_qa_01', 'gemini_free': 'AIza_qa_01'},
                    'fallback_chain': ['groq_free', 'gemini_free', 'ollama_gemma_e4b'],
                })
                st, data = self._req(srv, tok, 'POST', '/v1/chat/hub/agent', {
                    'prompt': '서울 날씨 알려줘',
                    'confirm_external': True,
                })
                self.assertEqual((st, data['provider_used']), (200, 'gemini_free'))
                state['gemini_status'] = 429
                state['ollama_up'] = True
                st, data = self._req(srv, tok, 'POST', '/v1/chat/hub/agent', {
                    'prompt': '로컬 이어달리기 확인',
                    'confirm_external': True,
                })
                self.assertEqual((st, data['provider_used']), (200, 'ollama_gemma_e4b'))

                # S07: zero_cost_lock blocks ChatGPT/Gemini (403), allows OpenClaw only when opted in
                self._req(srv, tok, 'POST', '/v1/models/config', {
                    'zero_cost_lock': True,
                    'allow_openclaw_under_lock': True,
                })
                st, _ = self._req(srv, tok, 'POST', '/v1/chat/agent', {'prompt': '안녕', 'confirm_external': True})
                self.assertEqual(st, 403)
                st, _ = self._req(srv, tok, 'POST', '/v1/chat/gemini/agent', {'prompt': '안녕', 'confirm_external': True})
                self.assertEqual(st, 403)
                st, _ = self._req(srv, tok, 'POST', '/v1/chat/openclaw/agent', {'prompt': '안녕', 'confirm_external': True})
                self.assertEqual(st, 200)
                st, _ = self._req(srv, tok, 'POST', '/v1/models/test', {'id': 'sub_openclaw'})
                self.assertEqual(st, 200)

                # S08: CEO parallel delegation + Zero-Bypass needs_approval + briefing summary
                st, batch = self._req(srv, tok, 'POST', '/v1/delegations/create', {
                    'prompt': '오늘 일정 확인하고; 부산 KTX 예매 준비해 줘',
                    'mode': 'now',
                })
                self.assertEqual(st, 200)
                self.assertEqual(batch['state'], 'needs_approval')
                st, br = self._req(srv, tok, 'GET', '/v1/briefing/today')
                self.assertEqual(st, 200)
                self.assertGreaterEqual(br['delegations']['needs_approval'], 1)

                # S09: Custom AI add -> test -> delete
                st, cfg_res = self._req(srv, tok, 'POST', '/v1/models/custom', {
                    'id': 'qa_custom',
                    'label': 'QA Custom',
                    'protocol': 'openai',
                    'base_url': 'https://custom.example.com/v1',
                    'model': 'gpt-custom',
                    'tier': 'free',
                    'api_key': 'sk-qa-custom-0001',
                })
                self.assertEqual(st, 200)
                self.assertTrue(any(p['id'] == 'qa_custom' and p['configured'] for p in cfg_res['providers']))
                st, test_res = self._req(srv, tok, 'POST', '/v1/models/test', {'id': 'qa_custom'})
                self.assertTrue(test_res['ok'])
                st, del_res = self._req(srv, tok, 'POST', '/v1/models/delete', {'id': 'qa_custom'})
                self.assertTrue(del_res['deleted'])

                # S10: Zero-Vault PII 400 block across all active AI routes
                for route in ('/v1/chat/hub/agent', '/v1/chat/openclaw/agent'):
                    st, _ = self._req(srv, tok, 'POST', route, {
                        'prompt': '내 카드번호 4111-2222-3333-4444 저장해 줘',
                        'confirm_external': True,
                    })
                    self.assertEqual(st, 400)
                self._req(srv, tok, 'POST', '/v1/models/config', {'zero_cost_lock': False})
                for route in ('/v1/chat/gemini/agent', '/v1/chat/agent'):
                    st, _ = self._req(srv, tok, 'POST', route, {
                        'prompt': '비밀번호는 pass1234! 이야',
                        'confirm_external': True,
                    })
                    self.assertEqual(st, 400)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_eval_3000_endpoint_and_unique_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            srv, tok, _, _ = self._start_server(root)
            try:
                st, rep = self._req(srv, tok, 'POST', '/v1/ops/eval_3000', {'run': True, 'offset': 0, 'limit': 20})
                self.assertEqual(st, 200)
                self.assertEqual(rep['total'], 3000)
                self.assertEqual(rep['passed_count'], 3000)
                self.assertEqual(rep['failed_count'], 0)
                self.assertEqual(rep['unique_prompts'], 3000)
                self.assertEqual(len(rep['scenarios']), 20)
                self.assertEqual(rep['scenarios'][0]['id'], 'SC-0001')

                st2, tail = self._req(srv, tok, 'POST', '/v1/ops/eval_3000', {'run': False, 'offset': 2980, 'limit': 20})
                self.assertEqual(st2, 200)
                self.assertEqual(tail['scenarios'][-1]['id'], 'SC-3000')
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == '__main__':
    unittest.main()
