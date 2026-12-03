import json
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from dining_provider import HeyYumiProvider, ProviderError

NOW = datetime(2026, 12, 1, 9, 2, tzinfo=UTC)
FUTURE = '2026-12-01T19:00:00+09:00'
PLACE = '1726507251'


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.transport = patch('dining_provider.http.client.HTTPSConnection')
        self.host = self.transport.start()
        self.addCleanup(self.transport.stop)
        self.connection = self.host.return_value
        self.provider = HeyYumiProvider(api_key='test-only', now=lambda: NOW)

    def response(self, data):
        self.connection.getresponse.return_value = Mock(status=200, read=lambda _: json.dumps(
            {'success': True, 'data': data}).encode())

    def sent(self):
        method, path, data, headers = self.connection.request.call_args.args
        self.assertEqual('api.heyyumi.ai', self.host.call_args.args[0])
        self.assertEqual(headers['Authorization'], 'Bearer test-only')
        self.assertNotIn('test-only', path)
        return method, urlsplit(path), json.loads(data) if data else None

    def test_name_search_rejects_relaxed_scope_and_channel(self):
        place = {'id': PLACE, 'name': '정원 강남점', 'category': 'restaurant', 'regionCode': '1168010100',
                 'reservationChannels': ['yumi', 'phone'], 'yumiReservable': True,
                 'address': {'jibun': '서울 강남구'}, 'possiblyClosed': False}
        self.response([place, place, None, 'bad', *[
            dict(place, id=str(i), address={'road': f'서울 강남구 {i}'}, **change) for i, change in enumerate((
                {'category': 'salon'}, {'regionCode': '9999999999'}, {'regionCode': None},
                {'reservationChannels': ['phone']}, {'reservationChannels': 'yumi'},
                {'name': '다른 식당'}, {'possiblyClosed': True}, {'yumiReservable': False},
                {'depositRequired': True}, {'yumiBooking': {'canRequest': False}}),
            )], dict(place, id='../17')])
        self.assertEqual([{'place_id': PLACE, 'name': '정원 강남점', 'address': '서울 강남구'}],
                         self.provider.search('정원 강남'))
        method, path, _ = self.sent()
        self.assertEqual('GET', method)
        query = parse_qs(path.query)
        self.assertEqual(['yumi'], query['reservation_channel'])
        self.assertEqual(['restaurant'], query['business_category'])

    def test_search_requires_every_term_in_name_or_official_address(self):
        place = {'id': PLACE, 'name': '숲 식당', 'category': 'restaurant', 'regionCode': '1141011100',
                 'address': {'road': '서울 서대문구 통일로 450', 'jibun': '서울 서대문구 홍제동 330'},
                 'reservationChannels': ['yumi']}
        self.response([place, dict(place, id='2', name='숲 카페', category='cafe'), dict(place, id='3', name=''),
                       dict(place, id='4', name='숲 중식', reservationChannels=['phone']),
                       dict(place, id='5', name='숲 놀이터', regionCode='99999')])
        for query in ('서대문구', '통일로', '홍제동', '서울 숲식당', '식당 홍제동 통일로'):
            with self.subTest(query=query):
                self.assertEqual([{'place_id': PLACE, 'name': '숲 식당', 'address': '서울 서대문구 통일로 450'}],
                                 self.provider.search(query))
        for query in ('서울 숲식당 부산', '해운대구', '중식'):
            with self.subTest(query=query):
                self.assertEqual([], self.provider.search(query))

    def test_ambiguous_and_addressless_choices_are_omitted_even_on_widened_results(self):
        place = {'id': PLACE, 'name': '숲 식당', 'category': 'restaurant', 'regionCode': '1141011100',
                 'address': {'road': '서울 통일로 450'}, 'reservationChannels': ['yumi']}
        unique = dict(place, id='8', address={'jibun': '서울 홍제동 330'})
        duplicate = dict(place, id='7', name='숲식당', address={'jibun': '서울 통일로４５０'})
        for channels in (['yumi'], ['phone']):
            rows = [place, unique, dict(duplicate, reservationChannels=channels),
                    dict(place, id='9', address={'road': ' ', 'jibun': None}),
                    dict(place, id='10', address=None), unique, place]
            for results in (rows, list(reversed(rows))):
                envelope = {'success': True, 'data': results, 'meta': {'reservationFallback': True}}
                self.connection.getresponse.return_value = Mock(status=200, read=Mock(return_value=json.dumps(envelope).encode()))
                self.assertEqual([{'place_id': '8', 'name': '숲 식당', 'address': '서울 홍제동 330'}],
                                 self.provider.search('숲'))

    def signal(self, **overrides):
        return dict({'found': True, 'queryId': 'q34', 'placeId': PLACE, 'kind': 'seats',
                     'topic': 'party of 2', 'status': 'available', 'fresh': True, 'verifiedBy': 'merchant',
                     'verifiedAt': '2026-12-01T09:00:00Z', 'validUntil': '2026-12-01T09:15:00Z'},
                    **overrides)

    def test_fresh_current_cache_is_read_only_and_has_evidence(self):
        self.response(self.signal(note='분리\n착석'))
        proof = self.provider.availability(PLACE, 2)
        self.assertEqual(('available_now', '분리 착석', 'q34', '2026-12-01T09:15:00Z', 'merchant'),
                         tuple(proof[k] for k in ('status', 'note', 'query_id', 'valid_until', 'verified_by')))
        self.assertEqual('GET', self.sent()[0])
        self.assertEqual({'topic': ['party of 2'], 'placeId': [PLACE]}, parse_qs(self.sent()[1].query))
        for change in ({'found': False}, {'fresh': False}, {'placeId': '9'}, {'kind': 'item'}, {'topic': 'party of 3'},
                       {'verifiedBy': 'curator'}, {'queryId': 'sbx_l_1'}, {'sandbox': True}, {'settled': False},
                       {'validUntil': '2026-12-01T09:02:00Z'}, {'verifiedAt': '2026-12-01T09:04:00Z'},
                       {'verifiedAt': '2026-12-01'}, {'validUntil': '2026-12-01T09:16:00Z'},
                       {'verifiedBy': 'screen'}, {'status': 'maybe', 'note': '좌석 가능!'}):
            with self.subTest(change=change):
                self.response(self.signal(**change))
                self.assertEqual('unknown', self.provider.availability(PLACE, 2)['status'])

    def detail(self):
        return {'id': PLACE, 'category': 'restaurant', 'regionCode': '1168010100',
                'yumiBooking': {'partner': True, 'canRequest': True}}

    def enquiry_responses(self, reply):
        self.connection.getresponse.side_effect = [
            Mock(status=200, read=Mock(return_value=json.dumps({'success': True, 'data': value}).encode()))
            for value in (self.detail(), reply)
        ]

    def test_unbookable_nonpartner_and_closed_venues_receive_no_enquiry(self):
        for change, code in (
            ({'id': '7'}, 'invalid_provider_response'), ({'category': 'salon'}, 'invalid_provider_response'),
            ({'regionCode': '9999910100'}, 'invalid_provider_response'),
            ({'yumiBooking': {}}, 'live_status_not_available'),
            ({'yumiBooking': {'partner': False, 'canRequest': True}}, 'live_status_not_available'),
            ({'yumiBooking': {'partner': True, 'canRequest': False}}, 'reservation_not_available'),
            ({'depositRequired': True}, 'reservation_not_available'),
            ({'yumiBooking': {'canRequest': True, 'partner': True, 'depositRequired': True}}, 'reservation_not_available'),
            ({'yumiBooking': {'canRequest': True, 'partner': True, 'closedToday': True}}, 'venue_day_off'),
        ):
            with self.subTest(change=change):
                self.response(dict(self.detail(), **change))
                self.connection.request.reset_mock()
                with self.assertRaisesRegex(ProviderError, code):
                    self.provider.availability(PLACE, 2, ask=True)
                self.connection.request.assert_called_once()
                method, path, body = self.sent()
                self.assertEqual(('GET', '/api/v1/places/' + PLACE, 'fields=core', None),
                                 (method, path.path, path.query, body))

    def test_enquiry_status_and_scope(self):
        self.enquiry_responses(self.signal(status='pending', fresh=False))
        self.assertEqual('pending', self.provider.availability(PLACE, 2, ask=True)['status'])
        self.assertEqual(('POST', 'party of 2', 'seats'), (
            self.sent()[0], self.sent()[2]['topic'], self.sent()[2]['kind']))
        self.connection.getresponse.side_effect = None
        for state, expected in [('limited', 'limited'), ('unavailable', 'unavailable_now'), ('soon', 'soon'),
                                ('not_offered', 'not_offered'), ('no_response', 'no_response')]:
            self.response(self.signal(status=state, note='가능'))
            proof = self.provider.availability(PLACE, 2, query_id='q34')
            self.assertEqual(expected, proof['status'])
            self.assertEqual('GET', self.sent()[0])
            self.assertEqual('/api/v1/live-status/q34', self.sent()[1].path)
        self.assertEqual('unknown', self.provider.availability(PLACE, 2, query_id='different')['status'])
        self.enquiry_responses({'blocked': 'closed_now'})
        self.assertEqual('closed_now', self.provider.availability(PLACE, 2, ask=True)['status'])

    def test_unreadable_conditions_do_not_vanish(self):
        for note in (['별도'], 'a' * 1001, '테이블\0분리'):
            self.response(self.signal(note=note))
            with self.assertRaisesRegex(ProviderError, 'invalid_provider_response'):
                self.provider.availability(PLACE, 2)
            self.response({'reservationId': 'r12', 'placeId': PLACE, 'status': 'confirmed', 'venueNote': note})
            with self.assertRaisesRegex(ProviderError, 'invalid_provider_response'):
                self.provider.status('r12')

    def test_future_inventory_is_unknown_without_calls(self):
        for params in ({}, {'ask': True}, {'query_id': 'q34'}):
            proof = self.provider.availability(PLACE, 2, FUTURE, **params)
            self.assertEqual(('scheduled', 'future_unverified'), (proof['scope'], proof['status']))
        self.host.assert_not_called()

    def test_reservation_create_private_body_and_no_retry(self):
        self.response({'reservationId': 'r12', 'placeId': PLACE, 'status': 'pending'})
        receipt = self.provider.create(PLACE, 2, FUTURE, '010-0000-0000', 'test-key', guest_name='시험')
        self.assertEqual(('r12', 'pending', PLACE), tuple(receipt[k] for k in ('reservation_id', 'status', 'place_id')))
        method, path, body = self.sent()
        self.assertEqual(('POST', '/api/v1/reservations', ''), (method, path.path, path.query))
        self.assertEqual({'guestCount': 2, 'guestPhone': '010-0000-0000', 'guestName': '시험',
                          'reservationTime': FUTURE, 'placeId': PLACE, 'guestLanguage': 'ko',
                          'idempotencyKey': 'test-key'}, body)
        self.connection.getresponse.side_effect = TimeoutError()
        with self.assertRaisesRegex(ProviderError, 'provider_unreachable'):
            self.provider.create(PLACE, 2, FUTURE, '010-0000-0000', 'test-key')
        self.assertEqual(2, self.connection.request.call_count)

    def test_confirmed_proof_and_mismatched_receipts(self):
        record = {'reservationId': 'r12', 'placeId': PLACE, 'status': 'confirmed',
                  'reservationTime': FUTURE, 'guestCount': 2, 'venueNote': '창가 좌석'}
        self.response(record)
        self.assertEqual('창가 좌석', self.provider.status('r12')['note'])
        for change in ({'reservationId': 'other'}, {'status': 'requested'}, {'sandbox': True}):
            self.response(dict(record, **change))
            with self.assertRaises(ProviderError):
                self.provider.status('r12')
        for change in ({'guestCount': 3}, {'placeId': '986'}, {'reservationTime': '2026-12-01T19:30:00+09:00'}):
            self.response(dict(record, **change))
            with self.assertRaises(ProviderError):
                self.provider.create(PLACE, 2, FUTURE, '01000000000', 'test-key')
        for state in ('expired', 'pending', 'cancelled', 'no_show'):
            self.response(dict(record, status=state, declineReason='만석'))
            self.assertEqual(state, self.provider.status('r12')['status'])

    def test_reject_invalid_and_require_international_email(self):
        for args in [('../bad', 1, FUTURE, '01000000000', 'key'), (PLACE, True, FUTURE, '01000000000', 'key'),
                     (PLACE, 1, '2020-01-01T15:00:00+09:00', '01000000000', 'key'),
                     (PLACE, 1, '2026-12-02T23:40:00', '01000000000', 'key'),
                     (PLACE, 1, FUTURE, '+19990000000', 'key'), (PLACE, 1, FUTURE, 'bad', 'key'),
                     (PLACE, 1, FUTURE, '01000000000', '')]:
            with self.subTest(args=args), self.assertRaises(ProviderError):
                self.provider.create(*args)
        self.host.assert_not_called()
        self.response({'reservationId': 'r1', 'placeId': PLACE, 'status': 'pending'})
        self.provider.create(PLACE, 1, FUTURE, '+19990000000', 'key', guest_email='guest@example.invalid')
        self.assertEqual('guest@example.invalid', self.sent()[2]['guestEmail'])

    def test_errors_do_not_redirect_or_expose_upstream_content(self):
        self.connection.getresponse.return_value = Mock(status=307, read=lambda _: b'private')
        with self.assertRaisesRegex(ProviderError, '^provider_request_failed$'):
            self.provider.search('팔선')
        self.assertEqual(1, self.connection.request.call_count)
        self.connection.getresponse.return_value = Mock(status=422, read=lambda _: b'{"code":"venue_day_off","detail":"private"}')
        with self.assertRaisesRegex(ProviderError, '^venue_day_off$'):
            self.provider.search('팔선')
        self.connection.getresponse.return_value = Mock(status=200, read=lambda _: b'private')
        with self.assertRaisesRegex(ProviderError, '^invalid_provider_response$'):
            self.provider.search('팔선')
        with self.assertRaisesRegex(ProviderError, 'provider_not_configured'):
            HeyYumiProvider(api_key='').search('팔선')
