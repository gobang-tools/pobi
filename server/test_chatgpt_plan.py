"""Offline SIWC contract tests. Browser, Keychain and all OpenAI endpoints are replaced."""
import hashlib
import http.client
import json
import ssl
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit

import chatgpt_plan as plan
import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa


class PlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.jwk = {**jwt.algorithms.RSAAlgorithm.to_jwk(cls.signer.public_key(), as_dict=True),
                   'kid': 'mock-key', 'use': 'sig', 'alg': 'RS256'}

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.client = plan.PlanClient(self.root)
        self.key = Fernet(Fernet.generate_key())
        self.key_access = self.enterContext(patch.object(plan, '_mac_key', return_value=self.key))
        self.docs = self.enterContext(patch.object(plan, '_json_request', side_effect=self.provider))
        self.requests = self.enterContext(patch.object(plan, '_request', side_effect=AssertionError('unexpected network')))
        self.browser = self.enterContext(patch.object(plan.webbrowser, 'get')).return_value
        self.browser.open.side_effect = self.open_browser
        self.params = None
        self.extra_callback = {}
        self.scope = plan.SCOPES
        self.subject = 'sample-owner'
        self.access = 'fictional-test-access'
        self.refresh = 'fictional-test-refresh'
        self.callback_statuses = []
        self.callbacks = []
        self.trial_errors = []

    def open_browser(self, url):
        parsed = urlsplit(url)
        self.assertEqual(parsed._replace(query='').geturl(), plan.AUTHORIZE)
        values = parse_qs(parsed.query)
        self.params = {key: value[0] for key, value in values.items()}
        callback = urlsplit(self.params['redirect_uri'])
        self.assertEqual((callback.hostname, callback.path), ('127.0.0.1', '/auth/callback'))
        state = self.params['state']
        args = {'state': state, 'code': 'sample-code'}
        if self.params['client_id'] == plan.DYNAMIC_CLIENT:
            args['client_id'] = 'oaiapp_example_pobi'
        args.update(self.extra_callback)

        def visit():
            try:
                for query in [{'state': 'unrelated'}, args]:
                    conn = http.client.HTTPConnection('127.0.0.1', callback.port, timeout=5)
                    conn.request('GET', callback.path + '?' + urlencode(query))
                    reply = conn.getresponse()
                    self.callback_statuses.append(reply.status)
                    reply.read()
                    conn.close()
            except (http.client.HTTPException, OSError) as exc:
                self.trial_errors.append(exc)

        thread = threading.Thread(target=visit, daemon=True)
        self.callbacks.append(thread)
        thread.start()
        return True

    def tearDown(self):
        for cb in self.callbacks:
            cb.join(5)
            self.assertFalse(cb.is_alive())
        self.assertEqual(self.trial_errors, [])

    def identity(self, **overrides):
        now = int(time.time())
        claims = {'iss': plan.ISSUER, 'aud': 'oaiapp_example_pobi', 'sub': self.subject,
                  'exp': now + 600, 'iat': now, 'nonce': self.params['nonce'] if self.params else 'sample-nonce'}
        return jwt.encode({**claims, **overrides}, self.signer, algorithm='RS256', headers={'kid': 'mock-key'})

    def provider(self, url, **kwargs):
        if url == plan.JWKS:
            return {'keys': [self.jwk]}
        if url == plan.API + '/models':
            self.assertEqual(kwargs['bearer'], self.access)
            return {'models': [{'slug': 'hidden', 'visibility': 'hide'},
                               {'slug': 'account-selected-model', 'visibility': 'list'}]}
        if url == plan.ISSUER + '/.well-known/openid-configuration':
            return {'issuer': plan.ISSUER, 'revocation_endpoint': plan.ISSUER + '/api/accounts/oauth/revoke'}
        self.assertEqual(url, plan.TOKEN)
        form = kwargs['form']
        self.assertEqual(form['client_id'], 'oaiapp_example_pobi')
        self.assertEqual(form['resource'], plan.API)
        result = {'access_token': self.access, 'refresh_token': self.refresh, 'token_type': 'Bearer', 'expires_in': 3600}
        if form['grant_type'] == 'authorization_code':
            challenge = plan.base64.urlsafe_b64encode(hashlib.sha256(form['code_verifier'].encode()).digest()).decode().rstrip('=')
            self.assertEqual((challenge, self.params['code_challenge_method']), (self.params['code_challenge'], 'S256'))
            self.assertEqual(form['redirect_uri'], self.params['redirect_uri'])
            self.assertEqual(form['code'], 'sample-code')
            result.update(id_token=self.identity(), scope=self.scope)
        else:
            self.assertEqual(form['grant_type'], 'refresh_token')
            self.assertNotIn('scope', form)
        return result

    def expired(self):
        with self.client._lock():
            host = self.client._host()
            record = self.client._read(host)
            self.client._write(host, {**record, 'expires_at': 0})

    def response(self, *events):
        raw = b''.join(b'data: ' + json.dumps(event).encode() + b'\n\n' for event in events)
        self.requests.side_effect = lambda *a, **kw: BytesIO(raw)

    def test_disconnected_status_and_answer_never_open_keychain_browser_or_provider(self):
        self.assertEqual(self.client.status(), {'connected': False})
        with self.assertRaises(plan.PlanError) as err:
            self.client.answer('공개 질문', '공식 근거')
        self.assertEqual(err.exception.status, 401)
        self.key_access.assert_not_called()
        self.browser.open.assert_not_called()
        self.docs.assert_not_called()
        self.requests.assert_not_called()

    def test_real_signed_local_callback_restart_and_complete_stream(self):
        self.assertEqual(self.client.connect(), {'connected': True})
        self.assertEqual(self.params['agent_name_hint'], 'Pobi')
        self.assertEqual(self.params['scope'], plan.SCOPES)
        client = plan.PlanClient(self.root)
        self.assertEqual(client.status(), {'connected': True})
        self.response({'type': 'response.output_text.delta', 'delta': '공식 안내'},
                      {'type': 'response.completed'})
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'irrelevant'}):
            self.assertEqual(client.answer('공개 질문', '공식 근거'), '공식 안내')
        url = self.requests.call_args.args[0]
        req = self.requests.call_args.kwargs
        self.assertEqual(url, plan.API + '/responses')
        self.assertEqual(req['bearer'], self.access)
        payload = req['payload']
        self.assertEqual(set(payload), {'model', 'stream', 'store', 'instructions', 'input'})
        self.assertEqual((payload['model'], payload['stream'], payload['store']), ('account-selected-model', True, False))
        self.assertEqual(json.loads(payload['input'][0]['content']), {'질문': '공개 질문', '공식 자료': '공식 근거'})
        self.assertEqual(self.callback_statuses, [400, 200])
        for path in client.directory.iterdir():
            raw = path.read_bytes()
            self.assertNotIn(self.refresh.encode(), raw)
            self.assertNotIn(self.access.encode(), raw)
            self.assertNotIn(self.subject.encode(), raw)
            self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_signout_revokes_then_reuses_saved_registration_and_host(self):
        self.client.connect()
        host = self.params['ext_agent_host_id']
        @contextmanager
        def revoke(url, **kwargs):
            self.assertEqual(url, plan.ISSUER + '/api/accounts/oauth/revoke')
            self.assertEqual(kwargs['form'], {'token': self.refresh, 'token_type_hint': 'refresh_token',
                                            'client_id': 'oaiapp_example_pobi'})
            yield type('OK', (), {'status': 200})()
        self.requests.side_effect = revoke
        self.assertEqual(self.client.disconnect(), {'connected': False, 'revocationConfirmed': True})
        self.assertEqual(self.client.status(), {'connected': False})
        self.client.connect()
        self.assertEqual(self.params['client_id'], 'oaiapp_example_pobi')
        self.assertEqual(self.params['ext_agent_host_id'], host)
        self.assertNotIn('id_token_hint', self.params)
        self.assertNotIn('agent_name_hint', self.params)

    def test_reauth_never_overwrites_with_changed_client_or_subject(self):
        self.client.connect()
        self.subject = 'other-owner'
        with self.assertRaises(plan.PlanError):
            self.client.connect()
        self.subject = 'sample-owner'
        self.extra_callback = {'client_id': 'different_client_id'}
        with self.assertRaises(plan.PlanError):
            self.client.connect()
        self.assertEqual(self.client._read(self.client._host())['subject'], 'sample-owner')
        self.assertEqual(self.client.status(), {'connected': True})

    def test_decline_or_missing_issued_client_never_exchanges_code(self):
        for args in ({'error': 'access_denied'}, {'client_id': ''}, {'client_id': plan.DYNAMIC_CLIENT}):
            with self.subTest(args=args):
                self.extra_callback = args
                with self.assertRaises(plan.PlanError):
                    self.client.connect()
                self.docs.assert_not_called()
                self.assertEqual(self.client.status(), {'connected': False})

    def test_fewer_granted_scopes_keep_owner_registration_for_reconsent(self):
        self.scope = 'openid resource.invoke offline_access'
        with self.assertRaises(plan.PlanError) as err:
            self.client.connect()
        self.assertEqual(err.exception.status, 403)
        with self.assertRaises(plan.PlanError):
            self.client.answer('공개 질문', '공식 근거')
        self.scope = plan.SCOPES
        self.client.connect()
        self.assertEqual(self.params['prompt'], 'consent')
        self.assertEqual(self.params['client_id'], 'oaiapp_example_pobi')
        self.assertIn('id_token_hint', self.params)

    def test_signed_claims_and_jwks_must_verify(self):
        valid = self.identity()
        tampered = jwt.encode({'sub': 'owner'}, self.signer, algorithm='RS256', headers={'kid': 'other'})
        forged = jwt.encode({'sub': 'owner'}, 'fictional' * 5, algorithm='HS256', headers={'kid': 'mock-key'})
        for token in (tampered, forged, 'bad', self.identity(exp=1), self.identity(nonce='another'),
                      self.identity(iss='https://example.test'), self.identity(aud='other'),
                      self.identity(azp='other'), self.identity(sub=''), self.identity(aud=[ 'oaiapp_example_pobi', 'extra'])):
            with self.subTest(token=token[:8]), self.assertRaises(plan.PlanError):
                plan._validated_subject(token, 'oaiapp_example_pobi', 'sample-nonce')
        parts = valid.split('.')
        parts[2] = ('A' if parts[2][0] != 'A' else 'B') + parts[2][1:]
        with self.assertRaises(plan.PlanError):
            plan._validated_subject('.'.join(parts), 'oaiapp_example_pobi', 'sample-nonce')
        for missing in ({}, {'id_token': None}):
            with self.assertRaises(plan.PlanError):
                plan._credential_set(missing, 'oaiapp_example_pobi', 'sample-nonce', {'subject': 'sample-owner'})

    def test_concurrent_refresh_uses_rotated_token_once_and_retains_scope(self):
        self.client.connect()
        self.expired()
        old = self.refresh
        self.refresh, self.access = 'sample-replacement', 'sample-new-access'
        restarted = plan.PlanClient(self.root)
        with ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(pool.map(lambda client: client._access(), [self.client, restarted]))
        self.assertEqual(answers, [self.access] * 2)
        forms = [c.kwargs['form'] for c in self.docs.call_args_list if c.args[0] == plan.TOKEN]
        self.assertEqual([f['refresh_token'] for f in forms if f['grant_type'] == 'refresh_token'], [old])
        record = restarted._read(restarted._host())
        self.assertEqual((record['refresh_token'], record['scope']), (self.refresh, plan.SCOPES))

    def test_disconnected_during_browser_flow_discards_the_callback(self):
        original = plan._authorize
        @contextmanager
        def revoke(*args, **kwargs):
            yield type('OK', (), {'status': 200})()
        self.requests.side_effect = revoke
        def authorize_then_signout(*args):
            creds = original(*args)
            self.client.disconnect()
            return creds
        with patch.object(plan, '_authorize', side_effect=authorize_then_signout), self.assertRaises(plan.PlanError) as err:
            self.client.connect()
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(self.requests.call_args.kwargs['form']['token'], self.refresh)
        self.assertFalse(self.client.status()['connected'])

    def test_refresh_transport_failure_preserves_registration_terminal_failure_clears_tokens(self):
        self.client.connect()
        self.expired()
        self.docs.side_effect = plan._unavailable()
        with self.assertRaises(plan.PlanError):
            self.client._access()
        self.assertTrue(self.client.status()['connected'])
        self.docs.side_effect = plan._provider_error(400, {'error': 'refresh_token_reused'})
        with self.assertRaises(plan.PlanError):
            self.client._access()
        record = self.client._read(self.client._host())
        self.assertNotIn('access_token', record)
        self.assertEqual(record['client_id'], 'oaiapp_example_pobi')

    def test_remote_revoke_failure_still_signs_out_locally(self):
        self.client.connect()
        self.requests.side_effect = plan._unavailable()
        with patch.object(plan.time, 'sleep'):
            self.assertEqual(self.client.disconnect(), {'connected': False, 'revocationConfirmed': False})
        self.assertEqual(self.requests.call_count, 2)
        self.assertFalse(self.client.status()['connected'])

    def test_quota_unavailable_and_incomplete_stream_never_return_partial_answers(self):
        self.client.connect()
        delta = {'type': 'response.output_text.delta', 'delta': '미완성'}
        for events, status in [
                ([delta], 502), ([delta, {'type': 'response.incomplete'}], 502),
                ([{'type': 'response.completed'}], 502),
                ([delta, {'type': 'response.failed', 'response': {'error': {'code': 'subscription_sharing_usage_limit_exceeded'}}}], 429),
                ([delta, {'type': 'error', 'code': 'subscription_sharing_usage_unavailable'}], 503),
                ([{'type': 'response.failed', 'response': {'error': {'code': 'subscription_sharing_user_not_eligible'}}}], 403)]:
            with self.subTest(events=events):
                self.response(*events)
                with self.assertRaises(plan.PlanError) as err:
                    self.client.answer('공개 질문', '공식 근거')
                self.assertEqual(err.exception.status, status)
                self.assertNotIn('미완성', str(err.exception))
        self.assertTrue(self.client.status()['connected'])

    def test_no_visible_model_or_provider_http_error_stops_before_inference(self):
        self.client.connect()
        self.docs.side_effect = None
        self.docs.return_value = {'models': [{'slug': 'hidden', 'visibility': 'hide'}]}
        with self.assertRaises(plan.PlanError) as err:
            self.client.answer('공개 질문', '공식 근거')
        self.assertEqual(err.exception.status, 403)
        self.requests.assert_not_called()
        self.docs.side_effect = plan._provider_error(429, {'error': {'code': 'subscription_sharing_usage_limit_exceeded'}})
        with self.assertRaises(plan.PlanError) as err:
            self.client.answer('공개 질문', '공식 근거')
        self.assertEqual(err.exception.status, 429)
        self.requests.assert_not_called()


    def test_complete_event_can_supply_authoritative_final_output(self):
        self.client.connect()
        final = {'status': 'completed', 'output': [{'type': 'message', 'content': [
            {'type': 'output_text', 'text': '최종 답변'}]}]}
        self.response({'type': 'response.completed', 'response': final})
        self.assertEqual(self.client.answer('공개 질문', '공식 근거'), '최종 답변')

    def test_storage_loss_never_silently_creates_another_host(self):
        self.client.connect()
        host = self.client.directory / 'host'
        host.unlink()
        with self.assertRaises(plan.PlanError) as err:
            self.client.status()
        self.assertEqual(err.exception.status, 503)
        self.assertFalse(host.exists())


