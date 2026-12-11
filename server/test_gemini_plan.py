import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

import gemini_plan as g
from ledger import LedgerError

# Independent stdio peer: the only persistent credential in these tests is a fake marker.
PEER = r'''
import json, os, sys
from pathlib import Path
profile = Path(os.environ['HOME']).parent
state = profile / 'fake-grant'
scenario = Path(__file__).with_suffix('.scenario').read_text()
trace = Path(__file__).with_suffix('.trace')
tools = Path(os.environ['HOME']) / '.gemini/config/agents/pobi-public.md'
assert 'tools: [send_message]' in tools.read_text()
assert os.getcwd() == str(profile / 'work')
assert 'GEMINI_API_KEY' not in os.environ and 'GOOGLE_CLOUD_PROJECT' not in os.environ
assert not json.loads((Path(os.environ['HOME']) / '.gemini/antigravity-cli/settings.json').read_text())['useG1Credits']
def emit(v):
    print(json.dumps({'jsonrpc':'2.0', **v}), flush=True)
def update(kind, sid='s', **payload):
    emit({'method':'session/update','params':{'sessionId':sid,'update':{'sessionUpdate':kind,**payload}}})
def options(value):
    opts = [
        {'name':'Claude','value':'claude'},
        {'name':'Gemini 4 Hydrogen','value':'claude-spoof' if scenario=='spoof' else 'gemini-4-hydrogen'},
    ]
    if scenario == 'neon-default':
        opts.insert(1, {'name':'Gemini 4 Neon','value':'gemini-4-neon'})
    return [{'category':'model','id':'model','type':'select','currentValue':value,'options':[
        {'group':'models','options':opts}]}]
for line in sys.stdin:
    m = json.loads(line)
    if 'method' not in m: continue
    method, params, rid = m['method'], m['params'], m['id']
    with trace.open('a') as f: f.write(json.dumps([method,params])+'\n')
    error = None
    if method=='initialize':
        result = {'protocolVersion':1,'authMethods':[{'id':x} for x in
            (['oauth-business'] if scenario=='no-personal' else ['oauth-business','oauth-personal'])]}
    elif method=='authenticate':
        assert params == {'methodId':'oauth-personal'}
        if scenario=='auth-error': error = {'code':-32603,'message':'dummy-sensitive-secret'}
        else: state.write_text('personal')
        result = {}
    elif method=='session/new':
        assert params['mcpServers'] == []
        assert params['cwd'] == os.getcwd()
        if not state.exists() and scenario!='cached':
            error = {'code':-32000,'message':'Authentication required'}
        elif scenario=='revoked':
            error = {'code':-32000,'message':'Authentication required'}
        elif scenario=='forbidden':
            error = {'code':403,'message':'PERMISSION_DENIED dummy-sensitive-secret'}
        tier = {'id':'g1-pro-tier', 'name':'Google AI Pro'}
        if scenario=='free': tier={'id':'free-tier','name':'Google AI Pro'}
        if scenario=='ultra-lite': tier={'id':'g1-ultra-lite-tier','name':'Google AI Ultra'}
        if scenario=='ultra-lite-misnamed': tier={'id':'g1-ultra-lite-tier','name':'Google AI Pro'}
        result = {'sessionId':'s','configOptions':options('gemini-4-neon' if scenario=='neon-default' else 'claude'), '_meta':{'antigravity':{'tier':tier}}}
    elif method=='session/set_config_option':
        expected_val = 'claude-spoof' if scenario=='spoof' else 'gemini-4-hydrogen'
        assert params == {'sessionId':'s','configId':'model','value':expected_val}
        result = {'configOptions':options('claude' if scenario=='mismatch' else params['value'])}
    elif method=='session/prompt':
        assert params['sessionId'] == 's' and len(params['prompt']) == 1
        if scenario=='quota': error={'code':-32603,'message':'RESOURCE_EXHAUSTED dummy-sensitive-secret'}
        if scenario=='permission':
            emit({'id':900,'method':'session/request_permission','params':{}})
            m=json.loads(sys.stdin.readline())
            assert m['result']['outcome']=={'outcome':'cancelled'}
        if scenario=='fs':
            emit({'id':901,'method':'fs/read_text_file','params':{}})
            assert json.loads(sys.stdin.readline())['error']['code']==-32601
        # Google's CLI publishes a second model confirmation after its setter has returned.
        update('config_option_update', configOptions=options(
            'claude' if scenario=='model-changed' else 'gemini-4-hydrogen'))
        if scenario=='tool': update('tool_call',title='execute')
        update('agent_thought_chunk', content={'type':'text','text':'private reasoning'})
        update('agent_message_chunk',sid='wrong' if scenario=='wrong-session' else 's',
               content={'type':'text','text':'공식 자료'})
        update('agent_message_chunk',content={'type':'text','text':' 답변'})
        result={'stopReason':'cancelled' if scenario=='partial' else 'end_turn'}
    else: raise ValueError(method)
    emit({'id':rid, 'error':error} if error else {'id':rid,'result':result})
'''


class GeminiPlanTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.client = g.GeminiPlan(self.root)
        self.path = self.root / 'peer.py'
        self.path.write_text(textwrap.dedent(PEER))
        self.scenario('ok')
        peer = patch.object(g, '_command', return_value=[sys.executable, str(self.path)])
        peer.start()
        self.addCleanup(peer.stop)

    def scenario(self, name):
        (self.root / 'peer.scenario').write_text(name)

    def trace(self):
        return [json.loads(line) for line in (self.root / 'peer.trace').read_text().splitlines()]

    def test_personal_connect_persists_and_answers_only_with_confirmed_gemini(self):
        with patch.dict(os.environ, {'GEMINI_API_KEY':'dummy', 'GOOGLE_CLOUD_PROJECT':'dummy'}):
            self.assertEqual(self.client.status(), {'connected':False})
            status = self.client.connect()
            self.assertEqual(status, {'connected':True, 'plan':'Google AI Pro'})
            calls = [method for method, params in self.trace()]
            self.assertEqual(calls, ['initialize', 'session/new', 'authenticate', 'session/new',
                                     'session/set_config_option', 'initialize', 'session/new', 'session/set_config_option'])
            restarted = g.GeminiPlan(self.root)
            self.assertEqual(restarted.status(), status)
            self.assertEqual(restarted.answer('정해진 질문', '공개 자료'), '공식 자료 답변')
        payload = self.trace()[-1][1]['prompt'][0]
        self.assertIn(g.INSTRUCTIONS, payload['text'])
        self.assertEqual(json.loads(payload['text'].split('\n', 1)[1]), {'질문':'정해진 질문','공식 자료':'공개 자료'})
        profile = self.client._active()
        self.assertEqual(profile.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.client.pointer.stat().st_mode & 0o777, 0o600)
        foreign = self.root / 'unrelated-login'
        foreign.write_text('original')
        self.assertEqual(restarted.disconnect(), {'connected':False})
        self.assertFalse(profile.exists())
        self.assertEqual(foreign.read_text(), 'original')
        with self.assertRaises(LedgerError) as e:
            self.client.answer('질문', '자료')
        self.assertEqual(e.exception.status, 409)

    def test_refuses_unproven_auth_model_or_paid_tier_without_enrollment(self):
        for scenario, status in [('cached',503),('no-personal',503),('auth-error',503),
                                  ('free',409),('mismatch',502),('spoof',409)]:
            with self.subTest(scenario=scenario):
                self.scenario(scenario)
                with self.assertRaises(LedgerError) as e:
                    self.client.connect()
                self.assertEqual(e.exception.status, status)
                self.assertNotIn('sensitive-secret', str(e.exception))
                self.assertFalse(self.client.status()['connected'])
                self.assertEqual(list(self.client.base.glob('profile-*')), [])
        self.assertFalse(any(m=='session/prompt' for m,p in self.trace()))

    def test_accepts_ultra_lite_tier_reported_by_google_but_keeps_name_check(self):
        # 2026-12-11: Google reported a paid Ultra account as g1-ultra-lite-tier / 'Google AI Ultra'.
        self.scenario('ultra-lite')
        self.assertEqual(self.client.connect(), {'connected': True, 'plan': 'Google AI Ultra'})
        self.assertEqual(self.client.answer('질문', '자료'), '공식 자료 답변')
        self.client.disconnect()
        self.scenario('ultra-lite-misnamed')
        with self.assertRaises(LedgerError) as e:
            self.client.connect()
        self.assertEqual(e.exception.status, 409)
        self.assertFalse(self.client.status()['connected'])

    def test_rejects_tools_partial_messages_and_excess_quota(self):
        self.client.connect()
        for scenario, status in [('permission',502),('fs',502),('tool',502),('partial',502),
                                  ('wrong-session',502),('model-changed',502),('quota',429)]:
            with self.subTest(scenario=scenario):
                self.scenario(scenario)
                with self.assertRaises(LedgerError) as e:
                    self.client.answer('질문','자료')
                self.assertEqual(e.exception.status, status)
                self.assertNotIn('sensitive-secret', str(e.exception))
                self.assertTrue(self.client.status()['connected'])
        self.scenario('revoked')
        with self.assertRaises(LedgerError) as e:
            self.client.answer('질문','자료')
        self.assertEqual(e.exception.status, 409)
        self.assertFalse(self.client.status()['connected'])

    def test_records_why_and_when_the_login_was_dropped(self):
        self.assertIsNone(self.client.last_disconnect())
        self.client.connect()
        self.scenario('revoked')
        with self.assertRaises(LedgerError):
            self.client.answer('질문', '자료')
        row = self.client.last_disconnect()
        self.assertEqual(row['reason'], 'needs_login')
        self.assertEqual(row['status'], 409)
        self.assertTrue(row['at'].endswith('+09:00'))
        self.assertIn('Google 계정', row['message'])
        log = self.client.base / 'disconnects.jsonl'
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('sensitive-secret', log.read_text())
        self.scenario('ok')
        self.client.connect()
        self.scenario('forbidden')
        with self.assertRaises(LedgerError) as e:
            self.client.answer('질문', '자료')
        self.assertEqual(e.exception.status, 409)
        self.assertFalse(self.client.status()['connected'])
        self.assertEqual(self.client.last_disconnect()['reason'], 'auth_rejected')
        self.scenario('ok')
        self.client.connect()
        self.client.disconnect()
        self.assertEqual(self.client.last_disconnect()['reason'], 'user')
        self.assertEqual(len(log.read_text().splitlines()), 3)
        self.assertNotIn('sensitive-secret', log.read_text())

    def test_keeps_login_when_only_subscription_or_model_check_fails(self):
        self.client.connect()
        profile = self.client._active()
        for attempt in range(2):
            self.scenario('free')
            with self.assertRaises(LedgerError) as e:
                self.client.answer('질문', '자료')
            self.assertEqual(e.exception.status, 409)
            self.assertIn('구독', e.exception.message)
            self.assertTrue(self.client.status()['connected'])
            self.assertEqual(self.client._active(), profile)
        self.assertFalse(any(m == 'session/prompt' for m, p in self.trace()))
        self.assertIsNone(self.client.last_disconnect())
        self.scenario('ok')
        self.assertEqual(self.client.answer('질문', '자료'), '공식 자료 답변')

    def test_denies_overlapping_process_and_invalid_persisted_pointer(self):
        with self.client._access():
            with self.assertRaises(LedgerError) as e:
                g.GeminiPlan(self.root).disconnect()
            self.assertEqual(e.exception.status, 429)
        self.client.pointer.write_text('../../another')
        with self.assertRaises(LedgerError) as e:
            self.client.status()
        self.assertEqual(e.exception.status, 503)

    def test_prefers_hydrogen_custom_system_prompt_and_lock_wait(self):
        self.scenario('neon-default')
        self.assertEqual(self.client.connect(), {'connected': True, 'plan': 'Google AI Pro'})
        restarted = g.GeminiPlan(self.root)
        self.assertEqual(restarted.answer('정해진 질문', '공개 자료'), '공식 자료 답변')
        new_calls = [p for m, p in self.trace() if m == 'session/new']
        self.assertEqual(new_calls[-1]['_meta']['antigravity']['systemPrompt']['append'], g.INSTRUCTIONS)
        set_calls = [p for m, p in self.trace() if m == 'session/set_config_option']
        self.assertEqual(set_calls[-1]['value'], 'gemini-4-hydrogen')

        custom_prompt = 'CUSTOM_MINIAPP_SYSTEM_PROMPT'
        self.assertEqual(restarted.answer_with_instructions(custom_prompt, '체크리스트 만들어줘'), '공식 자료 답변')
        new_calls = [p for m, p in self.trace() if m == 'session/new']
        self.assertEqual(new_calls[-1]['_meta']['antigravity']['systemPrompt']['append'], custom_prompt)

        import threading, time as _time
        queued = g.GeminiPlan(self.root, lock_timeout=2.0)
        with self.client._access():
            out = []
            th = threading.Thread(target=lambda: out.append(queued.answer_with_instructions(custom_prompt, '대기 후 응답')))
            th.start()
            _time.sleep(0.15)
        th.join(3)
        self.assertEqual(out, ['공식 자료 답변'])

        with self.client._access():
            with self.assertRaises(LedgerError) as err:
                queued.disconnect()
            self.assertEqual(err.exception.status, 429)

        # Stale workspace agent file inside profile/work/.agents MUST be purged by _prepare
        profile = self.client._active()
        stale_dir = profile / 'work' / '.agents' / 'agents'
        stale_dir.mkdir(parents=True, exist_ok=True)
        stale_md = stale_dir / f'{g.AGENT}.md'
        stale_md.write_text('제공된 공식 자료만 설명하세요.', encoding='utf-8')
        g._prepare(profile)
        self.assertFalse(stale_md.exists())
        self.assertNotIn('공식 자료', (profile / 'home' / '.gemini' / 'config' / 'agents' / f'{g.AGENT}.md').read_text(encoding='utf-8'))


@unittest.skipUnless(sys.platform == 'darwin' and g.AGY.is_file(), 'requires the signed optional Mac host CLI')
class InstalledCLI(unittest.TestCase):
    def test_real_agents_and_auth_boundary_offline(self):
        # This test cannot open a browser, contact a provider, use Keychain or prompt a model.
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory).resolve()
            home, work = g._prepare(profile)
            with patch.object(g, '_SEATBELT', g._SEATBELT + '(deny network-outbound (remote ip "*:*"))'):
                command = g._command(profile, False)
                agents = subprocess.check_output(command[:command.index('acp')] + ['agents'], cwd=work,
                    env={'HOME':str(home),'CFFIXED_USER_HOME':str(home),'PATH':'/usr/bin:/bin',
                         'TMPDIR':str(profile / 'tmp')}, text=True, timeout=10)
                self.assertEqual(agents.splitlines(), [g.AGENT])
                with g._client(profile) as peer, self.assertRaises(g._NeedsLogin) as e:
                    peer.call('session/new', {'cwd':str(work),'mcpServers':[]})
                self.assertEqual(e.exception.status, 409)
