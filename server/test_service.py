"""Two mobile HTTPS clients and the actual DM command handler, without live Discord."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import errno
from functools import partial
import http.client
from ipaddress import ip_address
import json
from pathlib import Path
import shutil
import socket
import ssl
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ledger import Ledger
from service import _MobileHTTPServer, _bind_tls_listener, listener, work_one


def b64(value):
    return base64.b64encode(value).decode()


def tls_pair(directory):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'pobi-fixture')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address('127.0.0.1'))]),False)
            .sign(key,hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    path = directory/'fixture.pem'
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption())+pem)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(path)
    return server, ssl.create_default_context(cadata=pem.decode())


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder=Path(self.tmp.name)
        self.db=Ledger(folder/'ledger.sqlite')
        self.local=listener('127.0.0.1',0,self.db,threading.Event())
        server,self.trust=tls_pair(folder)
        self.remote=listener('127.0.0.1',0,self.db,threading.Event(),True,server,'1234567890')
        for service in [self.local,self.remote]:
            t=threading.Thread(target=partial(service.serve_forever,poll_interval=0.01),daemon=True)
            t.start()
            self.addCleanup(service.server_close)
            self.addCleanup(service.shutdown)
        self.key=ec.generate_private_key(ec.SECP256R1())
        spki=self.key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        self.mobile=self.pair('iOS fixture',b64(spki))
        self.other=self.pair('Android fixture')
        self.dm=self.db.create_device('소유자 DM','discord')

    def send(self,method,path,token=None,body=None,remote=True,headers=None):
        if remote:
            conn=http.client.HTTPSConnection('127.0.0.1',self.remote.server_port,context=self.trust,timeout=3)
        else:
            conn=http.client.HTTPConnection('127.0.0.1',self.local.server_port,timeout=3)
        h={'Content-Type':'application/json'}
        if token: h['Authorization']='Bearer '+token
        h.update(headers or {})
        try:
            conn.request(method,path,body=None if body is None else json.dumps(body).encode(),headers=h)
            res=conn.getresponse()
            return res.status,json.loads(res.read())
        finally:
            conn.close()

    def pair(self,label,pub=None):
        code=self.db.issue_pair_code()
        status,body=self.send('POST','/v1/pair',body={'code':code,'label':label,'approval_public_key':pub})
        self.assertEqual(status,200,body)
        return body

    def test_dining_access_is_private_and_uses_post(self):
        url = '/v1/dining/history'
        token = self.mobile['token']
        self.assertEqual(self.send('POST', url, body={})[0], 401)
        self.assertEqual(self.send('POST', url, self.dm['token'], {}, remote=False)[0], 403)
        self.assertEqual(self.send('GET', url, token)[0], 405)
        self.assertEqual(self.send('POST', '/v1/dining/auto-book', token, {})[0], 404)
        status, history = self.send('POST', url, token, {})
        self.assertEqual((status, history['reservations']), (200, []))
        self.assertEqual(self.send('POST', url, token, {'pad': 'x' * 4096})[0], 413)

    def test_contest_actions_require_paired_app_and_distinguish_review_from_submission(self):
        token = self.mobile['token']
        for name, read in [('dacon', 'files'), ('creative', 'list')]:
            base = '/v1/' + name + '/'
            self.assertEqual(self.send('GET', base + read)[0], 401)
            self.assertEqual(self.send('GET', base + read, self.dm['token'], remote=False)[0], 403)
            self.assertEqual(self.send('GET', base + read, token)[0], 200)
            self.assertEqual(self.send('POST', base + read, token, {})[0], 405)
            self.assertEqual(self.send('POST', base + 'send-all', token, {})[0], 404)
        (self.remote.dacon.inbox / 'review.csv').write_text('id,target\n1,1\n')
        base = '/v1/dacon/'
        payload = dict(filename='review.csv', contest_id='236111', team='test', kind='file')
        status, row = self.send('POST', base+'prepare', token, payload)
        self.assertEqual((status, row['state']), (200, 'prepared'))
        self.assertEqual(self.send('GET', base+'history', self.other['token'])[1]['submissions'], [])
        proof = dict(id=row['id'], approved=False, sha256=row['sha256'])
        self.assertGreaterEqual(self.send('POST', base+'submit', token, proof)[0], 400)
        self.assertEqual(self.send('GET', base+'history',token)[1]['submissions'][0]['state'], 'prepared')

    def test_artwork_draft_and_owner_evidence_via_https(self):
        token = self.mobile['token']
        base = '/v1/creative/'
        service = self.remote.creative
        (service.inbox / 'poster.png').write_bytes(b'example')
        call = []
        def draft(payload, paths):
            call.append([path.read_bytes() for path in paths])
        service.composer = draft
        _, data = self.send('GET', base+'list', token)
        payload = dict(organizer='test', notice='https://example.org/call/8',
                       recipient='entries@example.org', subject='creative entry', message='test',
                       closes_at=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
                       required_docs='', verified=True, request_id='b'*48,
                       files=[dict(data['files'][0],role='artwork')])
        for _ in range(2):
            status, row = self.send('POST', base+'compose', token, payload)
            self.assertEqual((status, row.get('state')), (200, 'draft'))
        self.assertEqual(call, [[b'example']])
        self.assertEqual(self.send('GET', base+'list', self.other['token'])[1]['entries'], [])
        for state, proof in [('sent','보낸 편지함 확인'), ('received','주최자 접수 안내 직접 확인')]:
            status, result = self.send('POST', base+'record', token, dict(id=row['id'],state=state,evidence=proof))
            self.assertEqual((status,result.get('state')), (200, state))

    def test_household_basket_access_is_owner_only(self):
        from uuid import uuid4
        base = '/v1/grocery/'
        token = self.mobile['token']
        directory = self.db.path.parent
        payload = {'id': str(uuid4()), 'title': '아침 장보기', 'usual':'coupang',
                   'deadline': (datetime.now(timezone.utc)+timedelta(hours=9)).isoformat(),
                   'items':[{'name':'우유','spec':'1L','quantity':2}]}
        self.assertEqual(self.send('GET',base+'list')[0],401)
        self.assertEqual(self.send('GET',base+'list',self.dm['token'],remote=False)[0],403)
        self.assertEqual(self.send('POST',base+'create',token,payload,headers={'Origin':'https://public.example'})[0],403)
        self.assertFalse((directory/'household-grocery.sqlite').exists())
        self.assertEqual(self.send('GET',base+'create',token)[0],405)
        self.assertEqual(self.send('POST',base+'fake',token,{})[0],404)
        self.assertEqual(self.send('GET',base+'list',token)[1], {'baskets':[]})
        self.assertEqual(self.send('POST',base+'create',token,{**payload,'raw_receipt':'개인 원문'})[0],400)
        code, basket = self.send('POST',base+'create',token,payload)
        self.assertEqual(code,200,basket)
        self.assertEqual(self.send('GET',base+'list',token,remote=False)[1]['baskets'][0]['id'],payload['id'])
        self.assertEqual(self.send('GET','/v1/repurchase/owner/drafts',token)[1],{'drafts':[]})
        self.assertEqual((directory/'household-grocery.sqlite').stat().st_mode & 0o077,0)

    def test_event_access_contract(self):
        base = '/v1/events/'
        token = self.mobile['token']
        self.assertEqual(self.send('GET', base+'list')[0], 401)
        self.assertEqual(self.send('GET', base+'list', self.dm['token'], remote=False)[0], 403)
        self.assertEqual(self.send('POST', base+'list', token, {})[0], 405)
        self.assertEqual(self.send('GET', base+'list', token)[0], 200)
        self.assertEqual(self.send('POST', base+'prepare', token, {'id':'fake', 'answers':'private'})[0], 400)
        self.assertEqual(self.send('POST', base+'authorize', token, {'id':'fake'})[0], 400)

    def test_repurchase_sample_isolated_from_account_and_survives_reload(self):
        token = self.mobile['token']
        base = '/v1/repurchase/'
        overview = base + 'sample/overview'
        self.assertEqual(self.send('GET', overview)[0], 401)
        self.assertEqual(self.send('GET', overview, self.dm['token'], remote=False)[0], 403)
        code, data = self.send('GET', overview, token)
        self.assertEqual(code, 200)
        selection = next(item for item in data['items'] if item['count'] == 2)
        key = selection['key']
        code, report = self.send('POST', base+'sample/compare', token, {'key':key})
        self.assertEqual(code, 200, report)
        self.assertEqual(self.send('POST', base+'sample/compare', token,
                                   {'key':key,'request_id':'f'*48})[0], 200)
        self.assertEqual(self.send('POST', base+'sample/compare', token,
                                   {'key':key,'request_id':'f'*48})[0], 200)
        recorded = self.send('GET', overview, token)[1]['items']
        self.assertEqual(next(i for i in recorded if i['key']==key)['uses'], 1)
        self.assertTrue(report['sample'])
        self.assertEqual({o['store']:o['total'] for o in report['offers']},
                         {'coupang':18000, 'naver':17500})
        self.assertEqual(self.send('GET', base+'owner/overview', token)[1]['items'], [])
        self.assertEqual(self.send('POST', base+'owner/compare', token, {'key':key})[0], 404)
        code, _ = self.send('POST', base+'sample/configure', token,
                            {'key':key,'action':'edit','name':'우리집 세제','quantity':3})
        self.assertEqual(code, 200)
        items = self.send('GET', overview, self.other['token'])[1]['items']
        self.assertIn('우리집 세제', [row['name'] for row in items])
        report = self.send('POST', base+'sample/compare', token, {'key':key})[1]
        self.assertTrue(all(o['total'] is None for o in report['offers']))
        self.assertEqual(self.send('POST', base+'sample/clear', token, {'store':'coupang'})[0],200)
        self.assertEqual(self.send('GET', overview, token)[1]['items'], [])
        self.assertEqual(self.send('POST', base+'sample/clear', token, {})[0],400)

    def test_creator_drafts_save_only_the_reviewed_snapshot_and_retry_once(self):
        token = self.mobile['token']
        path = '/v1/repurchase/sample/'
        owner = '/v1/repurchase/owner/'
        key = next(i['key'] for i in self.send('GET', path+'overview', token)[1]['items']
                   if i['count'] == 2)
        draft = self.send('POST', path+'compare', token, {'key':key})[1]['creator_preview']
        args = {'id': draft['id']}
        self.assertIn('예시', draft['reel'])
        self.assertIn('500원', draft['blog'])
        self.assertNotIn('19,800', draft['blog'])
        self.assertEqual(self.send('GET', path+'drafts', token)[1]['drafts'], [])
        self.send('POST', path+'configure', token, {'key':key,'action':'edit','quantity':3})
        self.assertIsNone(self.send('POST', path+'compare', token, {'key':key})[1]['creator_preview'])
        self.assertEqual(self.send('POST', owner+'save-draft', token, args)[0], 404)
        self.assertEqual(self.send('GET', path+'drafts', self.dm['token'], remote=False)[0], 403)
        with ThreadPoolExecutor(max_workers=3) as pool:
            codes = list(pool.map(lambda _: self.send('POST', path+'save-draft', token, args)[0], range(3)))
        self.assertEqual(codes, [200]*3)
        self.assertEqual(self.send('GET', path+'drafts', token, remote=False)[1]['drafts'], [draft])

    def test_reader_links_are_owner_issued_saved_and_revocable(self):
        from creator_drafts import import_pilot
        from reader_http import reader_listener
        from reader_store import ReaderStore
        from uuid import uuid4
        owner, token = '/v1/repurchase/owner/', self.mobile['token']
        body = {'id': import_pilot(self.db.path.parent)}
        link = owner + 'reader-link'
        self.assertEqual(self.send('POST', link, None, body)[0], 401)
        self.assertEqual(self.send('POST', link, self.dm['token'], body, remote=False)[0], 403)
        self.assertEqual(self.send('POST', link, token, body)[0], 409)
        self.assertEqual(self.send('POST', link, token, {'id':'f'*64})[0], 404)
        self.assertEqual(self.send('POST', link.replace('/owner/', '/sample/'), token, body)[0], 400)
        reader = ReaderStore(self.remote.repurchase.reader_database)
        srv = reader_listener(0, reader)
        self.addCleanup(srv.server_close)
        threading.Thread(target=partial(srv.serve_forever,poll_interval=0.01),daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.remote.repurchase.reader_origin = srv.reader_origin
        def published():
            code, stats = self.send('POST', link, token, body)
            self.assertEqual(code, 200, stats)
            return stats['url'].removeprefix(srv.reader_origin)
        def visit(method, path, payload=None):
            conn = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=3)
            try:
                conn.request(method, path, body=json.dumps(payload) if payload else None,
                             headers={'Origin':srv.reader_origin, 'Content-Type':'application/json'})
                resp = conn.getresponse()
                return resp.status, resp.read()
            finally:
                conn.close()
        page = published()
        self.assertEqual(published(), page)
        self.assertNotIn(body['id'], page)
        self.assertIn('24,800'.encode(), visit('GET', page)[1])
        self.assertEqual(visit('GET', owner+'drafts')[0], 404)
        self.assertEqual(self.send('GET', page, token)[0], 404)
        for kind in ('open','calculate','request'):
            event = {'kind':kind, 'event_id':str(uuid4())}
            if kind == 'request':
                event['product'] = '무향 세제'
            for _ in range(2):
                self.assertEqual(visit('POST', page+'/events', event)[0], 204)
        stats = self.send('GET', owner+'drafts', token)[1]['drafts'][0]['reader']
        self.assertEqual((stats['opens'], stats['calculations'], stats['requests']),
                         (1,1,[{'product':'무향 세제','count':1}]))
        closed = self.send('POST', owner+'reader-close', token, body)[1]
        self.assertIsNone(closed['url'])
        self.assertEqual(visit('GET', page)[0], 404)
        self.assertEqual(visit('POST', page+'/events',event)[0], 404)
        self.assertNotEqual(published(), page)
        self.assertEqual(reader.summaries()[body['id']]['opens'], 1)

    def test_creator_public_price_pair_remains_display_price(self):
        token = self.mobile['token']
        path = '/v1/repurchase/owner/display-preview'
        a = {'source':'텐바이텐','price':8000,
             'url':'https://www.10x10.co.kr/shopping/category_prd.asp?itemid=18'}
        b = {'source':'쿠팡','price':8000}
        body = {'title':'무향 세제 2개','day':'2026-11-27','first':a,'second':b}
        code, draft = self.send('POST', path, token, body)
        self.assertEqual(code, 200, draft)
        self.assertIn('같았어요', draft['reel'])
        self.assertIn(a['url'], draft['blog'])
        self.assertIn('배송비와 내 쿠폰은 주문서에서 확인', draft['blog'])
        for invalid in ({'day':'2026-11-31'}, {'second':a}, {'second':{**b,'price':False}},
                        {'first':{**a,'url':'https://private.example'}}, {'raw':'unused'}):
            self.assertEqual(self.send('POST', path, token, {**body, **invalid})[0], 400)
        self.assertEqual(self.send('POST', path, body=body)[0], 401)

    def test_owner_connector_receipts_and_checkout_never_enter_sample(self):
        from repurchase import comparison_key
        from zoneinfo import ZoneInfo
        owner = self.remote.repurchase
        today = datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat()
        owner.sync_orders([{'order_id':'local-fixture-order','store':'naver','status':'completed',
                            'date':today,'items':[{'product_id':'fixture-soap','name':'비누',
                            'option':'무향 100g','quantity':1,'paid':12500}]}])
        token = self.mobile['token']
        path = '/v1/repurchase/owner/'
        item, = self.send('GET', path+'overview',token)[1]['items']
        args = {'key':item['key'], 'request_id':'0'*48}
        # The unconnected app cannot fabricate a comparative price.
        empty = self.send('POST', path+'compare',token,args)[1]
        self.assertTrue(all(row['total'] is None for row in empty['offers']))
        def checkout(product, now):
            return [{'product_key':comparison_key(product),'store':store,'seller':seller,
                     'checked_at':now.isoformat(),'account_verified':True,'standalone':True,
                     'items_total':amount,'coupons':[],'shipping':0}
                    for store,seller,amount in [('coupang','C',12000),('naver','N',11000)]]
        owner.owner_offers = checkout
        report = self.send('POST', path+'compare',token,args)[1]
        self.assertFalse(report['sample'])
        self.assertIn('1,000원',report['summary'])
        self.assertEqual(self.send('GET',path+'overview',token)[1]['items'][0]['uses'],1)
        examples = self.send('GET','/v1/repurchase/sample/overview',token)[1]['items']
        self.assertNotIn(item['key'], [row['key'] for row in examples])

    def test_comparison_is_mobile_only_and_accepts_only_a_request_key(self):
        path = '/v1/shop-comparisons'
        body = {'request_key': 'fixture-key'}
        token = self.mobile['token']
        self.assertEqual(self.send('POST', path, body=body)[0], 401)
        self.assertEqual(self.send('POST', path, self.dm['token'], body, remote=False)[0], 403)
        self.assertEqual(self.send('POST', path + '?query=private', token, body)[0], 403)
        for invalid in ({}, {'request_key': None}, {'request_key': ''}, {'request_key': 'BAD KEY'},
                        {**body, 'query': 'private'}, {**body, 'comparison_previous_shop': 'coupang'}):
            self.assertEqual(self.send('POST', path, token, invalid)[0], 400, invalid)
        self.db.revoke(self.mobile['device_id'])
        self.assertEqual(self.send('POST', path, token, body)[0], 401)
        self.assertEqual(self.send('GET', '/v1/tasks', self.other['token'])[1]['tasks'], [])

    def test_comparison_replays_both_ids_across_clients_restart_and_deletion(self):
        path = '/v1/shop-comparisons'
        body = {'request_key': 'shared-key'}
        def request(token):
            return self.send('POST', path, token, body)
        single = self.send('POST', '/v1/tasks', self.mobile['token'],
                           {**body, 'kind': 'android_shop', 'place': 'coupang'})[1]
        with ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(request, [self.mobile['token'], self.other['token']] * 2))
        status, ids = replies[0]
        self.assertEqual(status, 200, ids)
        self.assertEqual(replies, [(200, ids)] * 4)
        self.assertEqual(set(ids), {'coupang', 'toss'})
        self.assertEqual(len({*ids.values(), single['id']}), 3)
        self.assertTrue(self.remote.wake.is_set())
        for shop, task_id in ids.items():
            task = self.send('GET', '/v1/tasks/' + task_id, self.other['token'])[1]
            self.assertEqual((task['kind'], task['place'], task['state']), ('android_shop', shop, 'queued'))
        self.remote.ledger = Ledger(self.db.path)
        self.assertEqual(request(self.other['token']), (200, ids))
        child = '/v1/tasks/' + ids['toss']
        self.assertEqual(self.send('POST', child + '/cancel', self.mobile['token'], {})[0], 200)
        self.assertEqual(self.send('DELETE', child, self.mobile['token'])[0], 200)
        self.assertEqual(request(self.mobile['token'])[0], 410)
        remaining = self.send('GET', '/v1/tasks', self.mobile['token'])[1]['tasks']
        self.assertEqual({t['id'] for t in remaining}, {single['id'], ids['coupang']})

    def test_interrupted_second_insert_rolls_back_both_tasks_and_keys(self):
        path, token, body = '/v1/shop-comparisons', self.mobile['token'], {'request_key': 'retry'}
        with sqlite3.connect(self.db.path) as db:
            db.execute("""CREATE TRIGGER interrupt_second BEFORE INSERT ON tasks WHEN NEW.place='toss'
                          BEGIN SELECT RAISE(ABORT, 'fixture interruption'); END""")
        with self.assertLogs(level='ERROR'):
            self.assertEqual(self.send('POST', path, token, body)[0], 500)
        with sqlite3.connect(self.db.path) as db:
            for table in ('requests', 'tasks'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)
            db.execute('DROP TRIGGER interrupt_second')
        self.assertEqual(self.send('POST', path, token, body)[0], 200)

    def test_only_claimed_linked_toss_after_native_success_carries_previous_shop(self):
        from shopping import PRIVATE, _native_result
        owner = self.db.authenticate(self.mobile['token'])
        items = [{'name': '사과', 'price': 2800}]
        for first_result in ('native', 'manual', 'cancelled'):
            with self.subTest(first_result=first_result):
                status, ids = self.send('POST', '/v1/shop-comparisons', self.mobile['token'],
                                        {'request_key': first_result})
                self.assertEqual(status, 200, ids)
                # Simulate a backwards clock between the two inserts. Creation order still holds.
                with sqlite3.connect(self.db.path) as db:
                    db.execute("UPDATE tasks SET created_at=0 WHERE id=?", (ids['toss'],))
                first = self.db.claim()
                self.assertEqual(first['id'], ids['coupang'])
                self.assertNotIn('comparison_previous_shop', first)
                if first_result == 'native':
                    outcome = _native_result('coupang', items)
                    self.assertTrue(self.db.finish(first['id'], first['version'], *outcome))
                elif first_result == 'manual':
                    self.assertTrue(self.db.finish(first['id'], first['version'], *PRIVATE))
                    paused = self.db.get(owner, first['id'])
                    self.db.report_shop(owner, first['id'], paused['version'], items)
                else:
                    self.db.action(owner, first['id'], 'cancel', first['version'])
                second = self.db.claim()
                self.assertEqual(second['id'], ids['toss'])
                self.assertEqual(second.get('comparison_previous_shop'), 'coupang' if first_result == 'native' else None)
                self.assertNotIn('comparison_previous_shop', self.db.get(owner, second['id']))
                self.db.action(owner, second['id'], 'cancel', second['version'])
        self.db.create(owner, 'standalone', 'android_shop', 'toss')
        self.assertNotIn('comparison_previous_shop', self.db.claim())

    def test_chat_routes_require_mobile_and_never_forward_raw_text(self):
        from unittest.mock import Mock
        chat = Mock()
        self.remote.chat = self.local.chat = chat
        path = '/v1/chat/answer'
        body = {'topic': 'contests', 'intent': 'first'}
        self.assertEqual(self.send('POST', path, body=body)[0], 401)
        self.assertEqual(self.send('POST', path, self.dm['token'], body, remote=False)[0], 403)
        chat.answer.assert_not_called()
        self.assertEqual(self.send('POST', path, self.mobile['token'], {**body,'text':'private fixture'})[0], 400)
        chat.answer.assert_not_called()
        chat.answer.return_value = '공식 일정 답변'
        self.assertEqual(self.send('POST', path, self.mobile['token'], body), (200, {'answer':'공식 일정 답변'}))
        chat.answer.assert_called_once_with(body)
        chat.status.return_value = {'connected':True, 'pending':False}
        self.assertTrue(self.send('GET','/v1/chat/plan',self.mobile['token'])[1]['connected'])
        self.assertEqual(self.send('POST','/v1/chat/connect',self.mobile['token'],{'key':'bad'})[0],400)
        chat.connect.assert_not_called()
        chat.connect.return_value = {'pending':True,'connected':False}
        self.assertTrue(self.send('POST','/v1/chat/connect',self.mobile['token'],{})[1]['pending'])
        chat.disconnect.return_value = {'connected':False, 'revocationConfirmed':True}
        self.assertFalse(self.send('POST','/v1/chat/disconnect',self.mobile['token'],{})[1]['connected'])

    def test_gemini_route_preserves_pairing_roles_and_never_falls_back_to_chatgpt(self):
        from unittest.mock import Mock
        gemini, gpt = Mock(), Mock()
        self.remote.gemini = self.local.gemini = gemini
        self.remote.chat = self.local.chat = gpt
        root = '/v1/chat/gemini/'
        prompt = {'topic': 'connection', 'intent': 'explain'}
        for action, method in [('answer','POST'), ('plan','GET'), ('connect','POST'), ('disconnect','POST')]:
            self.assertEqual(self.send(method, root + action, body={})[0], 401)
            self.assertEqual(self.send(method, root + action, self.dm['token'], {}, remote=False)[0], 403)
        gemini.answer.return_value = '제미나이 시험 답변'
        self.assertEqual(self.send('POST', root + 'answer', self.mobile['token'], prompt),
                         (200, {'answer': '제미나이 시험 답변'}))
        gemini.answer.assert_called_once_with(prompt)
        self.assertEqual(self.send('POST', root + 'answer', self.mobile['token'], {**prompt, 'text':'개인 초안'})[0],400)
        gemini.status.return_value = {'connected': False, 'pending': False}
        self.assertFalse(self.send('GET', root + 'plan', self.mobile['token'])[1]['connected'])
        gemini.connect.return_value = {'connected': False, 'pending': True}
        status, body = self.send('POST', root + 'connect', self.mobile['token'], {})
        self.assertEqual(status, 409)
        self.assertIn('맥 앞에서', body['error'] if 'error' in body else str(body))
        gemini.connect.assert_not_called()
        self.assertTrue(self.send('POST', root + 'connect', self.mobile['token'], {}, remote=False)[1]['pending'])
        gemini.connect.assert_called_once_with()
        gemini.disconnect.return_value = {'connected': False}
        self.assertFalse(self.send('POST', root + 'disconnect', self.mobile['token'], {})[1]['connected'])
        self.assertEqual(self.send('POST','/v1/chat/unknown/answer',self.mobile['token'],prompt)[0],404)
        self.assertFalse(gpt.mock_calls)

    def test_free_chat_routes_enforce_mobile_role_consent_and_keep_closed_answer_strict(self):
        from unittest.mock import Mock
        gpt, gemini = Mock(), Mock()
        self.remote.chat = self.local.chat = gpt
        self.remote.gemini = self.local.gemini = gemini
        valid = {'prompt': '오늘 저녁 뭐 먹지?', 'history': [{'role': 'user', 'text': '안녕'}], 'confirm_external': True}
        for root in ('/v1/chat/', '/v1/chat/gemini/'):
            self.assertEqual(self.send('POST', root + 'free', body=valid)[0], 401)
            self.assertEqual(self.send('POST', root + 'free', self.dm['token'], valid, remote=False)[0], 403)
            self.assertEqual(self.send('POST', root + 'free', self.mobile['token'], {'prompt': '안녕'})[0], 400)
            self.assertEqual(self.send('POST', root + 'free', self.mobile['token'],
                                       {**valid, 'confirm_external': False})[0], 400)
            self.assertEqual(self.send('POST', root + 'free', self.mobile['token'],
                                       {**valid, 'prompt': '내 비밀번호 알려줘'})[0], 400)
            self.assertEqual(self.send('POST', root + 'answer', self.mobile['token'],
                                       {'topic': 'contests', 'intent': 'first', 'prompt': '우회'})[0], 400)
        gpt.answer_free.assert_not_called()
        gemini.answer_free.assert_not_called()
        gpt.answer_free.return_value = 'ChatGPT 자유 응답'
        gemini.answer_free.return_value = 'Gemini 자유 응답'
        self.assertEqual(self.send('POST', '/v1/chat/free', self.mobile['token'], valid),
                         (200, {'answer': 'ChatGPT 자유 응답'}))
        self.assertEqual(self.send('POST', '/v1/chat/gemini/free', self.mobile['token'], valid),
                         (200, {'answer': 'Gemini 자유 응답'}))
        gpt.answer_free.assert_called_once_with(valid)
        gemini.answer_free.assert_called_once_with(valid)

    def test_readiness_route_requires_mobile_role_and_hides_secrets(self):
        from unittest.mock import Mock
        gpt, gemini = Mock(), Mock()
        gpt.status.return_value = {'connected': False}
        gemini.status.return_value = {'connected': True, 'plan': 'Google AI Ultra'}
        self.remote.chat = self.local.chat = gpt
        self.remote.gemini = self.local.gemini = gemini

        self.assertEqual(self.send('GET', '/v1/readiness')[0], 401)
        self.assertEqual(self.send('GET', '/v1/readiness', self.dm['token'], remote=False)[0], 403)
        with patch.dict('os.environ', {'POBI_TAGO_SERVICE_KEY': 'SUPER-SECRET-TAGO'}), \
                patch('readiness._probe_openclaw', return_value=True), \
                patch('readiness._probe_adb_serials', return_value=[]):
            status, body = self.send('GET', '/v1/readiness', self.mobile['token'])
        self.assertEqual(status, 200)
        items = body['items']
        by_id = {item['id']: item for item in items}
        self.assertTrue(by_id['gemini']['ready'])
        self.assertTrue(by_id['tago_rail']['ready'])
        self.assertNotIn('SUPER-SECRET-TAGO', repr(body))

    def test_train_search_is_mobile_only_bounded_and_read_only(self):
        day = (datetime.now(timezone(timedelta(hours=9))) + timedelta(days=1)).date()
        body = {'day':day.isoformat(), 'start':480, 'end':540, 'origin':'부산', 'destination':'서울'}
        def request(data):
            return self.send('POST','/v1/rail/trains',self.mobile['token'],data)
        self.assertEqual(self.send('POST','/v1/rail/trains',body=body)[0],401)
        self.assertNotEqual(self.send('POST','/v1/rail/trains',self.dm['token'],body,remote=False)[0],200)
        with patch.dict('os.environ',{},clear=True), patch('railway.fetch_page') as fetch:
            for changes in ({'day':'bad'}, {'day':'2000-01-01'}, {'start':True}, {'start':900},
                            {'start':-1}, {'end':1440}, {'reserve':True}, {'origin':'서울'}, {'origin':'모름'}, {'destination':[]}):
                self.assertEqual(request({**body,**changes})[0],400,changes)
            self.assertEqual(request(body)[0],503)
            fetch.assert_not_called()
        stamp = day.strftime('%Y%m%d')
        row = {'depplacename':'부산','arrplacename':'서울','depplandtime':stamp+'081000',
               'arrplandtime':stamp+'114000','traingradename':'KTX','trainno':'037'}
        response = {'header':{'resultCode':'00'},'body':{'totalCount':1,'items':{'item':row}}}
        with patch.dict('os.environ',{'POBI_TAGO_SERVICE_KEY':'fixture'}), \
                patch('railway.fetch_page',return_value=response) as fetch:
            status,data=request(body)
            self.assertEqual(status,200,data)
            self.assertEqual(data, {**body,
                                    'trains':[{'grade':'KTX','number':'037','departure':'08:10',
                                               'arrival':'11:40','arrival_day':day.isoformat()}]})
            fetch.assert_called_once_with(day,'fixture','부산','서울')
            fetch.side_effect = TimeoutError()
            self.assertEqual(request(body)[0],502)
        self.assertEqual(self.send('GET','/v1/tasks',self.mobile['token'])[1]['tasks'],[])

    def test_home_check_requires_current_mobile_pause_and_does_not_resume_work(self):
        from executors import ANDROID_HANDOFF
        token = self.other['token']
        for kind, place in (('android_place', '서울역'), ('android_shop', 'toss')):
            _, task = self.send('POST', '/v1/tasks', token,
                                {'request_key':'device-handoff-'+kind,'kind':kind,'place':place})
            path = '/v1/tasks/' + task['id']
            def request(body, key=token, remote=True):
                return self.send('POST', path + '/home-check', key, body, remote=remote)
            with patch('service.android_home_proof', return_value=None) as probe:
                self.assertEqual(request({'version':1})[0], 409)
                self.assertTrue(work_one(self.db, lambda *a, **kw: ANDROID_HANDOFF))
                self.assertEqual(request({'version':3}, self.dm['token'], False)[0], 403)
                for value in (None, True, '3', 2):
                    self.assertEqual(request({'version':value})[0], 409)
                probe.assert_not_called()
                self.assertEqual(request({'version':3})[0], 409)
                probe.assert_called_once()
                probe.return_value = 'f' * 32
                self.assertEqual(request({'version':3}), (200, {'proof':'f' * 32}))
                self.assertEqual(self.send('GET', path, token)[1]['state'], 'needs_user')
                if kind == 'android_shop':
                    self.assertEqual(self.send('GET', path, self.dm['token'], remote=False),
                                     (200, {'id': task['id'], 'state':'needs_user'}))
                self.assertEqual(self.send('POST', path + '/cancel', token, {'version':3})[0], 200)
                self.assertEqual(request({'version':3})[0], 409)

    def test_slow_tls_handshake_does_not_block_a_second_phone(self):
        with socket.create_connection(('127.0.0.1', self.remote.server_port), timeout=3):
            self.assertEqual(self.send('GET', '/health')[0], 200)

    @patch.dict('os.environ', {'POBI_IOS_AX_PROBE':'0'})
    def test_shop_manual_report_binds_pause_version_and_keeps_details_in_registered_apps(self):
        token = self.mobile['token']
        device = self.other['token']
        dm = self.dm['token']
        request = {'request_key': 'offers', 'kind': 'ios_shop', 'place': 'toss'}
        status, receipt = self.send('POST', '/v1/tasks', dm, request, remote=False)
        self.assertEqual((200, {'id': receipt['id'], 'state': 'queued'}), (status, receipt))
        path = '/v1/tasks/' + receipt['id']
        url = path + '/report-shop'
        items = [{'name': '면 수건', 'price': 12900}]

        def report(version, **kw):
            return self.send('POST', url, device, {'version': version, 'items': items, **kw})

        self.assertEqual(report(1)[0], 409)
        self.assertTrue(work_one(self.db))
        first = self.send('GET', path, token)[1]
        self.assertEqual('needs_user', first['state'])
        self.assertTrue(first['detail'])
        self.assertEqual(self.send('GET', path, dm, remote=False),
                         (200, {'id': receipt['id'], 'state': 'needs_user'}))
        v = first['version']
        status, error = self.send('POST', url, dm, {'version': v, 'items': items}, remote=False)
        self.assertEqual(status, 403)
        self.assertEqual(set(error), {'error'})
        for marker in ('toss', '토스', 'ios_shop', '면 수건', '12900', first['detail']):
            self.assertNotIn(marker, error['error'])
        self.assertEqual(self.send('POST', url, None, {'version': v, 'items': items})[0], 401)
        self.assertEqual(self.send('POST', url, device, {'items': items})[0], 400)
        for wrong_version in (None, True, str(v), v - 1):
            self.assertEqual(report(wrong_version)[0], 409)
        self.assertEqual(report(v, unrecognized='private-data')[0], 400)
        for invalid in (None, [], items * 4, {'name': 'private-data', 'price': 1},
                        [{'name': 'private-data', 'price': True}], [{'name':'면 수건', 'price':12900, 'raw':'private-data'}]):
            status, error = report(v, items=invalid)
            self.assertEqual(status, 400)
            self.assertNotIn('private-data', error['error'])
        self.assertNotIn(b'private-data', self.db.path.read_bytes())
        self.assertEqual(self.send('POST', path + '/resume', device, {'version': v})[0], 200)
        self.assertTrue(work_one(self.db))
        self.assertEqual(report(v)[0], 409)
        v = self.send('GET', path, token)[1]['version']
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: report(v)[0], range(2)))
        self.assertCountEqual([200, 409], responses)
        task = self.send('GET', path, token)[1]
        self.assertEqual((v + 1, 'succeeded', None), (task['version'], task['state'], task['detail']))
        self.assertIn('사용자 확인', task['result'])
        self.assertIn('면 수건', task['result'])
        self.assertEqual(self.send('GET', path, device), (200, task))
        public_receipt = {'id': receipt['id'], 'state': 'succeeded'}
        self.assertEqual(self.send('GET', path, dm, remote=False), (200, public_receipt))
        self.assertEqual(self.send('GET', '/v1/tasks', dm, remote=False)[1], {'tasks': [public_receipt]})
        self.assertEqual(self.send('POST', '/v1/tasks', dm, request, remote=False), (200, public_receipt))

    def test_cancelled_shop_worker_releases_phone_only_after_its_runner_returns(self):
        token = self.mobile['token']
        def create(key, kind, place):
            status, task = self.send('POST', '/v1/tasks', token, {'request_key':key, 'kind':kind, 'place':place})
            self.assertEqual(status, 200)
            return '/v1/tasks/' + task['id']
        first = create('shop', 'android_shop', 'coupang')
        second = create('next', 'android_place', '서울역')
        started, release = threading.Event(), threading.Event()
        observations = []
        def reader(_task, *, is_current):
            started.set()
            observations.append((release.wait(timeout=5), is_current()))
            return 'failed', None, '조회 결과를 확인할 수 없습니다.'
        other_worker = Ledger(self.db.path)
        with ThreadPoolExecutor(1) as pool:
            previous = pool.submit(work_one, self.db, reader)
            try:
                self.assertTrue(started.wait(timeout=3))
                running = self.send('GET', first, token)[1]
                self.assertEqual(self.send('POST', first + '/cancel', token, {'version':running['version']})[0], 200)
                self.assertFalse(work_one(other_worker, lambda *_a, **_kw: ('failed', None, None)))
                self.assertEqual('queued', self.send('GET', second, token)[1]['state'])
            finally:
                release.set()
            self.assertTrue(previous.result())
        self.assertEqual([(True, False)], observations)
        from executors import ANDROID_BUSY
        self.assertTrue(work_one(other_worker, lambda *_a, **_kw: ANDROID_BUSY))
        self.assertEqual('needs_user', self.send('GET', second, token)[1]['state'])
        self.assertEqual('cancelled', self.send('GET', first, token)[1]['state'])

    def test_dm_to_registered_phones_and_restart(self):
        script = """
