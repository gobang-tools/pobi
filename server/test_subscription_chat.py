from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from chatgpt_plan import PlanError
from ledger import LedgerError
from subscription_chat import SubscriptionChat, plan_errors


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.chat = SubscriptionChat(Path(folder.name))
        self.provider = Mock()
        self.provider.status.return_value = {'connected': False}
        self.enter_patch = patch.object(self.chat, '_client', return_value=self.provider)
        self.enter_patch.start()
        self.addCleanup(self.enter_patch.stop)

    def test_one_browser_consent_and_retry_after_denial(self):
        started, release = threading.Event(), threading.Event()

        def authorize():
            started.set()
            self.assertTrue(release.wait(3))
            raise PlanError(403, '동의가 필요해요.')

        self.provider.connect.side_effect = authorize
        pending = {'connected': False, 'pending': True}
        self.assertEqual(self.chat.connect(), pending)
        self.assertTrue(started.wait(2))
        try:
            self.assertEqual(self.chat.connect(), pending)
            self.assertEqual(self.chat.status(), pending)
            with self.assertRaises(LedgerError) as raised:
                self.chat.disconnect()
            self.assertEqual(raised.exception.status, 409)
            with self.assertRaises(LedgerError) as raised:
                self.chat.answer({'topic': 'phone', 'intent': 'find'})
            self.assertEqual(raised.exception.status, 429)
            self.provider.connect.assert_called_once()
        finally:
            release.set()
        self.assertTrue(self.chat._operation.acquire(timeout=3))
        self.chat._operation.release()
        with self.assertRaisesRegex(LedgerError, '동의가 필요'):
            self.chat.status()
        # The Mac owner can finish the connection outside the phone request.
        self.provider.status.return_value = {'connected': True, 'identity': 'fixture'}
        self.assertTrue(self.chat.status()['connected'])
        self.assertEqual(self.chat.connect(), {'connected': True, 'pending': False})
        self.assertEqual(self.chat.status(), {'connected': True, 'pending': False, 'welcomePending': True})

    def test_unlinked_does_not_fetch_and_provider_expiry_preserves_phone_pairing(self):
        request = {'topic': 'phone', 'intent': 'explain'}
        with patch('chat_sources.public_request') as facts, self.assertRaises(LedgerError):
            self.chat.answer(request)
        facts.assert_not_called()
        self.provider.answer.assert_not_called()
        self.provider.status.return_value = {'connected': True}
        self.provider.answer.side_effect = PlanError(401, '구독 연결을 다시 확인해 주세요.')
        with self.assertRaises(LedgerError) as raised, plan_errors():
            self.chat.answer(request)
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(self.chat.status(), {'connected': True, 'pending': False, 'welcomePending': True})

    def test_welcome_dismissal_survives_restart_without_revoking_access(self):
        with self.assertRaises(LedgerError):
            self.chat.acknowledge_welcome()
        self.provider.status.return_value = {'connected': True}
        self.assertTrue(self.chat.status()['welcomePending'])
        self.assertEqual(self.chat.acknowledge_welcome(), {'acknowledged': True})
        another = SubscriptionChat(self.chat.root)
        with patch.object(another, '_client', return_value=self.provider):
            self.assertFalse(another.status()['welcomePending'])

    def test_gemini_greeting_is_fixed_and_cannot_carry_freeform_or_access_gpt(self):
        gemini = SubscriptionChat(self.chat.root, 'gemini')
        self.provider.status.return_value = {'connected': True}
        self.provider.answer.return_value = '시험 응답'
        hello = {'topic': 'connection', 'intent': 'explain'}
        with patch.object(gemini, '_client', return_value=self.provider):
            self.assertEqual(gemini.answer(hello), '시험 응답')
            self.assertIn('Gemini', self.provider.answer.call_args.args[0])
            for request in [{**hello, 'text': '민감한 입력'}, {**hello, 'intent': 'compare'}]:
                with self.assertRaises(LedgerError):
                    gemini.answer(request)
            self.provider.answer.assert_called_once()
        with self.assertRaises(LedgerError):
            self.chat.answer(hello)

    def test_queued_lock_serializes_calls_and_enforces_max_waiters(self):
        queued = SubscriptionChat(
            self.chat.root,
            'gemini',
            model='gemini-4-hydrogen',
            lock_timeout=3.0,
            max_waiters=1,
        )
        self.assertEqual(queued.model, 'gemini-4-hydrogen')
        started, release = threading.Event(), threading.Event()
        provider = Mock()
        provider.status.return_value = {'connected': True, 'plan': 'Google AI Pro'}
        order = []

        def slow_call(instructions, prompt, history=None):
            order.append(prompt)
            if prompt == 'first':
                started.set()
                self.assertTrue(release.wait(3))
            return '{"answer": "완료:' + prompt + '", "action": null}'

        provider.answer_with_instructions.side_effect = slow_call
        with patch.object(queued, '_client', return_value=provider):
            res1, res2 = [], []
            t1 = threading.Thread(
                target=lambda: res1.append(queued.answer_agent({'prompt': 'first', 'confirm_external': True})),
            )
            t1.start()
            self.assertTrue(started.wait(2))
            t2 = threading.Thread(
                target=lambda: res2.append(queued.generate_structured('inst', 'second')),
            )
            t2.start()
            # Wait until t2 is queued as the 1 waiting slot
            deadline = threading.Event()
            while queued._waiters < 1:
                deadline.wait(0.01)
            with self.assertRaises(LedgerError) as busy_err:
                queued.answer_agent({'prompt': 'third', 'confirm_external': True})
            self.assertEqual(busy_err.exception.status, 429)
            release.set()
            t1.join(3)
            t2.join(3)
        self.assertEqual(order, ['first', 'second'])
        self.assertEqual(res1[0]['answer'], '완료:first')
        self.assertEqual(res2[0], '{"answer": "완료:second", "action": null}')
