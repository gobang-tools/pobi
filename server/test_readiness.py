import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import readiness  # noqa: E402


class _FakeSub:
    def __init__(self, payload=None, raises=False):
        self._payload = payload or {'connected': False}
        self._raises = raises

    def status(self):
        if self._raises:
            raise RuntimeError('probe failed')
        return self._payload


class ReadinessTests(unittest.TestCase):
    def test_collect_readiness_handles_all_9_items_and_never_leaks_secrets(self):
        secret_tago = 'SECRET-TAGO-VALUE-999'
        secret_heyyumi = 'SECRET-HEYYUMI-VALUE-888'
        secret_dacon = 'SECRET-DACON-VALUE-777'
        secret_serial = 'SERIAL-SECRET-123'
        with tempfile.TemporaryDirectory() as tmp:
            items = readiness.collect_readiness(
                Path(tmp),
                chat=_FakeSub({'connected': False}),
                gemini=_FakeSub({'connected': True, 'plan': 'Google AI Ultra'}),
                openclaw=_FakeSub({'connected': True, 'installed': True, 'agent': 'main'}),
                env={
                    'POBI_TAGO_SERVICE_KEY': secret_tago,
                    'HEYYUMI_API_KEY': secret_heyyumi,
                    'POBI_ANDROID_SERIAL': secret_serial,
                },
                openclaw_probe=lambda port: port == '18789',
                adb_probe=lambda: [secret_serial],
                dacon_token_fn=lambda: secret_dacon,
            )

        self.assertEqual(len(items), 11)
        by_id = {item['id']: item for item in items}
        self.assertTrue(by_id['gemini']['ready'])
        self.assertIn('Google AI Ultra', by_id['gemini']['note'])
        self.assertFalse(by_id['chatgpt']['ready'])
        self.assertTrue(by_id['tago_rail']['ready'])
        self.assertTrue(by_id['heyyumi_dining']['ready'])
        self.assertTrue(by_id['openclaw_agent']['ready'])
        self.assertTrue(by_id['openclaw_web']['ready'])
        self.assertTrue(by_id['android_usb']['ready'])
        self.assertIn('pobi_chrome', by_id)
        self.assertFalse(by_id['repurchase_owner']['ready'])
        self.assertEqual(by_id['repurchase_owner']['category'], 'manual_boundary')

        serialized = repr(items)
        for secret in (secret_tago, secret_heyyumi, secret_dacon, secret_serial):
            self.assertNotIn(secret, serialized)

    def test_collect_readiness_fails_closed_when_probes_raise_or_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {}, clear=True):
                items = readiness.collect_readiness(
                    Path(tmp),
                    chat=_FakeSub(raises=True),
                    gemini=_FakeSub(raises=True),
                    openclaw=_FakeSub(raises=True),
                    env={},
                    openclaw_probe=lambda _: False,
                    adb_probe=lambda: [],
                    dacon_token_fn=lambda: (_ for _ in ()).throw(RuntimeError('locked')),
                )
        by_id = {item['id']: item for item in items}
        self.assertFalse(by_id['gemini']['ready'])
        self.assertFalse(by_id['chatgpt']['ready'])
        self.assertTrue(by_id['tago_rail']['ready'])
        self.assertIn('코레일+', by_id['tago_rail']['note'])
        self.assertFalse(by_id['heyyumi_dining']['ready'])
        self.assertFalse(by_id['dacon_submit']['ready'])
        self.assertFalse(by_id['openclaw_agent']['ready'])
        self.assertFalse(by_id['openclaw_web']['ready'])
        self.assertFalse(by_id['android_usb']['ready'])


if __name__ == '__main__':
    unittest.main()
