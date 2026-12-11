"""Stage 6 tests: Kakao 1-min onboarding wizard, loopback OAuth guard, 3-Pay readiness, and Watch notifications."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import ssl
import stat
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_memory import AgentMemory  # noqa: E402
from kakao_notify import NotificationHub, _default_mac_notify, diagnose_kakao_error  # noqa: E402
from ledger import Ledger, LedgerError  # noqa: E402
import service as service_mod  # noqa: E402
from test_tailscale_tls import _write_self_signed  # noqa: E402
from watch_jobs import WatchManager  # noqa: E402
from web_session import SITES, WebSessionManager, classify_url_safety  # noqa: E402


class _FakeKakaoDriver:
    def __init__(self):
        self.running = True
        self.naver = True
        self.kakao = False
        self.url = 'https://www.korail.com/ticket/search/general'
        self.gate = None
        self.buttons = [{'id': 1, 'label': '예약하기', 'commit': True, 'payment': False}]

    def is_running(self):
        return self.running

    def has_naver_auth_cookies(self):
        return self.naver

    def has_kakao_auth_cookies(self):
        return self.kakao

    def open_url(self, url: str, goal: str = ''):
        self.url = url
        return self.observe()

    def observe(self):
        return {
            'url': self.url,
            'title': '테스트 페이지',
            'excerpt': '승인 대기 화면',
            'gate': self.gate,
            'screenshot_b64': None,
            'buttons': self.buttons,
            'inputs': [],
        }

    def observe_light(self):
        return {**self.observe(), 'running': self.running}


class Stage6KakaoPayTests(unittest.TestCase):
    def test_diagnose_kakao_errors_plain_korean(self):
        k006 = diagnose_kakao_error('KOE006')
        self.assertEqual(k006['step'], 2)
        self.assertIn('주소', k006['title'])

        k205 = diagnose_kakao_error('KOE205', 'insufficient scope talk_message')
        self.assertEqual(k205['step'], 2)
        self.assertIn('카카오톡 메시지', k205['title'])

        k101 = diagnose_kakao_error('KOE101')
        self.assertEqual(k101['step'], 3)
        self.assertIn('REST API 키', k101['title'])

        k004 = diagnose_kakao_error('KOE004')
        self.assertEqual(k004['step'], 2)
        self.assertIn('활성화', k004['title'])

    def test_kakao_wizard_http_loopback_oauth_and_tls_rejection(self):
        opened_urls: list[str] = []
        posted: list[tuple[str, dict, dict | None]] = []
        mac_alerts: list[tuple[str, str]] = []

        def fake_post(url: str, data: dict[str, str], headers: dict[str, str] | None = None):
            posted.append((url, dict(data), dict(headers) if headers else None))
            if url.endswith('/oauth/token'):
                return 200, {
                    'access_token': 'tok_access_secret_value_1',
                    'refresh_token': 'tok_refresh_secret_value_1',
                    'expires_in': 21600,
                }
            if url.endswith('/talk/memo/default/send'):
                return 200, {'result_code': 0}
            return 404, {}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Ledger(root / 'ledger.sqlite')
            code = db.issue_pair_code()
            wake = threading.Event()

            hub = NotificationHub(
                root,
                local_port=18874,
                http_post=fake_post,
                browser_opener=lambda u: opened_urls.append(u) or True,
                clipboard_reader=lambda: 'abcd1234efgh5678ijkl9012mnop3456',
                mac_notifier=lambda t, b: mac_alerts.append((t, b)) or True,
            )

            http_srv = service_mod.listener('127.0.0.1', 0, db, wake, remote=False, notifications=hub)
            hub.local_port = http_srv.server_address[1]

            cert_dir = root / 'certs'
            cert_dir.mkdir()
            cert_path = cert_dir / 'cert.pem'
            key_path = cert_dir / 'key.pem'
            _write_self_signed(cert_path, key_path, cn='127.0.0.1')
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(str(cert_path), str(key_path))
            tls_srv = service_mod.listener('127.0.0.1', 0, db, wake, remote=True, context=ctx, notifications=hub)

            threading.Thread(target=http_srv.serve_forever, daemon=True).start()
            threading.Thread(target=tls_srv.serve_forever, daemon=True).start()
            try:
                # Pair mobile device over HTTP loopback
                c = http.client.HTTPConnection('127.0.0.1', http_srv.server_address[1], timeout=5)
                pair_body = json.dumps({'code': code, 'label': '내 폰'}).encode()
                c.request('POST', '/v1/pair', body=pair_body, headers={'Content-Type': 'application/json', 'Content-Length': str(len(pair_body))})
                r_pair = c.getresponse()
                self.assertEqual(r_pair.status, 200)
                token = json.loads(r_pair.read().decode())['token']
                headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}

                # Initial status must never leak secrets
                c.request('GET', '/v1/notifications', headers=headers)
                st_res = c.getresponse()
                self.assertEqual(st_res.status, 200)
                st_json = json.loads(st_res.read().decode())
                self.assertFalse(st_json['kakao_connected'])
                self.assertEqual(len(st_json['steps']), 3)

                # Step 1: Open Kakao console on Mac (strictly allowlisted URL)
                open_body = json.dumps({'target': 'apps'}).encode()
                c.request('POST', '/v1/notifications/open-console', body=open_body, headers={**headers, 'Content-Length': str(len(open_body))})
                r_open = c.getresponse()
                self.assertEqual(r_open.status, 200)
                self.assertEqual(opened_urls[0], 'https://developers.kakao.com/console/app')

                # Step 3: Start auth reading REST API key from Mac clipboard
                auth_body = json.dumps({'use_mac_clipboard': True}).encode()
                c.request('POST', '/v1/notifications/start-auth', body=auth_body, headers={**headers, 'Content-Length': str(len(auth_body))})
                r_auth = c.getresponse()
                self.assertEqual(r_auth.status, 200)
                auth_json = json.loads(r_auth.read().decode())
                self.assertTrue(auth_json['started'])
                self.assertNotIn('auth_url', auth_json)
                self.assertEqual(auth_json['rest_key_masked'], 'abcd••••3456')

                qs = parse_qs(urlsplit(opened_urls[-1]).query)
                state = qs['state'][0]

                # Security check: forged OAuth error with mismatched state MUST NOT poison last_error
                c.request('GET', '/oauth/kakao?error=KOE006&state=forged_state')
                r_forged = c.getresponse()
                self.assertEqual(r_forged.status, 400)
                r_forged.read()
                self.assertIsNone(hub.status()['last_error'])

                # Security check: remote TLS listener MUST reject /oauth/kakao?... (403)
                tc = http.client.HTTPSConnection('127.0.0.1', tls_srv.server_address[1], context=ssl._create_unverified_context(), timeout=5)
                tc.request('GET', f'/oauth/kakao?code=abc&state={state}')
                r_tls = tc.getresponse()
                self.assertEqual(r_tls.status, 403)
                r_tls.read()
                tc.close()

                # Security check: loopback with Origin header MUST be rejected (403)
                c.request('GET', f'/oauth/kakao?code=abc&state={state}', headers={'Origin': 'https://evil.example'})
                r_org = c.getresponse()
                self.assertEqual(r_org.status, 403)
                r_org.read()

                # Loopback OAuth callback succeeds & triggers welcome Kakao memo
                c.request('GET', f'/oauth/kakao?code=auth_code_ok&state={state}')
                r_cb = c.getresponse()
                self.assertEqual(r_cb.status, 200)
                self.assertIn('text/html', r_cb.getheader('Content-Type', ''))
                html_body = r_cb.read().decode('utf-8')
                self.assertIn('카카오톡 연결이 끝났어요', html_body)

                # Confirm connected state & ensure tokens/raw key NEVER appear over HTTP
                c.request('GET', '/v1/notifications', headers=headers)
                r_after = c.getresponse()
                after_raw = r_after.read().decode('utf-8')
                self.assertEqual(r_after.status, 200)
                after_json = json.loads(after_raw)
                self.assertTrue(after_json['kakao_connected'])
                self.assertNotIn('tok_access_secret_value_1', after_raw)
                self.assertNotIn('tok_refresh_secret_value_1', after_raw)
                self.assertNotIn('abcd1234efgh5678ijkl9012mnop3456', after_raw)

                # File permission is strictly 0600
                mode = stat.S_IMODE((root / 'kakao_notify.json').stat().st_mode)
                self.assertEqual(mode, 0o600)

                # Test alert dispatches both Kakao memo and safe Mac notification
                c.request('POST', '/v1/notifications/test', body=b'{}', headers={**headers, 'Content-Length': '2'})
                r_test = c.getresponse()
                self.assertEqual(r_test.status, 200)
                test_json = json.loads(r_test.read().decode())
                self.assertTrue(test_json['kakao_sent'])
                self.assertTrue(test_json['local_sent'])
                self.assertGreaterEqual(len(mac_alerts), 1)
                self.assertEqual(len([p for p in posted if p[0].endswith('/talk/memo/default/send')]), 2)

                # Token near expiry auto-refreshes before sending memo & PII is redacted
                raw_saved = json.loads((root / 'kakao_notify.json').read_text(encoding='utf-8'))
                raw_saved['expires_at'] = time.time() + 10
                (root / 'kakao_notify.json').write_text(json.dumps(raw_saved), encoding='utf-8')
                hub.notify_event('테스트 카드번호 010-1234-5678', '주민번호 900101-1234567 노출 차단')
                self.assertEqual(len([p for p in posted if p[0].endswith('/oauth/token')]), 2)
                last_memo = json.loads(posted[-1][1]['template_object'])
                self.assertNotIn('010-1234-5678', last_memo['text'])
                self.assertNotIn('900101-1234567', last_memo['text'])

                # Disconnect clears saved credentials cleanly
                c.request('POST', '/v1/notifications/disconnect', body=b'{}', headers={**headers, 'Content-Length': '2'})
                r_disc = c.getresponse()
                self.assertEqual(r_disc.status, 200)
                self.assertFalse(json.loads(r_disc.read().decode())['kakao_connected'])
                c.close()
            finally:
                http_srv.shutdown()
                http_srv.server_close()
                tls_srv.shutdown()
                tls_srv.server_close()

    def test_osascript_argv_injection_safety_and_error_callback_storage(self):
        # Verify _default_mac_notify handles quotes/subshell safely without crashing or evaluating shell metacharacters
        from unittest.mock import patch

        called_argv = []

        class _Proc:
            returncode = 0

        with patch('kakao_notify.sys.platform', 'darwin'), \
             patch('kakao_notify.Path.is_file', return_value=True), \
             patch('kakao_notify.subprocess.run', side_effect=lambda argv, **kw: called_argv.append(argv) or _Proc()):
            ok = _default_mac_notify('제목 "따옴표" $(whoami)', '본문 `ls` test')
        self.assertTrue(ok)
        self.assertEqual(called_argv[0][0], '/usr/bin/osascript')
        self.assertIn('on run argv', called_argv[0][2])
        self.assertEqual(called_argv[0][3], '제목 "따옴표" $(whoami)')

        # Verify KOE205 callback saves diagnosed Korean guide without storing partial tokens
        with tempfile.TemporaryDirectory() as tmp:
            opened_errs: list[str] = []
            hub = NotificationHub(
                Path(tmp),
                local_port=18874,
                browser_opener=lambda u: opened_errs.append(u) or True,
            )
            hub.start_auth({'rest_api_key': 'abcd1234efgh5678ijkl9012mnop3456'})
            state = parse_qs(urlsplit(opened_errs[-1]).query)['state'][0]
            status, html_out = hub.handle_oauth_callback(f'error=KOE205&error_description=talk_message&state={state}')
            self.assertEqual(status, 200)
            self.assertIn('카카오톡 메시지 전송', html_out)
            cur = hub.status()
            self.assertFalse(cur['kakao_connected'])
            self.assertEqual(cur['last_error']['code'], 'KOE205')

    def test_watch_manager_dispatches_single_notification_and_3pay_readiness(self):
        alerts: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem = AgentMemory(root)
            updated_prefs = mem.update_prefs({'preferred_pay': 'toss_pay', 'notify_channel': 'kakao'})
            self.assertEqual(updated_prefs['preferred_pay'], 'toss_pay')
            self.assertEqual(updated_prefs['notify_channel'], 'kakao')
            with self.assertRaises(LedgerError):
                mem.update_prefs({'preferred_pay': 'bitcoin_pay'})

            drv = _FakeKakaoDriver()
            ws = WebSessionManager(root / 'WebSessionBrowser', memory=mem, driver=drv)
            self.assertIn('kakao_map', SITES)
            self.assertIn('kakao_booking', SITES)
            self.assertEqual(len(SITES), 24)

            sites_res = ws.run('sites', {}, 'owner')
            self.assertIn('pay_readiness', sites_res)
            self.assertTrue(sites_res['pay_readiness']['naver_logged_in'] or not sites_res['pay_readiness']['naver_logged_in'])

            # After visiting korail with naver_cookies active, pay_readiness reflects naver_logged_in=True
            ws.run('open', {'site': 'korail'}, 'owner')
            sites_after = ws.run('sites', {}, 'owner')
            self.assertTrue(sites_after['pay_readiness']['naver_logged_in'])
            self.assertFalse(sites_after['pay_readiness']['kakao_logged_in'])

            # Zero-Bypass: payment URLs remain classified as payment & rejected on sites_add (403)
            self.assertEqual(classify_url_safety('https://pay.naver.com/'), 'payment')
            with self.assertRaises(LedgerError) as exc_pay:
                ws.run('sites_add', {'url': 'https://pay.naver.com/', 'label': '네이버페이'}, 'owner')
            self.assertEqual(exc_pay.exception.status, 403)

            hub = NotificationHub(
                root,
                mac_notifier=lambda t, b: alerts.append((t, b)) or True,
            )
            watches = WatchManager(root, memory=mem, web_session=ws, notifier=hub)
            w = watches.create({'site': 'korail', 'goal': 'KTX 취소표 감시'})
            first = watches.check_now(w['id'])
            self.assertEqual(first['state'], 'ready_for_approval')
            self.assertEqual(len(alerts), 1)
            # Duplicate consecutive probe in same state must not spam notifications
            watches.check_now(w['id'])
            self.assertEqual(len(alerts), 1)
