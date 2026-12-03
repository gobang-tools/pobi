"""Exercise mobile-visible observations across attempts, cancellations and service restarts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import sqlite3
import threading
from unittest import TestCase
from unittest.mock import patch

from ledger import Ledger, LedgerError
from service import work_one
from shopping import _native_result
import test_service


class SearchProgress(TestCase):
    setUp = test_service.Flow.setUp
    send = test_service.Flow.send
    pair = test_service.Flow.pair

    def start(self):
        self.owner = self.db.authenticate(self.mobile['token'])
        self.ids = self.db.create_shop_comparison(self.owner, 'soap', query='무향 세제')
        self.path = '/v1/tasks/' + self.ids['coupang']
        return self.ids['coupang']

    def read(self):
        code, task = self.send('GET', self.path, self.mobile['token'])
        self.assertEqual(code, 200)
        return task

    def test_live_progress_survives_cancellation_but_cannot_be_extended_or_leaked(self):
        task_id = self.start()
        started, release = threading.Event(), threading.Event()
        accepted = []

        def device(task, *, is_current, report_progress):
            accepted.append(report_progress('foreground'))
            started.set()
            if release.wait(3):
                accepted.append(report_progress('query_verified'))
            return _native_result('coupang', [{'name':'무향 세제','price':9000}], product_query='무향 세제')

        self.assertEqual(self.read()['search_progress'], [])
        with patch('service.execute', device), ThreadPoolExecutor(1) as pool:
            job = pool.submit(work_one, self.db)
            try:
                self.assertTrue(started.wait(3))
                seen = self.read()['search_progress']
                self.assertEqual([e['stage'] for e in seen], ['foreground'])
                self.assertEqual(set(seen[0]), {'stage','at'})
                self.assertIsNotNone(datetime.fromisoformat(seen[0]['at']).utcoffset())
                self.assertEqual(self.send('GET', self.path, self.dm['token'], remote=False)[1],
                                 {'id':task_id,'state':'running'})
                self.assertEqual(self.send('POST', self.path + '/cancel', self.mobile['token'], {})[1]['search_progress'], seen)
            finally:
                release.set()
            self.assertTrue(job.result())
        self.assertEqual(accepted, [True, False])
        self.assertEqual((self.read()['state'], self.read()['search_progress']), ('cancelled', seen))
        self.assertEqual(self.send('DELETE', self.path, self.mobile['token'])[0], 200)
        with sqlite3.connect(self.db.path) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM product_search_progress').fetchone()[0], 0)

    def test_progress_in_order_per_attempt_and_validated_count_in_final_transaction(self):
        task_id = self.start()
        version = self.db.claim()['version']
        def record(stage):
            return self.db.record_search_progress(task_id, version, stage)
        self.assertFalse(record('query_verified'))
        self.assertFalse(record('raw screen text'))
        self.assertFalse(record('results_read'))
        self.assertTrue(record('foreground'))
        first = self.read()['search_progress']
        self.assertTrue(record('foreground'))
        self.assertEqual(self.read()['search_progress'], first)
        self.db.recover()
        self.assertFalse(record('query_verified'))
        after_restart = Ledger(self.db.path).get(self.owner, task_id)
        self.assertEqual(after_restart['search_progress'], first)
        self.db.action(self.owner, task_id, 'resume', after_restart['version'])
        self.assertEqual(self.read()['search_progress'], [])
        version = self.db.claim()['version']
        for stage in ['foreground', 'query_verified', 'submitted']:
            self.assertTrue(record(stage))
        items = [{'name':'무향 세제','price':9000}, {'name':'세제 리필','price':6000}]
        with self.assertRaises(LedgerError):
            self.db.finish(task_id, version, *_native_result('coupang', items, product_query='생수'))
        self.assertEqual(len(self.read()['search_progress']), 3)
        self.assertTrue(self.db.finish(task_id, version, *_native_result('coupang', items, product_query='무향 세제')))
        progress = self.read()['search_progress']
        self.assertEqual([s['stage'] for s in progress], ['foreground','query_verified','submitted','results_read'])
        self.assertEqual(progress[-1]['count'], 2)
        listed = self.db.list_tasks(self.owner)
        self.assertEqual(next(t for t in listed if t['id'] == task_id)['search_progress'], progress)

    def test_worker_cannot_publish_a_price_without_observing_actions(self):
        self.start()
        outcome = _native_result('coupang', [{'name':'무향 세제','price':9000}], product_query='무향 세제')
        with patch('service.execute', return_value=outcome):
            self.assertTrue(work_one(self.db))
        self.assertEqual(self.read()['state'], 'failed')
        self.assertIsNone(self.read()['result'])
        self.assertEqual(self.read()['search_progress'], [])

    def test_old_native_outcome_does_not_invent_historical_steps(self):
        task_id = self.start()
        state, result, detail = _native_result('coupang', [{'name':'무향 세제','price':9000}], product_query='무향 세제')
        with sqlite3.connect(self.db.path) as old:
            old.execute('DROP TABLE product_search_progress')
            old.execute('UPDATE tasks SET state=?,result=?,detail=? WHERE id=?', (state, result, detail, task_id))
        self.remote.ledger = Ledger(self.db.path)
        task = self.read()
        self.assertEqual((task['state'], task['result']), (state, result))
        self.assertEqual(task['search_progress'], [])
