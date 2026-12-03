from pathlib import Path
import plistlib
import stat
import sys
import tempfile
import unittest

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import mac_api_setup as mas  # noqa: E402


class MacApiSetupTests(unittest.TestCase):
    def test_validate_secret_rejects_control_or_whitespace_and_dry_run_preserves_plist(self):
        with self.assertRaises(ValueError):
            mas.validate_secret('bad key with space', 'TAGO 키')
        with self.assertRaises(ValueError):
            mas.validate_secret('bad\nkey', 'TAGO 키')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / 'PobiMobile'
            data_dir.mkdir(mode=0o700)
            plist_path = root / 'dev.pobi.mobile.service.plist'
            original_args = [
                '/venv/bin/python',
                '/release/service.py',
                '--data', str(data_dir),
                'serve',
                '--port', '18874',
                '--private-ip', '100.64.0.10',
                '--tls-port', '18875',
                '--cert', str(data_dir / 'tls' / 'mac.crt'),
                '--key', str(data_dir / 'tls' / 'mac.key'),
            ]
            with plist_path.open('wb') as handle:
                plistlib.dump({
                    'Label': 'dev.pobi.mobile.service',
                    'ProgramArguments': original_args,
                    'EnvironmentVariables': {'LANG': 'en_US.UTF-8', 'POBI_ANDROID_SERIAL': 'SERIAL000001'},
                }, handle)

            dry = mas.apply_keys(
                plist_path=plist_path,
                data_dir=data_dir,
                tago_key='TAGO-KEY-123',
                dacon_token='DACON-TOK-456',
                dry_run=True,
            )
            self.assertTrue(dry['dry_run'])
            self.assertEqual(dry['updated_env_keys'], ['POBI_TAGO_SERVICE_KEY'])
            self.assertTrue(dry['keychain_dacon_update'])
            with plist_path.open('rb') as handle:
                loaded_dry = plistlib.load(handle)
                self.assertEqual(list(loaded_dry['EnvironmentVariables'].keys()), ['LANG', 'POBI_ANDROID_SERIAL'])

            reloaded = []
            health_checked = []
            keychain_written = []
            applied = mas.apply_keys(
                plist_path=plist_path,
                data_dir=data_dir,
                tago_key='TAGO-KEY-123',
                heyyumi_key='HEYYUMI-KEY-456',
                dacon_token='DACON-TOK-789',
                keychain_writer=keychain_written.append,
                reload_fn=lambda path, label='': reloaded.append((path, label)),
                health_fn=lambda local_port, fqdn=None, tls_port=None: health_checked.append((local_port, fqdn, tls_port)),
            )
            self.assertFalse(applied['dry_run'])
            self.assertEqual(applied['updated_env_keys'], ['HEYYUMI_API_KEY', 'POBI_TAGO_SERVICE_KEY'])
            self.assertTrue(applied['keychain_dacon_updated'])
            self.assertEqual(keychain_written, ['DACON-TOK-789'])
            self.assertTrue(Path(applied['backup_path']).is_file())
            self.assertEqual(stat.S_IMODE(plist_path.stat().st_mode), 0o600)
            self.assertEqual(reloaded, [(plist_path, 'dev.pobi.mobile.service')])
            self.assertEqual(health_checked, [(18874, 'mac', 18875)])

            with plist_path.open('rb') as handle:
                updated_plist = plistlib.load(handle)
            self.assertEqual(updated_plist['ProgramArguments'], original_args)
            self.assertEqual(updated_plist['EnvironmentVariables']['POBI_ANDROID_SERIAL'], 'SERIAL000001')
            self.assertEqual(updated_plist['EnvironmentVariables']['POBI_TAGO_SERVICE_KEY'], 'TAGO-KEY-123')
            self.assertEqual(updated_plist['EnvironmentVariables']['HEYYUMI_API_KEY'], 'HEYYUMI-KEY-456')


if __name__ == '__main__':
    unittest.main()
