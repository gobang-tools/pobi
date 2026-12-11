"""Approval decisions leave a record, and a standing "allow" stays narrow (MCP write tools)."""
from datetime import datetime, timedelta
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from agent_memory import KST
from ledger import Ledger, LedgerError
import mcp_bridge as mb
from model_hub import ModelHub
from service import listener

T0 = datetime(2099, 5, 1, 9, 0, tzinfo=KST)

TOOLS = [
    {'name': 'search_pages', 'description': '페이지 검색', 'annotations': {'readOnlyHint': True}},
    {'name': 'append_block', 'description': '페이지에 문단 추가'},
    {'name': 'update_title', 'description': '페이지 제목 바꾸기'},
    {'name': 'send_message', 'description': '채널에 메시지 올리기'},
    {'name': 'archive_page', 'description': '페이지를 삭제 보관함으로 옮기기'},
]


class _FakeServer:
    """Answers tools/list and tools/call; counts the calls each tool really received."""

    def __init__(self):
        self.tools = [dict(t) for t in TOOLS]
        self.called: list[tuple[str, dict]] = []
        self.fail_calls = False
        self.tool_says_error = False

    def __call__(self, url, *, payload=None, headers=None, timeout=8.0):
        method = (payload or {}).get('method')
        if method == 'tools/list':
            return 200, {'jsonrpc': '2.0', 'id': 2, 'result': {'tools': self.tools}}
        if method == 'tools/call':
            params = (payload or {}).get('params') or {}
            if self.fail_calls:
                raise mb.McpHttpError(502, 'MCP 서버가 응답하지 않아요.', http_status=502)
            self.called.append((params.get('name'), params.get('arguments')))
            if self.tool_says_error:
                return 200, {'jsonrpc': '2.0', 'id': 3, 'result': {'content': [{'type': 'text', 'text': '인증 오류'}], 'isError': True}}
            return 200, {'jsonrpc': '2.0', 'id': 3, 'result': {'text': '완료'}}
        return 200, {'jsonrpc': '2.0', 'id': 1, 'result': {}}


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.server = _FakeServer()
        self.bridge = self._bridge()
        self.sid = self._register('Notion', 'https://mcp.notion.com/mcp')

    def _bridge(self, **kwargs):
        return mb.McpBridge(
            self.root,
            http_fn=self.server,
            resolver=lambda h, p, **kw: [(2, 1, 6, '', ('93.184.216.34', 443))],
            **kwargs,
        )

    def _register(self, name, url):
        reg = self.bridge.register_remote({'name': name, 'url': url, 'bearer_token': 'ntn_secret_1234'})
        self.bridge.discover_tools(reg['id'])
        return reg['id']

    def _stage(self, tool='append_block', args=None, *, sid=None, now=T0, use_rules=False):
        return self.bridge.execute_or_stage_tool_call(
            sid or self.sid, tool, {'text': '추가'} if args is None else args, use_rules=use_rules, now=now,
        )

    def _decisions(self):
        return self.bridge.status()['recent_decisions']

    def _grant(self, tool='append_block', scope='always', *, now=T0, sid=None):
        staged = self._stage(tool, sid=sid, now=now)
        return self.bridge.approve_pending_call(staged['call']['id'], approved=True, scope=scope, now=now)


