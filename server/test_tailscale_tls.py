from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import plistlib
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import tailscale_tls as tt  # noqa: E402


def _write_self_signed(cert_path: Path, key_path: Path, cn: str = 'mac-studio.tail12345.ts.net'):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )


class TailscaleTlsTests(unittest.TestCase):
    def test_find_tailscale_cli_checks_candidates_and_which_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_app = Path(tmp) / 'Tailscale'
            fake_app.write_text('#!/bin/sh\n')
            fake_app.chmod(0o755)
            found = tt.find_tailscale_cli(
                which=lambda _: None,
                candidates=(str(Path(tmp) / 'missing'), str(fake_app)),
            )
            self.assertEqual(found, fake_app)

            fallback_bin = Path(tmp) / 'ts'
            fallback_bin.write_text('#!/bin/sh\n')
            fallback_bin.chmod(0o755)
            found_which = tt.find_tailscale_cli(
                which=lambda _: str(fallback_bin),
                candidates=(str(Path(tmp) / 'missing'),),
            )
            self.assertEqual(found_which, fallback_bin)
            self.assertIsNone(tt.find_tailscale_cli(which=lambda _: None, candidates=()))

    def test_parse_tailscale_status_handles_running_and_missing_cert_domains(self):
        ready_json = json.dumps({
            'BackendState': 'Running',
            'TailscaleIPs': ['fd7a:115c:a1e0::1', '192.168.1.5', '100.101.20.30'],
            'Self': {'DNSName': 'mac-studio.tailnet-abc.ts.net.'},
            'CertDomains': ['mac-studio.tailnet-abc.ts.net.'],
        })
        parsed = tt.parse_tailscale_status(ready_json)
        self.assertTrue(parsed['running'])
        self.assertEqual(parsed['ipv4'], '100.101.20.30')
        self.assertEqual(parsed['dns_name'], 'mac-studio.tailnet-abc.ts.net')
        self.assertEqual(parsed['cert_domain'], 'mac-studio.tailnet-abc.ts.net')
        self.assertTrue(parsed['https_ready'])

        no_certs_json = json.dumps({
            'BackendState': 'Stopped',
            'TailscaleIPs': ['100.64.0.9'],
            'Self': {'DNSName': 'mac.tailnet.ts.net.'},
            'CertDomains': [],
        })
        parsed_stopped = tt.parse_tailscale_status(no_certs_json)
        self.assertFalse(parsed_stopped['running'])
        self.assertIsNone(parsed_stopped['cert_domain'])
        self.assertFalse(parsed_stopped['https_ready'])

    def test_patch_program_arguments_replaces_idempotently_and_validates_cgnat(self):
        base = [
            '/usr/bin/python3',
            '/opt/pobi/service.py',
            '--data', '/tmp/data',
            'serve',
            '--port', '18874',
            '--dm-channel', '1000000000000000001',
        ]
        enabled = tt.patch_program_arguments(
            base,
            private_ip='100.88.1.2',
            tls_port=18875,
            cert=Path('/tmp/data/tls/a.crt'),
            key=Path('/tmp/data/tls/a.key'),
        )
        self.assertEqual(
            enabled,
            base + [
                '--private-ip', '100.88.1.2',
                '--tls-port', '18875',
                '--cert', '/tmp/data/tls/a.crt',
                '--key', '/tmp/data/tls/a.key',
            ],
        )

        # Including --flag=value variants should also strip cleanly on update or disable.
        dirty = enabled + ['--tls-port=19999']
        disabled = tt.patch_program_arguments(dirty, private_ip=None, tls_port=None, cert=None, key=None)
        self.assertEqual(disabled, base)

        with self.assertRaises(ValueError):
            tt.patch_program_arguments(
                base,
                private_ip='192.168.45.204',
                tls_port=18875,
                cert=Path('/a.crt'),
                key=Path('/a.key'),
            )

    def test_extract_service_cli_and_validate_cert_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cert = root / 'ok.crt'
            key = root / 'ok.key'
            other_key = root / 'other.key'
            _write_self_signed(cert, key)
            _write_self_signed(root / 'other.crt', other_key)

            tt.validate_cert_pair(cert, key)
            with self.assertRaises(Exception):
                tt.validate_cert_pair(cert, other_key)
            with self.assertRaises(FileNotFoundError):
                tt.validate_cert_pair(root / 'missing.crt', key)

            py, svc, data = tt.extract_service_cli(
                ['/venv/bin/python', '/rel/service.py', '--data', '/data/dir', 'serve'],
                root,
            )
            self.assertEqual((py, svc, data), ('/venv/bin/python', '/rel/service.py', Path('/data/dir')))

    def test_enable_dry_run_enable_and_disable_end_to_end_with_mocked_launchctl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / 'PobiMobile'
            data_dir.mkdir(mode=0o700)
            plist_path = root / 'dev.pobi.mobile.service.plist'
            cli_path = root / 'tailscale'
            cli_path.write_text('#!/bin/sh\n')
            cli_path.chmod(0o755)

            base_args = [
                '/venv/bin/python',
                '/release/service.py',
                '--data', str(data_dir),
                'serve',
                '--port', '18874',
                '--dm-channel', '1000000000000000001',
            ]
            with plist_path.open('wb') as handle:
                plistlib.dump({'Label': 'dev.pobi.mobile.service', 'ProgramArguments': base_args}, handle)

            commands: list[list[str]] = []

            def fake_runner(cmd, **kwargs):
                commands.append(cmd)
                if cmd[1:3] == ['status', '--json']:
                    payload = {
                        'BackendState': 'Running',
                        'TailscaleIPs': ['100.77.66.55'],
                        'Self': {'DNSName': 'mac-studio.tail12345.ts.net.'},
                        'CertDomains': ['mac-studio.tail12345.ts.net'],
                    }
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr='')
                if cmd[1] == 'cert':
                    cert_out = Path(cmd[cmd.index('--cert-file') + 1])
                    key_out = Path(cmd[cmd.index('--key-file') + 1])
                    _write_self_signed(cert_out, key_out)
                    return subprocess.CompletedProcess(cmd, 0, stdout='', stderr='')
                if cmd[:2] == ['launchctl', 'print']:
                    return subprocess.CompletedProcess(cmd, 113, stdout='', stderr='not loaded')
                if cmd[:2] == ['launchctl', 'bootout'] or cmd[:2] == ['launchctl', 'bootstrap']:
                    return subprocess.CompletedProcess(cmd, 0, stdout='', stderr='')
                if cmd[-1] == 'pair-code':
                    return subprocess.CompletedProcess(cmd, 0, stdout='987654\n', stderr='')
                raise AssertionError(f'Unexpected command: {cmd}')

            health_calls = []

            def fake_health(local_port, fqdn=None, tls_port=None, timeout=10.0):
                health_calls.append((local_port, fqdn, tls_port))
                return {'local': {'service': 'pobi-mobile'}}

            original_find = tt.find_tailscale_cli
            tt.find_tailscale_cli = lambda which=None, candidates=(): cli_path
            try:
                dry = tt.enable_tls(
                    plist_path=plist_path,
                    data_dir=data_dir,
                    tls_port=18875,
                    dry_run=True,
                    runner=fake_runner,
                    health_fn=fake_health,
                )
                self.assertTrue(dry['dry_run'])
                self.assertEqual(dry['private_ip'], '100.77.66.55')
                with plist_path.open('rb') as handle:
                    self.assertEqual(plistlib.load(handle)['ProgramArguments'], base_args)

                enabled = tt.enable_tls(
                    plist_path=plist_path,
                    data_dir=data_dir,
                    tls_port=18875,
                    issue_pair_code=True,
                    runner=fake_runner,
                    health_fn=fake_health,
                )
            finally:
                tt.find_tailscale_cli = original_find

            self.assertEqual(enabled['https_origin'], 'https://mac-studio.tail12345.ts.net:18875')
            self.assertEqual(enabled['pair_code'], '987654')
            self.assertTrue(Path(enabled['backup_path']).is_file())
            self.assertEqual(stat.S_IMODE((data_dir / 'tls').stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(Path(enabled['key_path']).stat().st_mode), 0o600)
            self.assertEqual(health_calls[-1], (18874, 'mac-studio.tail12345.ts.net', 18875))

            info = tt.inspect_plist_tls(plist_path)
            self.assertTrue(info['enabled'])
            self.assertEqual(info['private_ip'], '100.77.66.55')
            self.assertEqual(info['tls_port'], 18875)

            disabled = tt.disable_tls(
                plist_path=plist_path,
                data_dir=data_dir,
                runner=fake_runner,
                health_fn=fake_health,
            )
            self.assertTrue(Path(disabled['backup_path']).is_file())
            self.assertFalse(tt.inspect_plist_tls(plist_path)['enabled'])
            self.assertEqual(health_calls[-1], (18874, None, None))

    def test_collect_status_reports_timeout_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli_path = root / 'tailscale'
            cli_path.write_text('#!/bin/sh\n')
            cli_path.chmod(0o755)
            plist_path = root / 'missing.plist'

            original_find = tt.find_tailscale_cli
            tt.find_tailscale_cli = lambda which=None, candidates=(): cli_path
            try:
                def raise_timeout(cmd, **kwargs):
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=8)

                report = tt._collect_status(plist_path, runner=raise_timeout)
            finally:
                tt.find_tailscale_cli = original_find

            self.assertFalse(report['ready_for_enable'])
            self.assertIn('시간 초과', report['missing'][0])

    @unittest.skipUnless(sys.platform == 'darwin' and Path('/etc/ssl/cert.pem').is_file(), 'macOS system roots required')
    def test_direct_tls_context_retains_system_roots_with_proxy_ssl_cert_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cert = root / 'proxy.pem'
            key = root / 'proxy.key'
            _write_self_signed(cert, key, cn='local-proxy')
            with mock.patch.dict(os.environ, {'SSL_CERT_FILE': str(cert)}):
                stats = tt._direct_tls_context().cert_store_stats()
            self.assertGreater(stats['x509_ca'], 1)

    def test_resolve_default_plist_falls_back_to_pobi_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            preferred = root / 'dev.pobi.mobile.service.plist'
            fallback = root / 'dev.pobi.service.plist'
            self.assertEqual(tt.resolve_default_plist(preferred, fallback), preferred)
            fallback.write_text('<plist/>')
            self.assertEqual(tt.resolve_default_plist(preferred, fallback), fallback)
            preferred.write_text('<plist/>')
            self.assertEqual(tt.resolve_default_plist(preferred, fallback), preferred)

    def test_inspect_cert_expiry_and_pair_bundle_and_renew_and_doctor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / 'PobiMobile'
            data_dir.mkdir(mode=0o700)
            plist_path = root / 'dev.pobi.service.plist'
            cli_path = root / 'tailscale'
            cli_path.write_text('#!/bin/sh\n')
            cli_path.chmod(0o755)

            cert = root / 'cert.pem'
            key = root / 'key.pem'
            _write_self_signed(cert, key, cn='mac-studio.tail12345.ts.net')
            now = datetime.now(timezone.utc)
            fresh = tt.inspect_cert_expiry(cert, now=now, warn_days=14)
            self.assertTrue(fresh['exists'])
            self.assertFalse(fresh['expired'])
            self.assertFalse(fresh['expiring_soon'])
            self.assertGreaterEqual(fresh['days_remaining'], 29)

            soon = tt.inspect_cert_expiry(cert, now=now + timedelta(days=20), warn_days=14)
            self.assertTrue(soon['expiring_soon'])
            self.assertFalse(soon['expired'])

            expired = tt.inspect_cert_expiry(cert, now=now + timedelta(days=35), warn_days=14)
            self.assertTrue(expired['expired'])

            base_args = [
                '/venv/bin/python',
                '/release/service.py',
                '--data', str(data_dir),
                'serve',
                '--port', '18874',
            ]
            with plist_path.open('wb') as handle:
                plistlib.dump({'Label': 'dev.pobi.service', 'ProgramArguments': base_args}, handle)

            def fake_runner(cmd, **kwargs):
                if cmd[1:3] == ['status', '--json']:
                    payload = {
                        'BackendState': 'Running',
                        'TailscaleIPs': ['100.77.66.55'],
                        'Self': {'DNSName': 'mac-studio.tail12345.ts.net.'},
                        'CertDomains': ['mac-studio.tail12345.ts.net'],
                    }
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr='')
                if cmd[1] == 'cert':
                    cert_out = Path(cmd[cmd.index('--cert-file') + 1])
                    key_out = Path(cmd[cmd.index('--key-file') + 1])
                    _write_self_signed(cert_out, key_out)
                    return subprocess.CompletedProcess(cmd, 0, stdout='', stderr='')
                if cmd[:2] == ['launchctl', 'print']:
                    return subprocess.CompletedProcess(cmd, 113, stdout='', stderr='not loaded')
                if cmd[:2] == ['launchctl', 'bootout'] or cmd[:2] == ['launchctl', 'bootstrap']:
                    return subprocess.CompletedProcess(cmd, 0, stdout='', stderr='')
                if cmd[-1] == 'pair-code':
                    return subprocess.CompletedProcess(cmd, 0, stdout='abcDEF1234567890ghijKL\n', stderr='')
                raise AssertionError(f'Unexpected command: {cmd}')

            def fake_health(local_port, fqdn=None, tls_port=None, timeout=10.0):
                return {'local': {'service': 'pobi-mobile'}, 'https': {'service': 'pobi-mobile'}}

            original_find = tt.find_tailscale_cli
            tt.find_tailscale_cli = lambda which=None, candidates=(): cli_path
            try:
                enabled = tt.enable_tls(
                    plist_path=plist_path,
                    data_dir=data_dir,
                    tls_port=18875,
                    issue_pair_code=True,
                    runner=fake_runner,
                    health_fn=fake_health,
                )
                self.assertEqual(
                    enabled['pair_bundle'],
                    'https://mac-studio.tail12345.ts.net:18875|abcDEF1234567890ghijKL|내 휴대폰',
                )
                renewed = tt.renew_tls(
                    plist_path=plist_path,
                    data_dir=data_dir,
                    runner=fake_runner,
                    health_fn=fake_health,
                )
                self.assertGreaterEqual(renewed['cert_expiry']['days_remaining'], 29)
                doc_ok = tt.run_doctor(plist_path=plist_path, runner=fake_runner, health_fn=fake_health)
                self.assertTrue(doc_ok['healthy'])
                doc_fail = tt.run_doctor(
                    plist_path=plist_path,
                    runner=fake_runner,
                    health_fn=lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('offline')),
                )
                self.assertFalse(doc_fail['healthy'])
                self.assertIn('offline', doc_fail['health_error'])
            finally:
                tt.find_tailscale_cli = original_find


if __name__ == '__main__':
    unittest.main()
