"""Real service routes and ledger persistence for a private product search."""
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from ledger import Ledger
import test_service


class ProductSearchFlow(TestCase):
    setUp = test_service.Flow.setUp
    send = test_service.Flow.send
    pair = test_service.Flow.pair

    def submit(self, key='same-retry', query='무향 세제'):
        return self.send('POST', '/v1/product-searches', self.mobile['token'],
                         {'request_key': key, 'query': query})

    def test_search_query_stays_bound_to_both_tasks_and_is_hidden_from_discord(self):
        status, pair = self.submit(query='  무향 세제  ')
        self.assertEqual(status, 200)
        self.assertEqual(set(pair), {'coupang', 'toss'})
        self.assertEqual(self.submit(), (200, pair))
        self.assertEqual(self.submit(query='생수')[0], 409)
        self.assertEqual(self.send('POST', '/v1/shop-comparisons', self.mobile['token'],
                                   {'request_key':'same-retry'})[0], 200)
        for shop, task_id in pair.items():
            path = '/v1/tasks/' + task_id
            task = self.send('GET', path, self.mobile['token'])[1]
            self.assertEqual((task['product_query'], task['place']), ('무향 세제', shop))
            self.assertIn('검색', task['summary'])
            self.assertEqual(self.send('GET', path, self.dm['token'], remote=False)[1],
                             {'id':task_id,'state':'queued'})
        restarted = Ledger(self.db.path)
        claimed = restarted.claim()
        self.assertEqual((claimed['id'], claimed['product_query']), (pair['coupang'], '무향 세제'))
        from shopping import _native_result
        from ledger import LedgerError
        items = [{'name':'무향 세제 1L × 2개','price':9000}]
        with self.assertRaises(LedgerError):
            restarted.finish(claimed['id'], claimed['version'], *_native_result('coupang', items))
        for stage in ('foreground', 'query_verified', 'submitted'):
            self.assertTrue(restarted.record_search_progress(claimed['id'], claimed['version'], stage))
        restarted.finish(claimed['id'], claimed['version'],
                         *_native_result('coupang', items, product_query='무향 세제'))
        toss = restarted.claim()
        self.assertEqual((toss['id'], toss['comparison_previous_shop']), (pair['toss'], 'coupang'))
        principal = restarted.authenticate(self.mobile['token'])
        restarted.delete(principal, claimed['id'])
        self.assertEqual(self.submit()[0], 410)
        with sqlite3.connect(self.db.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM product_task_queries WHERE task_id=?',
                                        (claimed['id'],)).fetchone()[0], 0)

    def test_pending_search_cannot_be_completed_as_a_manual_daily_shelf(self):
        from shopping import OPEN, _android_guidance
        status, pair = self.submit()
        self.assertEqual(status, 200)
        owner = self.db.authenticate(self.mobile['token'])
        task = self.db.claim()
        self.assertTrue(self.db.finish(task['id'], task['version'],
            *_android_guidance('coupang', OPEN, product_query='무향 세제')))
        paused = self.db.get(owner, pair['coupang'])
        body = {'version': paused['version'], 'items': [{'name': '시험 세제', 'price': 8000}]}
        self.assertEqual(self.send('POST', '/v1/tasks/' + task['id'] + '/report-shop',
                                   self.mobile['token'], body)[0], 409)
        toss = self.db.claim()
        self.assertEqual(toss['id'], pair['toss'])
        self.assertNotIn('comparison_previous_shop', toss)

    def test_legacy_tasks_survive_search_schema_creation(self):
        old = self.db.create(self.db.authenticate(self.mobile['token']), 'legacy', 'android_shop','toss')
        with sqlite3.connect(self.db.path) as db:
            db.execute('DROP VIEW task_details')
            db.execute('DROP TABLE product_task_queries')
        reopened = Ledger(self.db.path)
        owner = reopened.authenticate(self.mobile['token'])
        self.assertEqual(reopened.get(owner, old['id']), old)
        self.assertEqual(self.submit()[0], 200)
        self.assertEqual(len(reopened.list_tasks(owner)), 3)

    def test_mobile_only_and_bounded_request_payloads(self):
        for path in ('/v1/product-searches', '/v1/product-searches/web'):
            payload = {'query':'공개 상품'}
            if path.endswith('searches'):
                payload['request_key'] = 'one'
            self.assertEqual(self.send('POST', path, body=payload)[0],401)
            self.assertEqual(self.send('POST', path, self.dm['token'],payload,remote=False)[0],403)
            for query in ('', 'a', 'a'*65, '전화번호 010-1234-5678', None, 42):
                self.assertEqual(self.send('POST',path,self.mobile['token'],{**payload,'query':query})[0],400)
            self.assertEqual(self.send('POST',path,self.mobile['token'],{**payload,'url':'https://example.org'})[0],400)
        self.assertEqual(self.send('GET','/v1/tasks',self.mobile['token'])[1]['tasks'], [])

    def test_web_lookup_completes_independently_of_phone(self):
        response = dict(source='시험 쇼핑몰', searched_at='2026-11-27T00:00:00Z', items=[], status='empty')
        with patch('product_web.search_web',return_value=response) as web:
            self.assertEqual(self.send('POST','/v1/product-searches/web',self.mobile['token'],
                                       {'query':'  생수  '}), (200, response))
            web.assert_called_once_with('생수')
        self.assertIsNone(self.db.claim())
