from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import chat_sources as chat
from subscription_chat import SubscriptionChat


def ref(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


class ChatSources(unittest.TestCase):
    def setUp(self):
        tomorrow = datetime.now(chat.KST).date() + timedelta(days=1)
        self.journey = dict(origin='서울', destination='부산', day=tomorrow.isoformat(), start=480, end=510)

    def ask(self, **data):
        return chat.public_request(data)

    def test_input_is_a_closed_schema_before_any_lookup(self):
        invalid = [
            None, [], {}, {'topic': 'naver', 'intent': 'find', 'text': 'secret'},
            {'topic': 'finance', 'intent': 'find'}, {'topic': 'phone', 'intent': 'open'},
            {'topic': ['rail'], 'intent': 'first'}, {'topic': 'coupang', 'intent': {}},
            {'topic': 'phone', 'intent': 'find', 'journey': self.journey},
            {'topic': 'rail', 'intent': 'compare', 'journey': None},
        ]
        for patch_fields in [{'notes': 'secret'}, {'origin': '용산'}, {'destination': '서울'}, {'start': True},
                             {'start': 600}, {'end': 1440}, {'day': '2026-02-30'}, {'day': '1990-01-01'},
                             {'day': self.journey['day'].replace('-', '')}]:
            invalid.append({'topic': 'rail', 'intent': 'find', 'journey': {**self.journey, **patch_fields}})
        invalid.append({'topic':'rail', 'intent':'find', 'journey':{'origin':'서울'}})
        for bad in (None, [], 'raw', [ref('x').upper()], [1], ['가' * 64], [ref('x')] * 2,
                    [ref(str(i)) for i in range(4)]):
            invalid.append({'topic':'naver', 'intent':'first', 'selection':bad})
        for unsupported in ('rail', 'phone'):
            invalid.append({'topic':unsupported, 'intent':'first', 'selection':[ref('x')]})
        with patch.object(chat, '_read_public_feed') as helper, patch('railway.fetch_page') as fetch:
            for data in invalid:
                with self.subTest(data=data), self.assertRaises(chat.ChatSourceError) as fail:
                    chat.public_request(data)
                self.assertEqual(fail.exception.status, 400)
                self.assertNotIn('secret', str(fail.exception))
            helper.assert_not_called()
            fetch.assert_not_called()

    def test_verified_selection_retains_order_and_only_includes_chosen_rows(self):
        for topic in ('naver', 'coupang', 'contests'):
            with self.subTest(topic=topic):
                ids = [ref(name) for name in ('하나','둘','셋')]
                rows = [{'name':name, 'ref':key} for name, key in zip(('A','B','C'), ids)]
                def read(scope, requested):
                    return {'items':list(rows), 'source':'공식 목록'}
                with patch.object(chat, '_read_public_feed', side_effect=read) as read_feed:
                    question, facts = self.ask(topic=topic, intent='compare', selection=[ids[2], ids[0]])
                    self.assertEqual(json.loads(facts)['items'], [{'name':'C'}, {'name':'A'}])
                    self.assertIn('순서로 비교', question)
                    self.assertNotIn(ids[0], facts)
                    read_feed.assert_called_once_with(topic, [ids[2], ids[0]])
                    for intent in ('explain', 'first'):
                        question, facts = self.ask(topic=topic, intent=intent, selection=[ids[1]])
                        self.assertIn('선택한 항목', question)
                        self.assertEqual(json.loads(facts)['items'], [{'name':'B'}])

    def test_changed_missing_or_ambiguous_selection_is_a_conflict(self):
        target, other = ref('원본 상품'), ref('다른 상품')
        for rows in ([], [{'ref':ref('변경된 상품')}], [{'ref':other}],
                     [{'ref':target}, {'ref':target}, {'ref':other}]):
            with self.subTest(rows=rows), patch.object(chat, '_read_public_feed', return_value={'items':rows}), \
                    self.assertRaises(chat.ChatSourceError) as conflict:
                self.ask(topic='coupang', intent='compare', selection=[other,target])
            self.assertEqual(conflict.exception.status, 409)
            self.assertNotIn(target, conflict.exception.message)

    def test_changed_public_item_stops_before_subscription_inference(self):
        provider = SubscriptionChat(Path('.'))
        with patch.object(provider, '_client') as get_client, \
                patch.object(chat, '_read_public_feed', return_value={'items':[{'ref':ref('다른 대회')}] }):
            client = get_client.return_value
            client.status.return_value = {'connected':True}
            with self.assertRaises(chat.ChatSourceError) as conflict:
                provider.answer({'topic':'contests', 'intent':'first', 'selection':[ref('기존 대회')]})
            self.assertEqual(conflict.exception.status, 409)
            client.answer.assert_not_called()

    def test_rail_selection_covers_full_identity_and_the_entire_window(self):
        trains = [
            {'grade':'KTX','number':str(n).zfill(3),'departure':'08:05',
             'arrival':'11:05','arrival_day':self.journey['day']}
            for n in range(1,13)
        ]
        selected = ref('KTX|012|08:05|11:05|' + self.journey['day'])
        with patch.object(chat, 'lookup_trains', return_value=trains):
            args = dict(topic='rail', intent='explain', journey=self.journey, selection=[selected])
            question, packet = self.ask(**args)
            self.assertIn('선택한', question)
            data = json.loads(packet)
            self.assertEqual([row['number'] for row in data['trains']], ['012'])
            self.assertEqual(data['trainCount'], 12)
            trains[-1]['arrival'] = '11:06'
            with self.assertRaises(chat.ChatSourceError) as conflict:
                self.ask(**args)
            self.assertEqual(conflict.exception.status, 409)

    def test_phone_and_unspecified_rail_need_no_external_contact_or_owner_data(self):
        with patch.object(chat, '_read_public_feed') as helper, patch('railway.fetch_page') as fetch:
            self.assertIn('탑승 날짜', self.ask(topic='rail', intent='first')[1])
            self.assertIn('Google 지도', self.ask(topic='phone', intent='explain')[1])
            helper.assert_not_called()
            fetch.assert_not_called()

    def test_rail_preserves_identity_next_day_arrival_and_verified_empty(self):
        stamp = self.journey['day'].replace('-', '')
        following = datetime.fromisoformat(self.journey['day']).date() + timedelta(days=1)
        row = {'depplacename':'서울', 'arrplacename':'부산', 'depplandtime':stamp+'083000',
               'arrplandtime':following.strftime('%Y%m%d')+'002000', 'traingradename':'KTX', 'trainno':'003'}
        with patch.dict(os.environ, {'POBI_TAGO_SERVICE_KEY':'fake-secret'}), patch('railway.fetch_page') as fetch:
            def ask(rows):
                fetch.return_value = {'header':{'resultCode':'00'},'body':{'totalCount':len(rows),'items':{'item':rows}}}
                return json.loads(self.ask(topic='rail', intent='first', journey=self.journey)[1])
            found = ask([row])
            self.assertEqual(fetch.call_args.args, (datetime.fromisoformat(self.journey['day']).date(),
                                                    'fake-secret', '서울', '부산'))
            self.assertEqual(found['trains'][0]['number'], '003')
            self.assertEqual(found['trains'][0]['arrival_day'], following.isoformat())
            self.assertEqual(found['timeZone'], 'Asia/Seoul')
            self.assertNotIn('fake-secret', str(found))
            self.assertEqual(ask([])['trainCount'], 0)
            for bad in [{'trainno':None}, {'depplacename':'천안'}, {'depplandtime':'20000101083000'}]:
                with self.subTest(bad=bad), self.assertRaises(chat.ChatSourceError) as fail:
                    ask([{**row, **bad}])
                self.assertEqual(fail.exception.status, 502)

    def test_todays_filter_uses_current_korean_minute(self):
        now = datetime(2030, 1, 3, 8, 1, tzinfo=chat.KST)
        journey = {**self.journey, 'day':now.date().isoformat()}
        with patch.object(chat, 'datetime', wraps=datetime) as clock, patch.dict(os.environ, {'POBI_TAGO_SERVICE_KEY':'key'}), \
                patch('railway.fetch_page', return_value='page'), patch('railway.train_options', return_value=[]) as filter_rows:
            clock.now.return_value = now
            chat.lookup_trains(journey)
            clock.now.assert_called_once_with(chat.KST)
            filter_rows.assert_called_once_with(now.date(), 482, 510, 'page', '서울', '부산')

    def test_missing_key_and_unavailable_rail_have_safe_status(self):
        with patch.dict(os.environ, {}, clear=True), patch('railway.fetch_page') as fetch, self.assertRaises(chat.ChatSourceError) as missing:
            chat.lookup_trains(self.journey)
        self.assertEqual(missing.exception.status, 503)
        fetch.assert_not_called()
        with patch.dict(os.environ, {'POBI_TAGO_SERVICE_KEY':'fake-secret'}), \
                patch('railway.fetch_page', side_effect=TimeoutError('url-with-secret')), self.assertRaises(chat.ChatSourceError) as unavailable:
            chat.lookup_trains(self.journey)
        self.assertEqual(unavailable.exception.status, 502)
        self.assertNotIn('secret', str(unavailable.exception))

    def test_public_helper_is_bounded_and_does_not_inherit_secrets(self):
        fixed = 'import json,os; print(json.dumps({"items":[],"leak":os.getenv("POBI_TAGO_SERVICE_KEY")}))'
        with patch.dict(os.environ, {'POBI_TAGO_SERVICE_KEY':'private'}), \
                patch.object(chat, '_command', return_value=[sys.executable,'-c',fixed]):
            question, facts = self.ask(topic='contests', intent='compare')
            self.assertIn('공모전', question)
            self.assertIsNone(json.loads(facts)['leak'])
        for code in ("print('x'*30000)", "print('not JSON')", "raise ValueError('private')",
                     "import time;time.sleep(3)"):
            with self.subTest(code=code), patch.object(chat, 'HELPER_TIMEOUT', 0.4), \
                    patch.object(chat, '_command', return_value=[sys.executable, '-c', code]), \
                    self.assertRaises(chat.ChatSourceError) as fail:
                self.ask(topic='naver', intent='find')
            self.assertEqual(fail.exception.status, 502)
            self.assertNotIn('private', str(fail.exception))

    def test_service_with_minimal_path_can_find_flutter_sdk(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            binary = root / 'flutter SDK' / 'bin/cache/dart-sdk/bin/dart'
            binary.parent.mkdir(parents=True)
            binary.touch(mode=0o700)
            packages = root / 'package_config.json'
            packages.write_text(json.dumps({'flutterRoot': (root / 'flutter SDK').as_uri()}))
            with patch.object(chat, 'ROOT', root), patch.object(chat, 'PACKAGE_CONFIG', packages), \
                    patch.dict(os.environ, {'PATH':''}):
                self.assertEqual(chat._command('naver')[0], str(binary))
                compiled = root / 'server/.build/chat_facts'
                compiled.parent.mkdir(parents=True)
                compiled.touch(mode=0o700)
                self.assertEqual(chat._command('coupang'), [str(compiled), 'coupang'])
