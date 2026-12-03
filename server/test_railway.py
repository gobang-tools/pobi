from datetime import date
import ssl
import unittest
from unittest.mock import patch
import railway as rail


class Timetable(unittest.TestCase):
    day=date(2026,11,26)
    task={'kind':'web_rail','place':day.isoformat()}

    def row(self, dep='20261126085500', arr='20261126113000', **values):
        return dict({'depplacename':'서울','arrplacename':'부산','depplandtime':dep,'arrplandtime':arr},**values)

    def response(self,rows,total=None,code='00'):
        return {'header':{'resultCode':code},'body':{'totalCount':len(rows) if total is None else total,
                'pageNo':1,'items':{'item':rows} if rows else ''}}

    def test_verified_filter_date_route_and_time(self):
        result=rail.timetable(self.day,self.response([self.row(),self.row('20261126120000','20261126153000')]))
        self.assertIn('08:55 출발 · 11:30 도착',result)
        self.assertNotIn('12:00 출발',result)
        self.assertTrue(rail.is_rail_outcome(self.task,'succeeded',result,None))
        self.assertFalse(rail.is_rail_outcome(self.task,'succeeded',result+'\nextra',None))

    def test_real_zero_vs_unknown(self):
        self.assertIn('0건',rail.timetable(self.day,self.response([])))
        for invalid in [self.response([],1),self.response([],code='99'),
                        self.response([self.row(depplacename='대전')]),
                        self.response([self.row('20261125085500')])]:
            with self.subTest(response=invalid), self.assertRaises((ValueError,TypeError)):
                rail.timetable(self.day,invalid)

    def test_invalid_page_metadata_cannot_confirm_zero_or_a_partial_timetable(self):
        for rows, changes in (
                ([], {'totalCount': False}), ([], {'totalCount': 0.9}),
                ([self.row()], {'totalCount': 1.9}), ([], {'totalCount': '-0'}),
                ([], {'pageNo': True}), ([], {'pageNo': 1.5}),
                ([], {'numOfRows': 0}), ([], {'numOfRows': False}),
                ([self.row(), self.row()], {'numOfRows': '1'}),
                ([], {'items': False}), ([], {'items': 0})):
            response = self.response(rows)
            response['body'].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                rail.timetable(self.day, response)

    def test_integer_strings_and_empty_pages_keep_their_meaning(self):
        response = self.response([])
        response['body'].update(totalCount='0', pageNo='1', numOfRows='500')
        for items in (None, '', [], {}, {'item': []}):
            response['body']['items'] = items
            with self.subTest(items=items):
                self.assertIn('해당 시간대 운행 0건', rail.timetable(self.day, response))
        response['body'].update(totalCount='1', items={'item': self.row()})
        self.assertIn('08:55 출발', rail.timetable(self.day, response))

    def test_key_missing_or_cancelled_never_calls_service(self):
        with patch.dict('os.environ',{},clear=True),patch('railway.fetch_page') as fetch:
            self.assertEqual(rail.execute_rail(self.task,lambda:True),rail.NO_KEY)
            self.assertEqual(rail.execute_rail(self.task,lambda:False),rail.CANCELLED)
            fetch.assert_not_called()

    def test_macos_uses_system_ca_bundle_only_without_default_or_explicit_trust_paths(self):
        missing = ssl.get_default_verify_paths()._replace(cafile=None, capath=None)
        for platform, paths, settings, use_system_file in (
                ('darwin', missing, {}, True),
                ('darwin', missing._replace(cafile='/operator/root.pem'), {}, False),
                ('darwin', missing._replace(capath='/operator/roots'), {}, False),
                ('darwin', missing, {'SSL_CERT_FILE': '/operator/missing.pem'}, False),
                ('darwin', missing, {'SSL_CERT_DIR': '/operator/missing-dir'}, False),
                ('linux', missing, {}, False)):
            with self.subTest(platform=platform, paths=paths, settings=settings), \
                    patch('sys.platform', platform), patch.dict('os.environ', settings, clear=True), \
                    patch('ssl.get_default_verify_paths', return_value=paths), \
                    patch('ssl.create_default_context') as create:
                ctx = rail.client_tls_context()
                self.assertIs(ctx, create.return_value)
                if use_system_file:
                    ctx.load_verify_locations.assert_called_once_with(cafile='/etc/ssl/cert.pem')
                else:
                    ctx.load_verify_locations.assert_not_called()

    def test_offline_or_new_page_format(self):
        for fault in [TimeoutError(),KeyError('items')]:
            with patch.dict('os.environ',{'POBI_TAGO_SERVICE_KEY':'unit-test'}), patch('railway.fetch_page',side_effect=fault):
                self.assertEqual(rail.execute_rail(self.task,lambda:True),rail.UNAVAILABLE)


class RailSearch(unittest.TestCase):
    day = date(2026, 11, 28)

    def row(self, number='001', depart='080000', arrive='110000'):
        return {'depplacename': '서울', 'arrplacename': '부산', 'depplandtime': '20261128'+depart,
                'arrplandtime': '20261128'+arrive, 'traingradename': 'KTX', 'trainno': number}

    def search(self, rows, start=480, end=510):
        response = {'header': {'resultCode':'00'}, 'body': {'totalCount':len(rows),'items':{'item':rows}}}
        return rail.train_options(self.day, start, end, response)

    def test_select_exact_train_preserve_numbers_and_window_boundaries(self):
        rows = [self.row('005','083100'), self.row(3), self.row('001'), self.row('007','083000')]
        results = self.search(rows)
        self.assertEqual([r['number'] for r in results], ['001','3','007'])
        self.assertEqual(results[0], {'number':'001','grade':'KTX','departure':'08:00',
                                     'arrival':'11:00','arrival_day':'2026-11-28'})
        self.assertEqual(self.search(rows, 0, 479), [])

    def test_invalid_identity_conflicting_times_or_upstream_blocks_selection(self):
        row = self.row()
        for rows in ([dict(row, trainno=True)], [dict(row, trainno=0)], [dict(row, trainno=None)],
                     [dict(row, arrplacename='대전')],
                     [dict(row, depplandtime='20261127080000')], [row,self.row('1','081000')]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.search(rows)

    def test_nonstandard_grades_do_not_erase_other_trains(self):
        rows = [self.row('001'), dict(self.row('005'), traingradename='KTX-산천(A-type)'),
                dict(self.row('007'), traingradename='가상 철도 (체험)'),
                dict(self.row('008'), traingradename=''), dict(self.row('009'), traingradename='KTX\n123')]
        self.assertEqual([r['grade'] for r in self.search(rows)],
                         ['KTX','KTX-산천(A-type)','가상 철도 (체험)','열차 종류 미확인','열차 종류 미확인'])

    def test_verified_station_codes_for_added_cities(self):
        def page(rows):
            return {'header':{'resultCode':'00'},'body':{'totalCount':len(rows),'items':{'item':rows}}}
        with patch('railway._get_tago') as get:
            get.return_value = page([{'nodename':'서대전','nodeid':'NAT030057'},
                                     {'nodename':'대전','nodeid':'NAT011668'}])
            self.assertEqual(rail.station_id('대전','key'), 'NAT011668')
            self.assertEqual(get.call_args.args, (rail.STATION_PATH, 'key', {'cityCode':25}))
            for rows in ([], [{'nodename':'동대구','nodeid':'bad'}],
                         [{'nodename':'동대구','nodeid':'NAT00001'},{'nodename':'동대구','nodeid':'NAT00002'}]):
                get.return_value = page(rows)
                with self.assertRaises(ValueError):
                    rail.station_id('동대구','key')
