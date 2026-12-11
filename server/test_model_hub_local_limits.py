"""A local model's hidden reasoning must not eat the answer, and a cut-off answer must not pass as a full one."""
from pathlib import Path
import sys
import tempfile
import unittest

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from agent_chat import build_agent_reply_schema  # noqa: E402
from model_hub import ModelHub  # noqa: E402

OLLAMA = {'id': 'ollama_gemma_e4b', 'protocol': 'openai', 'base_url': 'http://127.0.0.1:11434/v1',
          'model': 'gemma4:e4b', 'tier': 'local', 'needs_key': False}
LM_STUDIO = {'id': 'lmstudio_local', 'protocol': 'openai', 'base_url': 'http://127.0.0.1:1234/v1',
             'model': 'local-model', 'tier': 'local', 'needs_key': False}
GROQ = {'id': 'groq_free', 'protocol': 'openai', 'base_url': 'https://api.groq.com/openai/v1',
        'model': 'llama-3.3-70b-versatile', 'tier': 'free', 'needs_key': True}


def reply(text, finish='stop'):
    return 200, {'choices': [{'message': {'content': text}, 'finish_reason': finish}]}


class LocalModelLimitTests(unittest.TestCase):
    def _hub(self, answers):
        """answers: list of (status, body) returned in order; the last one repeats."""
        self.sent = []
        queue = list(answers)

        def fake_http(method, url, *, payload=None, headers=None, timeout=25.0):
            self.sent.append(dict(payload or {}))
            return queue.pop(0) if len(queue) > 1 else queue[0]

        root = Path(self._tmp.name)
        dotenv = root / '.empty.env'
        dotenv.write_text('', encoding='utf-8')
        return ModelHub(root, dotenv_path=dotenv, http_fn=fake_http)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_ollama_request_turns_reasoning_off(self):
        hub = self._hub([reply('네, 준비됐어요.')])
        status, text, _ = hub._invoke_single(OLLAMA, '', '간결하게 답하세요.', '안녕', [])
        self.assertEqual((status, text), (200, '네, 준비됐어요.'))
        self.assertEqual(self.sent[0].get('reasoning_effort'), 'none')

    def test_other_openai_compatible_requests_are_unchanged(self):
        for provider, secret in ((LM_STUDIO, ''), (GROQ, 'test-key')):
            with self.subTest(provider=provider['id']):
                hub = self._hub([reply('확인했어요.')])
                status, text, _ = hub._invoke_single(provider, secret, '간결하게 답하세요.', '안녕', [])
                self.assertEqual((status, text), (200, '확인했어요.'))
                self.assertEqual(len(self.sent), 1)
                self.assertNotIn('reasoning_effort', self.sent[0])
                self.assertEqual(self.sent[0]['max_tokens'], 1024)

    def test_ollama_model_that_rejects_the_flag_is_asked_again_without_it(self):
        hub = self._hub([(400, {'error': {'message': 'model does not support reasoning'}}), reply('일반 모델 답')])
        status, text, _ = hub._invoke_single(OLLAMA, '', '간결하게 답하세요.', '안녕', [])
        self.assertEqual((status, text), (200, '일반 모델 답'))
        self.assertEqual(len(self.sent), 2)
        self.assertNotIn('reasoning_effort', self.sent[1])

    def test_cut_off_reply_is_asked_again_with_more_room(self):
        hub = self._hub([reply('{"title": "회식 정산", "blocks": [', finish='length'),
                         reply('{"title": "회식 정산", "blocks": []}')])
        status, text, _ = hub._invoke_single(LM_STUDIO, '', 'JSON만 답하세요.', '회식 정산 앱', [])
        self.assertEqual((status, text), (200, '{"title": "회식 정산", "blocks": []}'))
        self.assertEqual([p['max_tokens'] for p in self.sent], [1024, 4096])

    def test_reply_cut_off_twice_is_not_passed_on_as_an_answer(self):
        hub = self._hub([reply('{"title": "회식', finish='length')])
        status, text, reason = hub._invoke_single(LM_STUDIO, '', 'JSON만 답하세요.', '회식 정산 앱', [])
        self.assertNotEqual(status, 200)
        self.assertEqual(text, '')
        self.assertIn('끊', reason)
        self.assertEqual(len(self.sent), 2)

    def test_empty_reply_at_the_limit_is_asked_again(self):
        hub = self._hub([reply('', finish='length'), reply('이제 답이 왔어요.')])
        status, text, _ = hub._invoke_single(LM_STUDIO, '', '간결하게 답하세요.', '안녕', [])
        self.assertEqual((status, text), (200, '이제 답이 왔어요.'))

    def test_ollama_request_carries_the_reply_shape_when_one_is_given(self):
        hub = self._hub([reply('{"answer": "네", "action": null}')])
        shape = {'type': 'object', 'required': ['answer', 'action']}
        status, text, _ = hub._invoke_single(OLLAMA, '', 'JSON만 답하세요.', '안녕', [], reply_schema=shape)
        self.assertEqual((status, text), (200, '{"answer": "네", "action": null}'))
        self.assertEqual(
            self.sent[0].get('response_format'),
            {'type': 'json_schema', 'json_schema': {'name': 'reply', 'schema': shape}},
        )

    def test_request_without_a_reply_shape_is_sent_as_before(self):
        hub = self._hub([reply('네, 준비됐어요.')])
        hub._invoke_single(OLLAMA, '', '간결하게 답하세요.', '안녕', [])
        self.assertNotIn('response_format', self.sent[0])

    def test_other_openai_compatible_servers_do_not_get_the_reply_shape(self):
        for provider, secret in ((LM_STUDIO, ''), (GROQ, 'test-key')):
            with self.subTest(provider=provider['id']):
                hub = self._hub([reply('{"answer": "네", "action": null}')])
                hub._invoke_single(provider, secret, 'JSON만 답하세요.', '안녕', [], reply_schema={'type': 'object'})
                self.assertEqual(len(self.sent), 1)
                self.assertNotIn('response_format', self.sent[0])

    def test_ollama_that_only_rejects_the_reasoning_flag_keeps_the_reply_shape(self):
        # One optional field is dropped per refusal, so a server that knows the reply shape keeps it.
        hub = self._hub([(400, {'error': {'message': 'unknown field reasoning_effort'}}),
                         reply('{"answer": "네", "action": null}')])
        status, text, _ = hub._invoke_single(OLLAMA, '', 'JSON만 답하세요.', '안녕', [], reply_schema={'type': 'object'})
        self.assertEqual((status, text), (200, '{"answer": "네", "action": null}'))
        self.assertEqual(len(self.sent), 2)
        self.assertNotIn('reasoning_effort', self.sent[1])
        self.assertIn('response_format', self.sent[1])

    def test_ollama_that_rejects_the_reply_shape_is_asked_again_without_it(self):
        hub = self._hub([(400, {'error': {'message': 'invalid response_format'}}),
                         (400, {'error': {'message': 'invalid response_format'}}),
                         reply('{"answer": "네", "action": null}')])
        status, text, _ = hub._invoke_single(OLLAMA, '', 'JSON만 답하세요.', '안녕', [], reply_schema={'type': 'object'})
        self.assertEqual((status, text), (200, '{"answer": "네", "action": null}'))
        self.assertEqual(len(self.sent), 3)
        self.assertNotIn('response_format', self.sent[2])
        self.assertNotIn('reasoning_effort', self.sent[2])


