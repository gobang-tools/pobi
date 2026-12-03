import json
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import chatgpt_plan as plan
import free_chat
import gemini_plan as g
from ledger import LedgerError
from subscription_chat import SubscriptionChat


class FreeChatValidationTests(unittest.TestCase):
    def test_schema_rejects_invalid_shapes_and_bounds(self):
        bad_payloads = [
            None,
            [],
            {},
            {'prompt': '오늘 저녁 뭐 먹지?'},
            {'prompt': '오늘 저녁 뭐 먹지?', 'confirm_external': False},
            {'prompt': '오늘 저녁 뭐 먹지?', 'confirm_external': 'true'},
            {'prompt': '   ', 'confirm_external': True},
            {'prompt': 123, 'confirm_external': True},
            {'prompt': '가' * (free_chat.MAX_PROMPT_CHARS + 1), 'confirm_external': True},
            {'prompt': '안녕\x00하세요', 'confirm_external': True},
            {'prompt': '안녕', 'confirm_external': True, 'extra': 1},
            {'prompt': '안녕', 'confirm_external': True, 'history': 'bad'},
            {'prompt': '안녕', 'confirm_external': True,
             'history': [{'role': 'user', 'text': '질문'}] * (free_chat.MAX_HISTORY_TURNS + 1)},
            {'prompt': '안녕', 'confirm_external': True, 'history': [{'role': 'system', 'text': '규칙'}]},
            {'prompt': '안녕', 'confirm_external': True, 'history': [{'role': 'user', 'text': '  '}]},
            {'prompt': '안녕', 'confirm_external': True,
             'history': [{'role': 'user', 'text': '나' * (free_chat.MAX_TURN_CHARS + 1)}]},
            {'prompt': '안녕', 'confirm_external': True,
             'history': [{'role': 'assistant', 'text': '답변', 'extra': 'x'}]},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload), self.assertRaises(LedgerError) as err:
                free_chat.validate_free_request(payload)
            self.assertEqual(err.exception.status, 400)

    def test_sensitive_pii_finance_and_secrets_fail_closed_without_echo(self):
        sensitive = [
            '내 비밀번호는 secret123이야',
            '주민등록번호 900101-1234567 확인해줘',
            '010-1234-5678로 연락해줘',
            '02-1234-5678 전화번호 저장해줘',
            '내 이메일 user@example.com 으로 보내줘',
            '카드번호 1234-5678-9012-3456 혜택 알려줘',
            '내 카드 혜택 비교해줘',
            '내 보험 보험료 얼마야',
            '계좌 잔액 100만원 확인',
            'OTP 인증번호 482910 입력해줘',
            'sk-1234567890abcdefghijklmnop 키 써줘',
            'AIzaSyDummyKey1234567890123456789012',
            '-----BEGIN PRIVATE KEY-----',
        ]
        for secret in sensitive:
            with self.subTest(secret=secret):
                with self.assertRaises(LedgerError) as err:
                    free_chat.validate_free_request({'prompt': secret, 'confirm_external': True})
                self.assertEqual(err.exception.status, 400)
                self.assertNotIn(secret, err.exception.message)
                with self.assertRaises(LedgerError) as hist_err:
                    free_chat.validate_free_request({
                        'prompt': '이어서 말해줘',
                        'confirm_external': True,
                        'history': [{'role': 'user', 'text': secret}],
                    })
                self.assertEqual(hist_err.exception.status, 400)
                self.assertNotIn(secret, hist_err.exception.message)

    def test_valid_prompt_and_history_are_sanitized(self):
        prompt, history = free_chat.validate_free_request({
            'prompt': '  오늘 저녁 메뉴 추천해줘  ',
            'history': [
                {'role': 'user', 'text': '  비 오는 날이야  '},
                {'role': 'assistant', 'text': '  따뜻한 국물 요리는 어때요?  '},
            ],
            'confirm_external': True,
        })
        self.assertEqual(prompt, '오늘 저녁 메뉴 추천해줘')
        self.assertEqual(history, [
            {'role': 'user', 'text': '비 오는 날이야'},
            {'role': 'assistant', 'text': '따뜻한 국물 요리는 어때요?'},
        ])

    def test_free_instructions_establish_pobi_persona_and_honest_boundaries(self):
        self.assertIn('포비', free_chat.FREE_INSTRUCTIONS)
        self.assertIn('실제로 수행했다고 말하지 마세요', free_chat.FREE_INSTRUCTIONS)
        self.assertIn('헤이유미', free_chat.FREE_INSTRUCTIONS)
        self.assertIn('캐치테이블', free_chat.FREE_INSTRUCTIONS)


