"""Tests for custom HTTPS site validation, DNS SSRF guards, PII numeric-URL exemption, and Watch SSOT."""
import socket
import tempfile
import unittest
from pathlib import Path
import sys

SERVER = Path(__file__).resolve().parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from custom_sites import CustomSiteStore, MAX_CUSTOM_SITES, resolve_site, validate_custom_site_input  # noqa: E402
from ledger import LedgerError  # noqa: E402
from watch_jobs import WatchManager  # noqa: E402
from web_session import BUILTIN_SITES, SITES  # noqa: E402


def _public_dns(host, port, type=socket.SOCK_STREAM):  # noqa: A002
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]


def _private_dns(host, port, type=socket.SOCK_STREAM):  # noqa: A002
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.5', port))]


def _cgnat_dns(host, port, type=socket.SOCK_STREAM):  # noqa: A002
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('100.64.0.10', port))]


class CustomSitesTests(unittest.TestCase):
    def test_22_builtin_presets_present(self):
        self.assertEqual(len(BUILTIN_SITES), 24)
        for key in (
            'srt', 'cgv', 'daisomall', 'oliveyoung', 'musinsa', 'ohouse',
            'yes24_ticket', 'interpark_ticket', 'gov24',
            'naver_shopping', 'naver_search', '11st', 'gmarket',
            'kakao_map', 'kakao_booking',
        ):
            self.assertIn(key, SITES)

    def test_valid_https_and_numeric_product_path_bypass_pii_false_positive(self):
        entry = validate_custom_site_input(
            'https://www.ohou.se/products/123456789012345',
            '오늘의집 특가',
            resolver=_public_dns,
        )
        self.assertTrue(entry['id'].startswith('custom_'))
        self.assertEqual(entry['url'], 'https://www.ohou.se/products/123456789012345')
        self.assertEqual(entry['label'], '오늘의집 특가')

        # PII inside label still rejected.
        with self.assertRaises(LedgerError) as err:
            validate_custom_site_input('ohou.se', '010-1234-5678 집들이', resolver=_public_dns)
        self.assertEqual(err.exception.status, 400)

    def test_rejects_http_banking_login_localhost_and_dns_ssrf(self):
        with self.assertRaises(LedgerError) as http_err:
            validate_custom_site_input('http://ohou.se', resolver=_public_dns)
        self.assertEqual(http_err.exception.status, 400)

        for bad_host in (
            'https://127.0.0.1/',
            'https://localhost/',
            'https://my-mac.ts.net/',
            'https://banking.kakaobank.com/',
            'https://nid.naver.com/',
        ):
            with self.assertRaises(LedgerError) as blocked:
                validate_custom_site_input(bad_host, resolver=_public_dns)
            self.assertEqual(blocked.exception.status, 403, bad_host)

        with self.assertRaises(LedgerError) as priv_dns:
            validate_custom_site_input('https://evil-rebind.example/', resolver=_private_dns)
        self.assertEqual(priv_dns.exception.status, 403)

        with self.assertRaises(LedgerError) as cgnat_dns:
            validate_custom_site_input('https://tailnet.example/', resolver=_cgnat_dns)
        self.assertEqual(cgnat_dns.exception.status, 403)

    def test_store_0600_cap_and_watch_manager_ssot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = CustomSiteStore(root, resolver=_public_dns)
            added = store.add_site({'url': 'ohou.se', 'label': '오늘의집'})
            self.assertEqual((root / 'custom_sites.json').stat().st_mode & 0o777, 0o600)
            self.assertIsNotNone(resolve_site(added['id'], SITES, store))

            # B2: WatchManager resolves custom sites cleanly for watches.
            watches = WatchManager(root, custom_sites=store)
            w = watches.create({'site': added['id'], 'goal': '집들이 무드등 재입고 감시'}, 'dev-1')
            self.assertEqual(w['site'], added['id'])
            self.assertEqual(w['title'], '오늘의집')

            # Enforce 24 custom site cap.
            for idx in range(MAX_CUSTOM_SITES - 1):
                store.add_site({'url': f'https://shop{idx}.example.com', 'label': f'상점{idx}'})
            with self.assertRaises(LedgerError) as cap_err:
                store.add_site({'url': 'https://overflow.example.com', 'label': '초과'})
            self.assertEqual(cap_err.exception.status, 400)

            deleted = store.delete_site(added['id'])
            self.assertTrue(deleted['deleted'])


if __name__ == '__main__':
    unittest.main()