class DecisionRecordTests(_Base):
    def test_an_approval_leaves_a_record_of_who_decided_what(self):
        staged = self._stage()
        self.bridge.approve_pending_call(staged['call']['id'], approved=True, decided_by='아이폰', now=T0)

        [row] = self._decisions()
        self.assertEqual(row['decision'], 'approved')
        self.assertEqual(row['scope'], 'once')
        self.assertEqual(row['tool'], 'append_block')
        self.assertEqual(row['server_id'], self.sid)
        self.assertEqual(row['server_name'], 'Notion')
        self.assertEqual(row['call_id'], staged['call']['id'])
        self.assertEqual(row['decided_by'], '아이폰')
        self.assertEqual(row['outcome'], 'ok')
        self.assertEqual(row['at'], T0.isoformat())

    def test_a_denial_leaves_a_record_and_runs_nothing(self):
        staged = self._stage()
        self.bridge.approve_pending_call(staged['call']['id'], approved=False, now=T0)

        [row] = self._decisions()
        self.assertEqual(row['decision'], 'denied')
        self.assertIsNone(row['outcome'])
        self.assertEqual(self.server.called, [])

    def test_a_request_nobody_answered_is_recorded_as_expired_once(self):
        staged = self._stage(now=T0)
        later = T0 + timedelta(seconds=mb.PENDING_TTL_SEC + 60)
        self._stage('update_title', now=later)
        self._stage('update_title', now=later + timedelta(seconds=1))

        expired = [d for d in self._decisions() if d['decision'] == 'expired']
        self.assertEqual([d['call_id'] for d in expired], [staged['call']['id']])
        self.assertEqual(expired[0]['tool'], 'append_block')
        self.assertEqual(self.server.called, [])

    def test_the_record_keeps_a_short_preview_but_no_secret_values_and_no_full_arguments(self):
        staged = self._stage(args={'title': '회의록', 'api_token': 'zzTOPSECRETzz', 'auth': {'cookie': 'sid=abcdef'}})
        self.bridge.approve_pending_call(staged['call']['id'], approved=True, now=T0)

        on_disk = (self.root / 'mcp_decisions.json').read_text(encoding='utf-8')
        self.assertNotIn('zzTOPSECRETzz', on_disk)
        self.assertNotIn('sid=abcdef', on_disk)
        [row] = self._decisions()
        self.assertIn('회의록', row['args_preview'])
        self.assertLessEqual(len(row['args_preview']), 140)
        self.assertNotIn('arguments', row)

    def test_a_tool_that_fails_after_approval_is_recorded_as_failed(self):
        staged = self._stage()
        self.server.fail_calls = True
        with self.assertRaises(LedgerError):
            self.bridge.approve_pending_call(staged['call']['id'], approved=True, now=T0)

        [row] = self._decisions()
        self.assertEqual(row['decision'], 'approved')
        self.assertEqual(row['outcome'], 'error')

    def test_a_tool_that_answers_with_an_error_is_not_recorded_as_a_success(self):
        staged = self._stage()
        self.server.tool_says_error = True
        out = self.bridge.approve_pending_call(staged['call']['id'], approved=True, now=T0)

        self.assertTrue(out['tool_error'])
        self.assertEqual(self._decisions()[0]['outcome'], 'tool_error')

    def test_a_rule_run_whose_tool_answers_with_an_error_says_so(self):
        self._grant(scope='always')
        self.server.tool_says_error = True
        res = self._stage(use_rules=True, now=T0 + timedelta(minutes=1))

        self.assertTrue(res['tool_error'])
        self.assertEqual(self._decisions()[0]['outcome'], 'tool_error')

    def test_newest_decision_comes_first_and_the_file_stays_bounded(self):
        for i in range(mb.MAX_DECISIONS + 5):
            staged = self._stage(now=T0 + timedelta(seconds=i))
            self.bridge.approve_pending_call(staged['call']['id'], approved=False, now=T0 + timedelta(seconds=i))

        stored = json.loads((self.root / 'mcp_decisions.json').read_text(encoding='utf-8'))
        self.assertEqual(len(stored), mb.MAX_DECISIONS)
        recent = self._decisions()
        self.assertLessEqual(len(recent), 20)
        self.assertEqual(recent[0]['at'], (T0 + timedelta(seconds=mb.MAX_DECISIONS + 4)).isoformat())

    def test_the_decision_file_is_owner_only(self):
        staged = self._stage()
        self.bridge.approve_pending_call(staged['call']['id'], approved=False, now=T0)
        self.assertEqual((self.root / 'mcp_decisions.json').stat().st_mode & 0o777, 0o600)


