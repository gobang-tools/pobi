"""Kakao PlayMCP connection: one-time-token exchange, 401 refresh-and-retry, template, and token privacy."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest

from ledger import LedgerError
import mcp_bridge as mb

OTT = 'ott-ABC123xyz789'
ACCESS1 = 'acc1-' + 'a' * 1500  # longer than the 512-char cap used for pasted static tokens
ACCESS2 = 'acc2-' + 'b' * 1500
REFRESH1 = 'ref1-secret-000111'
REFRESH2 = 'ref2-secret-000222'
PLAYMCP_URL = 'https://playmcp.kakao.com/mcp'


def _resolver(host, port, **kwargs):
    return [(2, 1, 6, '', ('93.184.216.34', 443))]


class _FakeKakao:
    """Stands in for both Kakao token endpoints and the MCP gateway (no network)."""

    def __init__(self):
        self.auth_calls = []
        self.mcp_calls = []
        self.exchange_status = 200
        self.refresh_status = 200
        self.valid_access = ACCESS1
        self.on_first_call = None

    def auth_http(self, url, *, payload=None, form=None, timeout=8.0):
        self.auth_calls.append({'url': url, 'payload': payload, 'form': form})
        if payload is not None:
            if self.exchange_status != 200:
                return self.exchange_status, {'message': f'bad token {payload.get("tokenValue")}'}
            return 200, {
                'accessToken': {'tokenValue': ACCESS1, 'expiresAt': '2099-01-01T00:00:00Z'},
                'refreshToken': {'tokenValue': REFRESH1, 'expiresAt': '2099-02-01T00:00:00Z'},
            }
        if self.refresh_status != 200:
            return self.refresh_status, {'error': 'invalid_grant'}
        self.valid_access = ACCESS2
        return 200, {'access_token': ACCESS2, 'refresh_token': REFRESH2, 'token_type': 'Bearer'}

    def mcp_http(self, url, *, payload=None, headers=None, timeout=8.0):
        method = (payload or {}).get('method')
        auth = (headers or {}).get('Authorization', '')
        self.mcp_calls.append({'url': url, 'method': method, 'auth': auth})
        if self.on_first_call is not None:
            hook, self.on_first_call = self.on_first_call, None
            hook()
        if auth != f'Bearer {self.valid_access}':
            raise mb.McpAuthRequired(502, 'MCP 서버가 오류(HTTP 401)를 반환했어요.')
        if method == 'tools/list':
            return 200, {'jsonrpc': '2.0', 'id': 2, 'result': {'tools': [
                {'name': 'search_place', 'description': '장소 검색', 'annotations': {'readOnlyHint': True}},
                {'name': 'send_talk_message', 'description': '카카오톡 보내기'},
            ]}}
        if method == 'tools/call':
            return 200, {'jsonrpc': '2.0', 'id': 3, 'result': {'text': '성수동 카페 3곳'}}
        return 200, {'jsonrpc': '2.0', 'id': 1, 'result': {}}


class KakaoPlayMcpTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.kakao = _FakeKakao()
        self.bridge = mb.McpBridge(
            self.root,
            http_fn=self.kakao.mcp_http,
            auth_http_fn=self.kakao.auth_http,
            resolver=_resolver,
        )

    def _register(self, token=OTT):
        return self.bridge.register_remote({'name': '카카오', 'url': PLAYMCP_URL, 'bearer_token': token})

    def _stored_text(self):
        return ''.join(p.read_text(encoding='utf-8') for p in self.root.iterdir() if p.is_file())

    # --- registration: one-time token exchange ---------------------------------

    def test_register_exchanges_one_time_token_and_keeps_tokens_private(self):
        reg = self._register()

        self.assertEqual(len(self.kakao.auth_calls), 1)
        call = self.kakao.auth_calls[0]
        self.assertEqual(call['url'], 'https://playmcp.kakao.com/api/v1/auths/otts:exchange')
        self.assertEqual(call['payload'], {'tokenValue': OTT})

        secrets_saved = json.loads(self.bridge.secrets_path.read_text(encoding='utf-8'))
        self.assertEqual(secrets_saved[reg['id']], ACCESS1)  # full length, never truncated
        oauth_saved = json.loads(self.bridge.oauth_path.read_text(encoding='utf-8'))
        self.assertEqual(oauth_saved[reg['id']]['refresh_token'], REFRESH1)
        self.assertEqual(stat.S_IMODE(os.stat(self.bridge.oauth_path).st_mode), 0o600)
        self.assertNotIn(OTT, self._stored_text())  # the one-time token is spent, not kept

        self.assertTrue(reg['has_token'])
        status_text = json.dumps(self.bridge.status(), ensure_ascii=False)
        for secret in (OTT, ACCESS1, REFRESH1):
            self.assertNotIn(secret, json.dumps(reg, ensure_ascii=False))
            self.assertNotIn(secret, status_text)

    def test_register_reads_token_out_of_a_pasted_connection_prompt(self):
        pasted = f'PlayMCP와 연결해줘. 가이드: https://playmcp.kakao.com/llms/mcp-connection-guide.md oneTimeToken: {OTT} 위 값으로 연결을 마쳐줘.'
        self._register(pasted)
        self.assertEqual(self.kakao.auth_calls[0]['payload'], {'tokenValue': OTT})

    def test_failed_exchange_saves_nothing_and_error_hides_the_token(self):
        self.kakao.exchange_status = 400
        with self.assertRaises(LedgerError) as ctx:
            self._register()
        self.assertIn('도구함', ctx.exception.message)
        self.assertNotIn(OTT, ctx.exception.message)
        self.assertEqual(self.bridge.status()['remote'], [])
        self.assertFalse(self.bridge.secrets_path.exists())
        self.assertFalse(self.bridge.oauth_path.exists())

    def test_register_without_token_asks_for_the_connection_prompt(self):
        with self.assertRaises(LedgerError) as ctx:
            self.bridge.register_remote({'name': '카카오', 'url': PLAYMCP_URL})
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn('도구함', ctx.exception.message)
        self.assertEqual(self.kakao.auth_calls, [])
        self.assertEqual(self.bridge.status()['remote'], [])

    def test_pointing_the_same_entry_at_another_host_drops_the_kakao_tokens(self):
        reg = self._register()
        self.bridge.register_remote({'id': reg['id'], 'name': '다른 서버', 'url': 'https://mcp.example.com/mcp'})
        self.assertNotIn(ACCESS1, self._stored_text())   # Kakao's access token must never ride to another host
        self.assertNotIn(REFRESH1, self._stored_text())
        self.assertFalse(self.bridge.status()['remote'][-1]['has_token'])

    # --- calls: refresh on 401, retry once -------------------------------------

    def test_expired_access_token_is_refreshed_once_and_the_call_retried(self):
        reg = self._register()
        self.kakao.valid_access = ACCESS2  # gateway no longer accepts the first access token

        res = self.bridge.execute_or_stage_tool_call(reg['id'], 'search_place', {'q': '성수 카페'})

        self.assertFalse(res.get('approval_required'))
        self.assertTrue(res['executed'])
        self.assertIn('성수동 카페 3곳', res['wrapped_output'])
        refresh_calls = self.kakao.auth_calls[1:]
        self.assertEqual(len(refresh_calls), 1)
        self.assertEqual(refresh_calls[0]['url'], 'https://playauth.kakao.com/playmcp/oauth2/token')
        self.assertEqual(refresh_calls[0]['form']['grant_type'], 'refresh_token')
        self.assertEqual(refresh_calls[0]['form']['refresh_token'], REFRESH1)
        self.assertTrue(refresh_calls[0]['form']['client_id'])
        self.assertEqual([c['auth'] for c in self.kakao.mcp_calls], [f'Bearer {ACCESS1}', f'Bearer {ACCESS2}'])
        self.assertEqual(json.loads(self.bridge.secrets_path.read_text(encoding='utf-8'))[reg['id']], ACCESS2)
        self.assertEqual(json.loads(self.bridge.oauth_path.read_text(encoding='utf-8'))[reg['id']]['refresh_token'], REFRESH2)

    def test_tool_discovery_also_recovers_from_an_expired_token(self):
        reg = self._register()
        self.kakao.valid_access = ACCESS2
        disc = self.bridge.discover_tools(reg['id'])
        self.assertEqual(disc['count'], 2)
        write_tool = next(t for t in disc['tools'] if t['name'] == 'send_talk_message')
        self.assertFalse(write_tool['readOnlyHint'])  # sending a KakaoTalk message still needs approval

    def test_failed_refresh_asks_to_reconnect_and_does_not_loop(self):
        reg = self._register()
        self.kakao.valid_access = 'nothing-matches'
        self.kakao.refresh_status = 400

        with self.assertRaises(LedgerError) as ctx:
            self.bridge.execute_or_stage_tool_call(reg['id'], 'search_place', {'q': 'x'})

        self.assertIn('다시 연결', ctx.exception.message)
        self.assertNotIn(REFRESH1, ctx.exception.message)
        self.assertEqual(len(self.kakao.auth_calls), 2)  # 1 exchange + exactly 1 refresh attempt
        self.assertEqual(len(self.kakao.mcp_calls), 1)   # no retry without a fresh token

    def test_refresh_that_still_gets_401_stops_after_one_retry(self):
        reg = self._register()
        self.kakao.valid_access = ACCESS2

        def refuse_everything():
            self.kakao.valid_access = 'nothing-matches'
        # refresh "succeeds" but the gateway keeps answering 401
        original_auth = self.kakao.auth_http

        def auth_then_refuse(url, **kw):
            out = original_auth(url, **kw)
            refuse_everything()
            return out
        self.bridge._auth_http_fn = auth_then_refuse

        with self.assertRaises(LedgerError):
            self.bridge.execute_or_stage_tool_call(reg['id'], 'search_place', {'q': 'x'})
        self.assertEqual(len(self.kakao.mcp_calls), 2)   # original + one retry, never more
        self.assertEqual(len(self.kakao.auth_calls), 2)  # 1 exchange + 1 refresh

    def test_token_already_refreshed_by_another_call_is_reused_without_a_second_refresh(self):
        reg = self._register()

        def other_call_refreshed_first():
            self.kakao.valid_access = ACCESS2
            saved = json.loads(self.bridge.secrets_path.read_text(encoding='utf-8'))
            saved[reg['id']] = ACCESS2
            self.bridge.secrets_path.write_text(json.dumps(saved), encoding='utf-8')
        self.kakao.on_first_call = other_call_refreshed_first

        res = self.bridge.execute_or_stage_tool_call(reg['id'], 'search_place', {'q': 'x'})

        self.assertTrue(res['executed'])
        self.assertEqual(len(self.kakao.auth_calls), 1)  # only the original exchange; refresh token not spent twice

    def test_server_without_refresh_record_keeps_plain_401_error(self):
        calls = []

        def notion_http(url, *, payload=None, headers=None, timeout=8.0):
            calls.append(url)
            raise mb.McpAuthRequired(502, 'MCP 서버가 오류(HTTP 401)를 반환했어요.')

        bridge = mb.McpBridge(self.root, http_fn=notion_http, auth_http_fn=self.kakao.auth_http, resolver=_resolver)
        reg = bridge.register_remote({'name': 'Notion', 'url': 'https://mcp.notion.com/mcp', 'bearer_token': 'ntn_static_1234'})
        with self.assertRaises(LedgerError) as ctx:
            bridge._invoke_tool_now(reg['id'], 'search_pages', {})
        self.assertIn('HTTP 401', ctx.exception.message)
        self.assertEqual(self.kakao.auth_calls, [])  # static-token servers never touch Kakao's token endpoints
        self.assertEqual(len(calls), 1)

    # --- guided setup + template -------------------------------------------------

    def test_prepare_recognizes_a_plain_kakao_request(self):
        prep = self.bridge.ai_prepare_registration('카카오 연결해줘')
        self.assertTrue(prep['ready_to_save'])
        self.assertEqual(prep['template']['id'], 'kakao_playmcp')
        self.assertEqual(prep['draft']['url'], PLAYMCP_URL)
        self.assertNotIn('bearer_token', prep['draft'])
        self.assertIn('도구함', prep['explanation'])

    def test_prepare_turns_a_pasted_connection_prompt_into_a_kakao_draft(self):
        pasted = f'아래 가이드대로 연결해줘 https://playmcp.kakao.com/llms/mcp-connection-guide.md oneTimeToken: {OTT}'
        prep = self.bridge.ai_prepare_registration(pasted)
        self.assertEqual(prep['template']['id'], 'kakao_playmcp')
        self.assertEqual(prep['draft']['url'], PLAYMCP_URL)   # not the guide page mistaken for an MCP server
        self.assertEqual(prep['draft']['bearer_token'], OTT)  # one paste is enough; the app sends the draft back as-is
        self.assertNotIn(OTT, prep['explanation'])

    def test_prepared_draft_registers_as_is(self):
        prep = self.bridge.ai_prepare_registration(f'카카오 플레이MCP oneTimeToken: {OTT}')
        draft = dict(prep['draft'])
        draft.pop('template_id', None)  # the app drops this key before sending
        reg = self.bridge.register_remote(draft)
        self.assertTrue(reg['has_token'])

    def test_unknown_url_still_gets_the_custom_template(self):
        prep = self.bridge.ai_prepare_registration('https://mcp.example.com/mcp 붙여줘')
        self.assertEqual(prep['template']['id'], 'custom_https_mcp')
        hook = self.bridge.ai_prepare_registration('https://hooks.example.com/abc webhook 연결')
        self.assertEqual(hook['template']['id'], 'ios_shortcut_webhook')
        fallback = self.bridge.ai_prepare_registration('뭔가 연결하고 싶어')
        self.assertEqual(fallback['template']['id'], 'custom_https_mcp')

    def test_template_is_listed_with_write_approval_policy(self):
        tpl = next(t for t in self.bridge.status()['templates'] if t['id'] == 'kakao_playmcp')
        self.assertEqual(tpl['default_url'], PLAYMCP_URL)
        self.assertEqual(tpl['default_policy'], 'ask_before_write')

    def test_delete_removes_the_refresh_record_too(self):
        reg = self._register()
        self.bridge.delete_remote(reg['id'])
        self.assertNotIn(reg['id'], json.loads(self.bridge.oauth_path.read_text(encoding='utf-8')))
        self.assertNotIn(REFRESH1, self._stored_text())
        self.assertNotIn(ACCESS1, self._stored_text())


class _SessionGateway:
    """An MCP server that hands out a session id on initialize and refuses calls without it (as PlayMCP does)."""

    def __init__(self):
        self.calls = []
        self.issue_sessions = True
        self.valid_session = 'sess-1'
        self.refuse_every_call = False
        self.new_session_on_every_initialize = False
        self.protocol_version = '2025-06-18'
        self.protocols = []
        self._opened = 0

    def http(self, url, *, payload=None, headers=None, timeout=8.0):
        method = (payload or {}).get('method')
        sent = (headers or {}).get('Mcp-Session-Id', '')
        self.calls.append({'method': method, 'session': sent})
        protocol = (headers or {}).get('MCP-Protocol-Version', '')
        if method != 'initialize':
            self.protocols.append(protocol)
        if method == 'initialize':
            self._opened += 1
            if self.new_session_on_every_initialize:
                self.valid_session = f'sess-{self._opened}'
            body = {'jsonrpc': '2.0', 'id': 1, 'result': {'protocolVersion': self.protocol_version}}
            return 200, mb.McpReply(body, session_id=self.valid_session if self.issue_sessions else '')
        if method == 'notifications/initialized':
            return 202, {}
        if self.refuse_every_call and method == 'tools/call':
            raise mb.McpHttpError(502, 'MCP 서버가 오류(HTTP 400)를 반환했어요: bad request', http_status=400)
        if self.issue_sessions and not sent:
            raise mb.McpHttpError(502, 'MCP 서버가 오류(HTTP 400)를 반환했어요: Mcp-Session-Id 헤더가 없습니다.', http_status=400)
        if self.issue_sessions and sent != self.valid_session:
            raise mb.McpHttpError(502, 'MCP 서버가 오류(HTTP 404)를 반환했어요: session not found', http_status=404)
        if self.issue_sessions and protocol != '2025-06-18':
            raise mb.McpHttpError(502, 'MCP 서버가 오류(HTTP 400)를 반환했어요: Mcp-Protocol-Version 헤더가 없습니다.', http_status=400)
        if method == 'tools/list':
            return 200, {'jsonrpc': '2.0', 'id': 2, 'result': {'tools': [
                {'name': 'search_place', 'description': '장소 검색', 'annotations': {'readOnlyHint': True}},
            ]}}
        return 200, {'jsonrpc': '2.0', 'id': 3, 'result': {'text': '성수동 카페 3곳'}}

    def methods(self):
        return [c['method'] for c in self.calls]


class McpSessionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.gateway = _SessionGateway()
        self.bridge = self._new_bridge()
        self.sid = self.bridge.register_remote(
            {'name': '세션 서버', 'url': 'https://mcp.example.com/mcp', 'bearer_token': 'static-token-1234'}
        )['id']

    def _new_bridge(self):
        return mb.McpBridge(self.root, http_fn=self.gateway.http, resolver=_resolver)

    def test_discovery_sends_the_session_id_it_got_from_initialize(self):
        found = self.bridge.discover_tools(self.sid)

        self.assertEqual([t['name'] for t in found['tools']], ['search_place'])
        self.assertEqual(self.gateway.calls, [
            {'method': 'initialize', 'session': ''},
            {'method': 'notifications/initialized', 'session': 'sess-1'},
            {'method': 'tools/list', 'session': 'sess-1'},
        ])

    def test_tool_call_after_discovery_reuses_the_session(self):
        self.bridge.discover_tools(self.sid)
        self.gateway.calls.clear()

        out = self.bridge._invoke_tool_now(self.sid, 'search_place', {'q': '성수 카페'})

        self.assertIn('성수동', str(out))
        self.assertEqual(self.gateway.calls, [{'method': 'tools/call', 'session': 'sess-1'}])

    def test_tool_call_with_no_session_in_memory_opens_one_and_retries_once(self):
        restarted = self._new_bridge()  # a restarted server remembers the token but not the session

        out = restarted._invoke_tool_now(self.sid, 'search_place', {'q': '성수 카페'})

        self.assertIn('성수동', str(out))
        self.assertEqual(self.gateway.calls, [
            {'method': 'tools/call', 'session': ''},
            {'method': 'initialize', 'session': ''},
            {'method': 'notifications/initialized', 'session': 'sess-1'},
            {'method': 'tools/call', 'session': 'sess-1'},
        ])

    def test_expired_session_is_reopened_once(self):
        self.bridge.discover_tools(self.sid)
        self.gateway.valid_session = 'sess-2'  # the server dropped sess-1
        self.gateway.calls.clear()

        out = self.bridge._invoke_tool_now(self.sid, 'search_place', {'q': 'x'})

        self.assertIn('성수동', str(out))
        self.assertEqual([c for c in self.gateway.calls if c['method'] == 'tools/call'], [
            {'method': 'tools/call', 'session': 'sess-1'},
            {'method': 'tools/call', 'session': 'sess-2'},
        ])

    def test_session_server_that_keeps_refusing_stops_after_one_retry(self):
        self.gateway.refuse_every_call = True

        with self.assertRaises(LedgerError) as ctx:
            self._new_bridge()._invoke_tool_now(self.sid, 'search_place', {'q': 'x'})

        self.assertIn('HTTP 400', ctx.exception.message)
        self.assertEqual(self.gateway.methods().count('tools/call'), 2)
        self.assertEqual(self.gateway.methods().count('initialize'), 1)

    def test_calls_in_a_session_carry_the_protocol_version_the_server_chose(self):
        self.bridge.discover_tools(self.sid)
        self.bridge._invoke_tool_now(self.sid, 'search_place', {'q': 'x'})

        self.assertEqual(self.gateway.protocols, ['2025-06-18'] * 3)  # initialized, tools/list, tools/call

    def test_a_malformed_protocol_version_is_never_put_in_a_header(self):
        self.gateway.protocol_version = '2025-06-18\r\nX-Injected: 1'

        with self.assertRaises(LedgerError):
            self.bridge.discover_tools(self.sid)

        self.assertEqual(set(self.gateway.protocols), {''})

    def test_a_400_inside_a_live_session_is_not_sent_twice(self):
        # A write tool must not run twice because the server disliked its arguments.
        self.gateway.new_session_on_every_initialize = True
        self.bridge.discover_tools(self.sid)
        self.gateway.refuse_every_call = True
        self.gateway.calls.clear()

        with self.assertRaises(LedgerError) as ctx:
            self.bridge._invoke_tool_now(self.sid, 'search_place', {'q': 'x'})

        self.assertIn('bad request', ctx.exception.message)
        self.assertEqual(self.gateway.methods(), ['tools/call'])

    def test_server_without_sessions_keeps_its_own_400_error(self):
        self.gateway.issue_sessions = False
        self.gateway.refuse_every_call = True

        with self.assertRaises(LedgerError) as ctx:
            self.bridge._invoke_tool_now(self.sid, 'search_place', {'q': 'x'})

        self.assertIn('bad request', ctx.exception.message)
        self.assertEqual(self.gateway.methods().count('tools/call'), 1)  # no session came back, so no retry

    def test_server_without_sessions_gets_no_extra_notification(self):
        self.gateway.issue_sessions = False

        self.bridge.discover_tools(self.sid)

        self.assertEqual(self.gateway.methods(), ['initialize', 'tools/list'])


class OneTimeTokenExtractionTests(unittest.TestCase):
    def test_extracts_from_labelled_text_bare_value_and_rejects_prose(self):
        cases = [
            (f'oneTimeToken: {OTT}', OTT),
            (f'"oneTimeToken":"{OTT}"', OTT),
            (f'  {OTT}\n', OTT),
            ('카카오 연결해줘', ''),
            ('', ''),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(mb.extract_kakao_one_time_token(text), expected)


class _Status401Handler(BaseHTTPRequestHandler):
    status_code = 401
    session_header = ''

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        body = b'{"error":"token-in-body-SECRETVALUE"}'
        self.send_response(self.status_code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        if self.session_header:
            self.send_header('Mcp-Session-Id', self.session_header)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class DefaultHttpTests(unittest.TestCase):
    def _serve(self, status_code, session_header=''):
        handler = type('H', (_Status401Handler,), {'status_code': status_code, 'session_header': session_header})
        server = HTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_address[1]}/x'

    def test_mcp_401_is_reported_as_auth_required(self):
        url = self._serve(401)
        with self.assertRaises(mb.McpAuthRequired) as ctx:
            mb._default_http_json(url, payload={'jsonrpc': '2.0'})
        self.assertEqual(ctx.exception.status, 502)
        self.assertIn('HTTP 401', ctx.exception.message)

    def test_mcp_500_stays_a_plain_error(self):
        url = self._serve(500)
        with self.assertRaises(LedgerError) as ctx:
            mb._default_http_json(url, payload={'jsonrpc': '2.0'})
        self.assertNotIsInstance(ctx.exception, mb.McpAuthRequired)

    def test_token_endpoint_error_returns_status_without_echoing_the_body(self):
        url = self._serve(400)
        status, data = mb._default_auth_http(url, form={'grant_type': 'refresh_token'})
        self.assertEqual(status, 400)
        self.assertNotIn('SECRETVALUE', json.dumps(data))

    def test_reply_carries_the_session_id_from_the_response_header(self):
        url = self._serve(200, session_header='sess-from-header')
        status, data = mb._default_http_json(url, payload={'jsonrpc': '2.0', 'method': 'initialize'})
        self.assertEqual(status, 200)
        self.assertEqual(data.session_id, 'sess-from-header')

    def test_mcp_400_reports_its_http_status(self):
        url = self._serve(400)
        with self.assertRaises(mb.McpHttpError) as ctx:
            mb._default_http_json(url, payload={'jsonrpc': '2.0'})
        self.assertEqual(ctx.exception.http_status, 400)
        self.assertEqual(ctx.exception.status, 502)


if __name__ == '__main__':
    unittest.main()