class SubscriptionFreeChatTests(unittest.TestCase):
    def test_subscription_chat_routes_and_guards_both_providers(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('chatgpt', 'gemini'):
                with self.subTest(provider=name):
                    chat = SubscriptionChat(Path(folder), name)
                    provider = Mock()
                    provider.status.return_value = {'connected': False}
                    with patch.object(chat, '_client', return_value=provider):
                        with self.assertRaises(LedgerError) as pii:
                            chat.answer_free({'prompt': '비밀번호 1234', 'confirm_external': True})
                        self.assertEqual(pii.exception.status, 400)
                        provider.status.assert_not_called()

                        with self.assertRaises(LedgerError) as disconnected:
                            chat.answer_free({'prompt': '오늘 날씨 어때?', 'confirm_external': True})
                        self.assertEqual(disconnected.exception.status, 409)
                        provider.answer_free.assert_not_called()

                        provider.status.return_value = {'connected': True}
                        provider.answer_free.return_value = f'{name} 자유 응답'
                        history = [{'role': 'user', 'text': '안녕'}, {'role': 'assistant', 'text': '안녕하세요'}]
                        reply = chat.answer_free({
                            'prompt': '주말 나들이 추천해줘',
                            'history': history,
                            'confirm_external': True,
                        })
                        self.assertEqual(reply, f'{name} 자유 응답')
                        provider.answer_free.assert_called_once_with('주말 나들이 추천해줘', history)

    def test_busy_lock_returns_429(self):
        with tempfile.TemporaryDirectory() as folder:
            chat = SubscriptionChat(Path(folder), 'chatgpt')
            started, release = threading.Event(), threading.Event()
            provider = Mock()
            provider.status.return_value = {'connected': True}

            def slow_answer(prompt, history):
                started.set()
                self.assertTrue(release.wait(3))
                return '완료'

            provider.answer_free.side_effect = slow_answer
            with patch.object(chat, '_client', return_value=provider):
                results = []
                worker = threading.Thread(
                    target=lambda: results.append(chat.answer_free({'prompt': '첫 질문', 'confirm_external': True})),
                )
                worker.start()
                self.assertTrue(started.wait(2))
                try:
                    with self.assertRaises(LedgerError) as busy:
                        chat.answer_free({'prompt': '둘째 질문', 'confirm_external': True})
                    self.assertEqual(busy.exception.status, 429)
                finally:
                    release.set()
                    worker.join(3)
                self.assertEqual(results, ['완료'])


class ProviderFreeAdapterTests(unittest.TestCase):
    def test_chatgpt_answer_free_uses_responses_store_false_and_history(self):
        with tempfile.TemporaryDirectory() as folder:
            client = plan.PlanClient(Path(folder))
            stream_events = [
                {'type': 'response.output_text.delta', 'delta': '김치찌개 추천해요.'},
                {'type': 'response.completed'},
            ]
            raw = b''.join(b'data: ' + json.dumps(ev).encode() + b'\n\n' for ev in stream_events)

            @contextmanager
            def fake_request(url, **kwargs):
                fake_request.last_url = url
                fake_request.last_kwargs = kwargs
                yield BytesIO(raw)

            with (
                patch.object(client, '_access', return_value='test-access'),
                patch.object(plan, '_json_request', return_value={'models': [{'slug': 'gpt-5', 'visibility': 'list'}]}),
                patch.object(plan, '_request', side_effect=fake_request),
            ):
                reply = client.answer_free(
                    '매운 거 말고 추천해줘',
                    [{'role': 'user', 'text': '저녁 메뉴 골라줘'}, {'role': 'assistant', 'text': '김치찌개 어때요?'}],
                )
            self.assertEqual(reply, '김치찌개 추천해요.')
            self.assertEqual(fake_request.last_url, plan.API + '/responses')
            payload = fake_request.last_kwargs['payload']
            self.assertFalse(payload['store'])
            self.assertEqual(payload['instructions'], free_chat.FREE_INSTRUCTIONS)
            self.assertEqual(payload['input'], [
                {'role': 'user', 'content': '저녁 메뉴 골라줘'},
                {'role': 'assistant', 'content': '김치찌개 어때요?'},
                {'role': 'user', 'content': '매운 거 말고 추천해줘'},
            ])

    def test_gemini_answer_free_runs_sandboxed_profile_and_cleans_409(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            client = g.GeminiPlan(root)
            profile = root / 'gemini-plan' / 'profile-abcd1234'
            profile.mkdir(parents=True)
            (profile / 'plan').write_text('Google AI Pro')
            (root / 'gemini-plan' / 'connected').write_text(profile.name)

            fake_rpc = Mock()
            fake_rpc.call.return_value = {'stopReason': 'end_turn'}

            @contextmanager
            def fake_client(prof):
                self.assertEqual(prof, profile)
                yield fake_rpc

            def fake_call(method, params, **kwargs):
                if method == 'session/prompt':
                    kwargs['chunks'].append('서울숲 산책을 추천해요.')
                    return {'stopReason': 'end_turn'}
                raise AssertionError(method)

            fake_rpc.call.side_effect = fake_call
            history = [{'role': 'user', 'text': '주말이야'}]
            with (
                patch.object(g, '_client', side_effect=fake_client),
                patch.object(g, '_session', return_value=('sess-1', 'Google AI Pro')),
            ):
                reply = client.answer_free('가볼 만한 곳 추천해줘', history)
            self.assertEqual(reply, '서울숲 산책을 추천해요.')
            sent_text = fake_rpc.call.call_args.args[1]['prompt'][0]['text']
            self.assertTrue(sent_text.startswith(free_chat.FREE_INSTRUCTIONS + '\n'))
            self.assertEqual(
                json.loads(sent_text.split('\n', 1)[1]),
                {'질문': '가볼 만한 곳 추천해줘', '최근 대화': history},
            )

            with (
                patch.object(g, '_client', side_effect=fake_client),
                patch.object(g, '_session', side_effect=LedgerError(409, '만료됨')),
                self.assertRaises(LedgerError),
            ):
                client.answer_free('다시 물어보기')
            self.assertFalse(profile.exists())
            self.assertFalse((root / 'gemini-plan' / 'connected').exists())