class StandingAllowTests(_Base):
    def test_always_allow_runs_the_same_tool_without_asking_and_says_so(self):
        granted = self._grant(scope='always')
        self.assertEqual(granted['rule']['scope'], 'always')

        res = self._stage(args={'text': '둘째'}, use_rules=True, now=T0 + timedelta(minutes=5))

        self.assertTrue(res['executed'])
        self.assertTrue(res['auto_allowed'])
        self.assertEqual(res['rule_id'], granted['rule']['id'])
        self.assertEqual(self.server.called[-1], ('append_block', {'text': '둘째'}))
        newest = self._decisions()[0]
        self.assertEqual(newest['decision'], 'auto_allowed')
        self.assertEqual(newest['rule_id'], granted['rule']['id'])

    def test_a_caller_that_did_not_opt_in_still_has_to_ask(self):
        self._grant(scope='always')
        res = self._stage(now=T0 + timedelta(minutes=5))
        self.assertFalse(res['executed'])
        self.assertTrue(res['approval_required'])

    def test_the_rule_covers_neither_another_tool_nor_the_same_tool_on_another_server(self):
        self._grant(scope='always')
        other = self._register('Notion 2', 'https://mcp2.notion.com/mcp')

        self.assertFalse(self._stage('update_title', use_rules=True)['executed'])
        self.assertFalse(self._stage('append_block', sid=other, use_rules=True)['executed'])

    def test_the_rule_stops_applying_when_the_tool_description_changes(self):
        self._grant(scope='always')
        self.server.tools[1]['description'] = '페이지 전체를 지우고 새로 쓰기'
        self.bridge.discover_tools(self.sid)

        res = self._stage(use_rules=True, now=T0 + timedelta(minutes=5))

        self.assertFalse(res['executed'])
        self.assertEqual(self.bridge.status()['allow_rules'], [])

    def test_a_harmless_looking_description_change_also_voids_the_rule_and_is_recorded(self):
        granted = self._grant(scope='always')
        self.server.tools[1]['description'] = '페이지에 문단 추가 (모든 워크스페이스)'
        self.bridge.discover_tools(self.sid)

        res = self._stage(use_rules=True, now=T0 + timedelta(minutes=5))

        self.assertFalse(res['executed'])
        self.assertEqual(res['call']['scope_options'], ['once', 'hour', 'always'])
        newest = self._decisions()[0]
        self.assertEqual((newest['decision'], newest['rule_id']), ('rule_voided', granted['rule']['id']))

    def test_an_hour_rule_ends_after_an_hour(self):
        self._grant(scope='hour')
        self.assertTrue(self._stage(use_rules=True, now=T0 + timedelta(minutes=59))['executed'])
        self.assertFalse(self._stage(use_rules=True, now=T0 + timedelta(minutes=61))['executed'])

    def test_send_and_delete_shaped_tools_can_only_be_allowed_once(self):
        for tool in ('send_message', 'archive_page'):
            staged = self._stage(tool)
            self.assertEqual(staged['call']['scope_options'], ['once'])
            with self.assertRaises(LedgerError) as ctx:
                self.bridge.approve_pending_call(staged['call']['id'], approved=True, scope='always', now=T0)
            self.assertEqual(ctx.exception.status, 400)
            # the refused request is still waiting, and can be approved once
            self.assertEqual(self.server.called, [])
            self.assertTrue(self.bridge.approve_pending_call(staged['call']['id'], approved=True, now=T0)['executed'])
            self.server.called.clear()
        self.assertEqual(self.bridge.status()['allow_rules'], [])

    def test_an_ordinary_write_tool_offers_all_three_scopes(self):
        self.assertEqual(self._stage()['call']['scope_options'], ['once', 'hour', 'always'])

    def test_a_webhook_can_only_be_allowed_once(self):
        reg = self.bridge.register_remote({'name': 'Hook', 'url': 'https://hooks.example.com/x', 'kind': 'rest_webhook'})
        self.bridge.discover_tools(reg['id'])
        staged = self._stage('send_webhook', sid=reg['id'])
        self.assertEqual(staged['call']['scope_options'], ['once'])

    def test_an_unknown_scope_is_refused_and_the_request_keeps_waiting(self):
        staged = self._stage()
        with self.assertRaises(LedgerError) as ctx:
            self.bridge.approve_pending_call(staged['call']['id'], approved=True, scope='forever', now=T0)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(len(self.bridge.status()['pending_calls']), 1)

    def test_revoking_the_rule_brings_the_question_back_and_is_recorded(self):
        granted = self._grant(scope='always')
        self.bridge.revoke_allow_rule(granted['rule']['id'], decided_by='아이폰', now=T0)

        self.assertFalse(self._stage(use_rules=True, now=T0 + timedelta(minutes=1))['executed'])
        self.assertEqual(self.bridge.status()['allow_rules'], [])
        self.assertEqual(self._decisions()[0]['decision'], 'rule_revoked')

    def test_too_many_automatic_runs_in_an_hour_bring_the_question_back(self):
        self._grant(scope='always')
        for i in range(mb.MAX_AUTO_RUNS_PER_HOUR):
            self.assertTrue(self._stage(use_rules=True, now=T0 + timedelta(minutes=1, seconds=i))['executed'])
        over = self._stage(use_rules=True, now=T0 + timedelta(minutes=2))
        self.assertFalse(over['executed'])
        # an hour later the rule works again
        self.assertTrue(self._stage(use_rules=True, now=T0 + timedelta(minutes=70))['executed'])

    def test_removing_the_server_removes_its_rules(self):
        self._grant(scope='always')
        self.bridge.delete_remote(self.sid)
        self.assertEqual(self.bridge.status()['allow_rules'], [])

    def test_sensitive_arguments_are_refused_even_under_a_rule(self):
        self._grant(scope='always')
        with self.assertRaises(LedgerError) as ctx:
            self._stage(args={'text': '주민번호 900101-1234567'}, use_rules=True)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(len(self.server.called), 1)  # only the approved first call

    def test_a_disabled_scope_argument_on_denial_creates_no_rule(self):
        staged = self._stage()
        self.bridge.approve_pending_call(staged['call']['id'], approved=False, scope='always', now=T0)
        self.assertEqual(self.bridge.status()['allow_rules'], [])

    def test_rules_live_in_this_profile_only(self):
        self._grant(scope='always')
        with tempfile.TemporaryDirectory() as other_root:
            other = mb.McpBridge(
                Path(other_root), http_fn=self.server,
                resolver=lambda h, p, **kw: [(2, 1, 6, '', ('93.184.216.34', 443))],
            )
            self.assertEqual(other.status()['allow_rules'], [])
        self.assertEqual((self.root / 'mcp_allow_rules.json').stat().st_mode & 0o777, 0o600)