const fs=require('node:fs'), {createSurface,client}=require(process.argv[1]);
const {port,key}=JSON.parse(fs.readFileSync(0,'utf8'));let token, last;
const setup=()=>createSurface({ownerId:'12345',key,request:client(port,key),panel:async(_c,_o,t)=>{token=t}});
const command={channel:'discord',from:'discord:12345',to:'user:12345',channelId:'discord',
  accountId:'default',senderId:'12345',isAuthorizedSender:true,args:'내일열차'};
(async()=>{
  await setup().command.handler(command);
  const ctx={channel:'discord',senderId:'12345',accountId:'default',auth:{isAuthorizedSender:true},
    conversationId:'user:12345',interaction:{namespace:'pobitask',kind:'button',payload:token},
    respond:{followUp:async({text})=>{last=text}}};
  await Promise.all([setup().interactiveHandler.handler(ctx),setup().interactiveHandler.handler(ctx)]);
  if(!last || !last.includes('접수')) throw Error('unconfirmed');
})().catch(()=>process.exitCode=1);
"""
        plugin=Path(__file__).resolve().parent.parent/'discord/index.cjs'
        result=subprocess.run([shutil.which('node'),'-e',script,str(plugin)],
                              input=json.dumps({'port':self.local.server_port,'key':self.dm['token']}),
                              text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0)
        def items(device): return self.send('GET','/v1/tasks',device['token'])[1]['tasks']
        jobs=items(self.mobile)
        self.assertEqual(len(jobs),1)
        self.assertEqual(jobs,items(self.other))
        job=jobs[0]
        day=job['place'].replace('-','')
        response={'header':{'resultCode':'00'},'body':{'totalCount':1,'items':{'item':{
            'depplacename':'서울','arrplacename':'부산','depplandtime':day+'080500','arrplandtime':day+'104000'}}}}
        with patch.dict('os.environ',{'POBI_TAGO_SERVICE_KEY':'temporary-fixture'}),patch('railway.fetch_page',return_value=response):
            self.assertTrue(work_one(self.db))
        self.db.recover()
        jobs=items(self.other)
        self.assertEqual(jobs[0]['state'],'succeeded')
        self.assertIn('08:05 출발',jobs[0]['result'])
        self.assertEqual(items(self.mobile),jobs)
        self.assertEqual(self.send('GET','/v1/tasks',self.dm['token'],remote=False)[1]['tasks'],jobs)

    def test_real_signature_two_simultaneous_approvals_one_receipt(self):
        token=self.mobile['token']
        status,job=self.send('POST','/v1/tasks',token,{'request_key':'mock','kind':'mock_order'})
        self.assertEqual(status,200)
        path='/v1/tasks/'+job['id']
        status,pub=self.send('GET',path,self.dm['token'],remote=False)
        self.assertEqual(set(pub),{'id','state'})
        v={'version':job['version']}
        challenge=self.send('POST',path+'/challenge',token,v)[1]['challenge']
        sign=self.key.sign(challenge.encode(),ec.ECDSA(hashes.SHA256()))
        payload=dict(v,challenge=challenge,signature=b64(sign))
        with ThreadPoolExecutor(2) as pool:
            responses=list(pool.map(lambda _:self.send('POST',path+'/approve',token,payload)[0],range(2)))
        self.assertIn(200,responses)
        self.assertEqual(self.send('GET',path,self.other['token'])[1]['state'],'succeeded')
        self.assertEqual(len(self.send('GET','/v1/tasks',token)[1]['tasks']),1)
        import sqlite3
        with sqlite3.connect(self.db.path) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM mock_receipts').fetchone()[0],1)

    def test_role_token_revoke_and_minimal_projection(self):
        token=self.mobile['token']
        self.assertEqual(self.send('GET','/v1/tasks',self.dm['token'])[0],403)
        self.assertEqual(self.send('GET','/v1/tasks')[0],401)
        self.assertEqual(self.send('GET','/v1/tasks',token,headers={'Origin':'https://example.org'})[0],403)
        self.assertEqual(self.send('GET','/v1/assistant',token)[1]['url'],'https://discord.com/channels/@me/1234567890')
        self.assertEqual(self.send('POST','/v1/devices/'+self.other['device_id']+'/revoke',token,{})[0],200)
        self.assertEqual(self.send('GET','/v1/tasks',self.other['token'])[0],401)
        self.assertNotEqual(self.send('POST','/v1/devices/'+self.dm['device_id']+'/revoke',token,{})[0],200)
        self.assertEqual(len(self.send('GET','/v1/devices',token)[1]['devices']),2)
        self.assertEqual(self.send('POST','/v1/tasks',token,{'kind':'user text','request_key':'z'})[0],400)

    def test_invalid_evidence_or_exception_cannot_wedge_queue(self):
        token = self.mobile['token']
        def interrupted(*_args, **_kwargs):
            raise RuntimeError('unverified-private-data')
        for kind, place in (('web_place', '서울역'), ('android_shop', 'coupang')):
            for i, runner in enumerate((lambda *_a, **_kw: ('succeeded', 'unverified-private-data', ''), interrupted)):
                _, job = self.send('POST', '/v1/tasks', token,
                                   {'kind':kind, 'place':place, 'request_key':f'{kind}-{i}'})
                if runner is interrupted:
                    with self.assertLogs(level='ERROR') as logs:
                        self.assertTrue(work_one(self.db, runner))
                    self.assertNotIn('unverified-private-data', '\n'.join(logs.output))
                else:
                    self.assertTrue(work_one(self.db, runner))
                path = '/v1/tasks/' + job['id']
                self.assertEqual(self.send('GET', path, token)[1]['state'], 'failed')
                if kind == 'android_shop':
                    self.assertEqual(self.send('GET', path, self.dm['token'], remote=False),
                                     (200, {'id':job['id'], 'state':'failed'}))
                self.assertNotIn(b'unverified-private-data', self.db.path.read_bytes())

    def test_openclaw_memory_watch_and_steer_routes(self):
        token = self.mobile['token']
        dm_token = self.dm['token']

        # Memory prefs & recent flush
        st_prefs, prefs_body = self.send('GET', '/v1/memory/prefs', token)
        self.assertEqual(st_prefs, 200)
        self.assertEqual(prefs_body['prefs']['favorite_bus']['origin'], '강릉')
        self.assertEqual(prefs_body['prefs']['favorite_bus']['destination'], '서울')

        st_upd, upd_body = self.send('POST', '/v1/memory/prefs', token, {
            'favorite_bus': {'origin': '강릉', 'destination': '서울', 'weekday': '금요일', 'time': '18:00', 'party': 2},
        })
        self.assertEqual(st_upd, 200)
        self.assertEqual(upd_body['prefs']['favorite_bus']['party'], 2)

        # Discord local access allowed for GET /v1/memory/prefs, remote blocked (403).
        self.assertEqual(self.send('GET', '/v1/memory/prefs', dm_token, remote=False)[0], 200)
        self.assertEqual(self.send('GET', '/v1/memory/prefs', dm_token, remote=True)[0], 403)
        self.assertEqual(self.send('POST', '/v1/memory/prefs', dm_token, {'dining_party': 1}, remote=False)[0], 403)

        # Watches CRUD + Discord local create/list
        st_wc, created = self.send('POST', '/v1/watches/create', dm_token, {'preset': 'favorite_bus'}, remote=False)
        self.assertEqual(st_wc, 200)
        self.assertEqual(created['origin'], '강릉')
        st_wl, listed = self.send('GET', '/v1/watches/list', token)
        self.assertEqual(st_wl, 200)
        self.assertEqual(len(listed['watches']), 1)

        st_wt, toggled = self.send('POST', '/v1/watches/toggle', token, {'id': created['id'], 'paused': True})
        self.assertEqual(st_wt, 200)
        self.assertEqual(toggled['state'], 'paused')
        self.assertEqual(self.send('POST', '/v1/watches/delete', token, {'id': created['id']})[0], 200)

        # Web session live steer
        st_steer, steer_body = self.send('POST', '/v1/web-session/steer', token, {'note': '18시 30분 우등 확인'})
        self.assertEqual(st_steer, 200)
        self.assertTrue(steer_body['queued'])

        # OpenClaw chat plan endpoint
        st_claw, claw_body = self.send('GET', '/v1/chat/openclaw/plan', token)
        self.assertEqual(st_claw, 200)
        self.assertIn('connected', claw_body)

    def test_tailscale_head_health_and_large_receipt_body_allowed(self):
        token = self.mobile['token']

        # HEAD /health -> 200 with Content-Length and empty body; HEAD other -> 405; Origin -> 403
        conn = http.client.HTTPSConnection('127.0.0.1', self.remote.server_port, context=self.trust, timeout=3)
        try:
            conn.request('HEAD', '/health')
            r_head = conn.getresponse()
            body = r_head.read()
            self.assertEqual(r_head.status, 200)
            self.assertEqual(body, b'')
            self.assertTrue(int(r_head.getheader('Content-Length') or '0') > 0)

            conn.request('HEAD', '/v1/models', headers={'Authorization': 'Bearer ' + token})
            r_other = conn.getresponse()
            r_other.read()
            self.assertEqual(r_other.status, 405)

            conn.request('HEAD', '/health', headers={'Origin': 'https://evil.example'})
            r_origin = conn.getresponse()
            r_origin.read()
            self.assertEqual(r_origin.status, 403)
        finally:
            conn.close()

        # >99KB (150KB) JSON payload on /v1/receipts/parse must succeed (regression for 5-digit Content-Length bug)
        big_text = '테스트 영수증\n합계 24,000원\n' + ('김밥 4,000원\n' * 8500)
        self.assertGreater(len(big_text.encode('utf-8')), 100_000)
        st_parse, parsed = self.send('POST', '/v1/receipts/parse', token, {'text': big_text})
        self.assertEqual(st_parse, 200)
        self.assertEqual(parsed.get('total_krw'), 24000)

        # Default 4KB endpoint still rejects >4096 bytes with 413
        self.assertEqual(self.send('POST', '/v1/dining/history', token, {'pad': 'x' * 4096})[0], 413)

    def test_bind_tls_listener_retries_on_eaddrnotavail_and_suppresses_quiet_tls_errors(self):
        attempts = {'count': 0}
        sleeps = []

        def flaky_factory():
            attempts['count'] += 1
            if attempts['count'] < 3:
                raise OSError(errno.EADDRNOTAVAIL, 'Can\'t assign requested address')
            return 'bound-server'

        self.assertEqual(
            _bind_tls_listener(flaky_factory, retry_seconds=10.0, interval=0.5, sleep_fn=sleeps.append),
            'bound-server',
        )
        self.assertEqual(attempts['count'], 3)
        self.assertEqual(sleeps, [0.5, 0.5])

        # Suppress ssl.SSLError without delegating to noisy stderr traceback
        srv = _MobileHTTPServer.__new__(_MobileHTTPServer)
        with patch('service.ThreadingHTTPServer.handle_error') as super_err:
            try:
                raise ssl.SSLError('tlsv1 alert unknown ca')
            except ssl.SSLError:
                srv.handle_error(None, ('100.64.0.10', 12345))
            super_err.assert_not_called()