class TransportTests(unittest.TestCase):
    def test_uses_direct_bearer_and_never_follows_provider_redirect(self):
        with patch.object(plan, 'build_opener') as opener:
            opener.return_value.open.return_value = BytesIO(b'{"models":[]}')
            self.assertEqual(plan._json_request(plan.API + '/models', bearer='dummy'), {'models': []})
            handler = opener.call_args.args[1]
            self.assertTrue(handler._context.check_hostname)
            self.assertEqual(handler._context.verify_mode, ssl.CERT_REQUIRED)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header('Authorization'), 'Bearer dummy')
            self.assertEqual(request.full_url, plan.API + '/models')
            self.assertIsNone(opener.call_args.args[0].redirect_request(
                request, None, 302, '', {}, 'https://example.test/redirection'))

    def test_transport_and_admission_errors_never_expose_server_detail(self):
        for failure, status in (
                (URLError('private-diagnostic'), 503),
                (HTTPError(plan.API, 503, '', {}, BytesIO(b'{"detail":"private-diagnostic"}')), 503),
                (HTTPError(plan.API, 403, '', {}, BytesIO(b'{"error":{"code":"subscription_sharing_user_not_eligible"}}')), 403),
                (HTTPError(plan.TOKEN, 400, '', {}, BytesIO(b'{"error":"invalid_grant"}')), 401)):
            with self.subTest(status=status), patch.object(plan, 'build_opener') as opener:
                opener.return_value.open.side_effect = failure
                with self.assertRaises(plan.PlanError) as err:
                    plan._json_request(plan.API + '/models')
                self.assertEqual(err.exception.status, status)
                self.assertNotIn('private-diagnostic', str(err.exception))