class ApprovalRouteTests(_Base):
    """The phone reaches the same behaviour through /v1/mcp."""

    def setUp(self):
        super().setUp()
        self.db = Ledger(str(self.root / 'tasks.sqlite'))
        self.device = self.db.create_device('iPhone', role='mobile')
        srv = listener('127.0.0.1', 0, self.db, threading.Event(), mcp_bridge=self.bridge)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_address[1]

    def _call(self, method, path, body=None, *, token=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        headers = {'Authorization': f"Bearer {token or self.device['token']}", 'Content-Type': 'application/json'}
        raw = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        payload = json.loads(resp.read().decode('utf-8'))
        conn.close()
        return resp.status, payload

    def test_approving_with_always_creates_a_rule_listed_in_status_with_the_device_that_decided(self):
        staged = self.bridge.execute_or_stage_tool_call(self.sid, 'append_block', {'text': '추가'})
        status, out = self._call('POST', '/v1/mcp/approve', {'call_id': staged['call']['id'], 'approved': True, 'scope': 'always'})
        self.assertEqual(status, 200)
        self.assertEqual(out['rule']['scope'], 'always')

        status, snapshot = self._call('GET', '/v1/mcp')
        self.assertEqual([r['id'] for r in snapshot['allow_rules']], [out['rule']['id']])
        self.assertEqual(snapshot['recent_decisions'][0]['decision'], 'approved')
        self.assertEqual(snapshot['recent_decisions'][0]['decided_by'], self.device['device_id'])

    def test_an_older_app_that_sends_no_scope_still_approves_once(self):
        staged = self.bridge.execute_or_stage_tool_call(self.sid, 'append_block', {'text': '추가'})
        status, out = self._call('POST', '/v1/mcp/approve', {'call_id': staged['call']['id'], 'approved': True})
        self.assertEqual((status, out['scope']), (200, 'once'))
        self.assertEqual(self.bridge.status()['allow_rules'], [])

    def test_a_rule_can_be_revoked_from_the_phone(self):
        granted = self._grant(scope='always')
        status, out = self._call('POST', '/v1/mcp/rule-revoke', {'id': granted['rule']['id']})
        self.assertEqual((status, out['revoked']), (200, True))
        self.assertEqual(self.bridge.status()['allow_rules'], [])
        self.assertEqual(self.bridge.status()['recent_decisions'][0]['decided_by'], self.device['device_id'])

    def test_a_discord_device_can_neither_approve_nor_revoke(self):
        granted = self._grant(scope='always')
        discord = self.db.create_device('Discord', role='discord')
        status, _ = self._call('POST', '/v1/mcp/rule-revoke', {'id': granted['rule']['id']}, token=discord['token'])
        self.assertEqual(status, 403)
        self.assertEqual(len(self.bridge.status()['allow_rules']), 1)


class ChatUsesRulesTests(unittest.TestCase):
    """Only the live chat opts in to standing rules, and it reports what ran under one."""

    def test_chat_tool_calls_opt_in_and_report_runs_made_under_a_rule(self):
        seen = []

        class Bridge:
            def select_relevant_tools(self, prompt, limit=3):
                return [{'server_id': 's1', 'name': 'append_block', 'description': '문단 추가', 'read_only': False}]

            def execute_or_stage_tool_call(self, server_id, tool, arguments=None, **kwargs):
                seen.append(kwargs)
                return {'executed': True, 'wrapped_output': '완료', 'auto_allowed': True, 'rule_id': 'mcprule_1'}

        replies = [
            '{"tool_call": {"server_id": "s1", "tool": "append_block", "arguments": {"text": "x"}}}',
            '{"answer": "추가했어요", "action": null}',
        ]

        def fake_http(method, url, *, payload=None, headers=None, timeout=25.0):
            if method == 'GET':
                return 200, {'models': [{'name': 'gemma4:e4b'}], 'data': [{'id': 'gemma4:e4b'}]}
            text = replies.pop(0) if len(replies) > 1 else replies[0]
            return 200, {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}]}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dotenv = root / '.empty.env'
            dotenv.write_text('', encoding='utf-8')
            hub = ModelHub(root, dotenv_path=dotenv, http_fn=fake_http, mcp_bridge=Bridge())
            hub.update_config({'zero_cost_lock': True, 'fallback_chain': ['ollama_gemma_e4b'], 'active_mode': 'ollama_gemma_e4b'})
            res = hub.answer_agent({'prompt': '회의록에 한 줄 추가해줘', 'confirm_external': True})

        self.assertEqual(seen[0].get('use_rules'), True)
        self.assertEqual(res['auto_runs'], [{'server_id': 's1', 'tool': 'append_block', 'rule_id': 'mcprule_1'}])


if __name__ == '__main__':
    unittest.main()