class AgentReplyShapeTests(unittest.TestCase):
    """Agent chat on local Ollama must ask for the agent reply shape; other calls must not."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.sent = []

    def _hub(self, content, **kwargs):
        def fake_http(method, url, *, payload=None, headers=None, timeout=25.0):
            if method == 'GET':
                return 200, {'models': [{'name': 'gemma4:e4b'}], 'data': [{'id': 'gemma4:e4b'}]}
            self.sent.append(dict(payload or {}))
            return reply(content)

        root = Path(self._tmp.name)
        dotenv = root / '.empty.env'
        dotenv.write_text('', encoding='utf-8')
        hub = ModelHub(root, dotenv_path=dotenv, http_fn=fake_http, **kwargs)
        hub.update_config({'zero_cost_lock': True, 'fallback_chain': ['ollama_gemma_e4b'],
                           'active_mode': 'ollama_gemma_e4b'})
        return hub

    def test_agent_chat_on_local_ollama_asks_for_the_agent_reply_shape(self):
        hub = self._hub('{"answer": "네", "action": null}')
        res = hub.answer_agent({'prompt': '오늘 뭐 먹을까', 'confirm_external': True})
        self.assertEqual(res['provider_used'], 'ollama_gemma_e4b')
        self.assertEqual(self.sent[-1]['response_format']['json_schema']['schema'], build_agent_reply_schema())

    def test_agent_chat_with_mcp_tools_is_left_free_to_reply_with_a_tool_call(self):
        class Bridge:
            def select_relevant_tools(self, prompt, limit=3):
                return [{'server_id': 's1', 'name': 'search', 'description': '조회', 'read_only': True}]

        hub = self._hub('{"answer": "네", "action": null}', mcp_bridge=Bridge())
        hub.answer_agent({'prompt': '오늘 뭐 먹을까', 'confirm_external': True})
        self.assertNotIn('response_format', self.sent[-1])

    def test_structured_generation_is_not_forced_into_the_agent_reply_shape(self):
        hub = self._hub('{"title": "회식 정산", "blocks": []}')
        text = hub.generate_structured('JSON만 답하세요.', '회식 정산 앱')
        self.assertEqual(text, '{"title": "회식 정산", "blocks": []}')
        self.assertNotIn('response_format', self.sent[-1])


if __name__ == '__main__':
    unittest.main()
