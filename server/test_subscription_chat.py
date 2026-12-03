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
