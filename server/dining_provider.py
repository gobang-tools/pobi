"""HeyYumi's Korean restaurant REST API. Requests are metered and never auto-retried."""
import http.client
import json
import os
import re
import unicodedata
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import urlencode

from tls_context import client_tls_context

PLACE_ID = re.compile(r'[0-9]{1,30}')
REFERENCE = re.compile(r'[A-Za-z0-9_-]{1,128}')
KOREAN_REGION = re.compile(r'(?:11|26|27|28|29|30|31|36|41|42|43|44|45|46|47|48|50|51|52)[0-9]{8}')
KST = timezone(timedelta(hours=9))
MAX_BYTES = 512_000
SEAT_RESULTS = {'available': 'available_now', 'unavailable': 'unavailable_now',
                'limited': 'limited', 'soon': 'soon', 'not_offered': 'not_offered'}
RESERVATION_STATES = {'pending', 'confirmed', 'cancelled', 'expired', 'no_show'}
ERROR_CODES = {'live_status_not_available', 'reservation_not_available',
               'reservation_requests_closed', 'venue_closed_at_requested_time',
               'reservation_too_close_to_closing', 'walk_in_only_day', 'venue_day_off',
               'guest_phone_required', 'guest_email_required', 'reservation_time_past',
               'venue_not_found', 'not_found', 'place_merged'}


class ProviderError(ValueError):
    """Only stable error codes may reach application logs or clients."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _identifier(value, pattern=REFERENCE):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ProviderError('invalid_identifier')
    return value


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit or not value.isprintable():
        return ''
    return value.strip()


def _note(value):
    if value is None or value == '':
        return ''
    if not isinstance(value, str) or len(value) > 1000:
        raise ProviderError('invalid_provider_response')
    # Keep every substantive condition. A malformed note must never turn an
    # offer with restrictions into an unconditional offer.
    cleaned = ' '.join(value.split())
    if not cleaned or not cleaned.isprintable():
        raise ProviderError('invalid_provider_response')
    return cleaned


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else None
    except ValueError:
        return None


def _name(value):
    return ''.join(unicodedata.normalize('NFKC', value).casefold().split())


def _party(value):
    if type(value) is not int or value < 1:
        raise ProviderError('invalid_party_size')


def _receipt(data, *, expected_id=None, expected_place=None, expected_time=None, expected_party=None):
    place = _identifier(data.get('placeId'), PLACE_ID)
    reference = _identifier(data.get('reservationId'))
    state = data.get('status')
    if (data.get('sandbox') or reference.startswith('sbx_') or
            (expected_place is not None and expected_place != place) or
            (expected_id is not None and expected_id != reference) or
            not isinstance(state, str) or state not in RESERVATION_STATES):
        raise ProviderError('invalid_provider_response')
    date, party = data.get('reservationTime'), data.get('guestCount')
    if date is not None and (_time(date) is None or (expected_time and _time(date) != expected_time)):
        raise ProviderError('invalid_provider_response')
    if party is not None and (type(party) is not int or party < 1 or (expected_party and party != expected_party)):
        raise ProviderError('invalid_provider_response')
    note = data.get('declineReason') if state == 'cancelled' else data.get('venueNote')
    return {'reservation_id': reference, 'place_id': place, 'status': state,
            'reservation_time': date, 'party_size': party, 'note': _note(note)}


class HeyYumiProvider:
    def __init__(self, api_key=None, *, now=None):
        self._key = os.getenv('HEYYUMI_API_KEY', '') if api_key is None else api_key
        self._now = now or (lambda: datetime.now(UTC))

    def _request(self, method, path, *, query=None, body=None):
        if not self._key or not self._key.isascii() or not self._key.isprintable():
            raise ProviderError('provider_not_configured')
        # HTTPSConnection never follows redirects or forwards the bearer to another host.
        connection = http.client.HTTPSConnection('api.heyyumi.ai', timeout=12, context=client_tls_context())
        try:
            target = '/api/v1/' + path
            if query:
                target += '?' + urlencode(query)
            headers = {'Authorization': 'Bearer ' + self._key, 'Accept': 'application/json'}
            encoded = None
            if body is not None:
                encoded = json.dumps(body, ensure_ascii=False).encode('utf-8')
                headers['Content-Type'] = 'application/json'
            connection.request(method, target, encoded, headers)
            response = connection.getresponse()
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ProviderError('invalid_provider_response')
            if response.status != 200:
                code = {401: 'provider_auth_failed', 403: 'provider_auth_failed',
                        429: 'provider_quota_exceeded'}.get(response.status, 'provider_request_failed')
                if response.status in (400, 404, 422):
                    try:
                        error = json.loads(raw)
                    except (ValueError, UnicodeError):
                        error = None
                    if isinstance(error, dict):
                        detail = error.get('error')
                        specific = error.get('code') or (detail.get('code') if isinstance(detail, dict) else detail)
                        if isinstance(specific, str) and specific in ERROR_CODES:
                            code = specific
                raise ProviderError(code)
            try:
                envelope = json.loads(raw)
            except (ValueError, UnicodeError):
                raise ProviderError('invalid_provider_response') from None
            if not isinstance(envelope, dict) or envelope.get('success') is not True:
                raise ProviderError('invalid_provider_response')
            data = envelope.get('data')
            if not isinstance(data, list if path == 'places' else dict):
                raise ProviderError('invalid_provider_response')
            return data
        except (OSError, http.client.HTTPException):
            raise ProviderError('provider_unreachable') from None
        finally:
            connection.close()

    def search(self, query):
        query = _text(query, 120)
        if not query:
            raise ProviderError('invalid_query')
        rows = self._request('GET', 'places', query={
            'keyword': query, 'business_category': 'restaurant', 'reservation_channel': 'yumi',
            'fields': 'id,name,address,regionCode,category,possiblyClosed,reservationChannels,yumiReservable',
            'page_size': 20,
        })
        terms = [_name(word) for word in query.split()]
        found = {}
        ids_by_label = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            place_id = row.get('id')
            name = _text(row.get('name'), 200)
            address = row.get('address')
            road = _text(address.get('road'), 256) if isinstance(address, dict) else ''
            jibun = _text(address.get('jibun'), 256) if isinstance(address, dict) else ''
            displayed_address = road or jibun
            if not name or not displayed_address or not isinstance(place_id, str) or not PLACE_ID.fullmatch(place_id):
                continue
            # A relaxed search may include a second id for the same visible
            # branch. Count it even if it subsequently fails channel filters.
            label = (_name(name), _name(displayed_address))
            ids_by_label.setdefault(label, set()).add(place_id)
            channels = row.get('reservationChannels')
            region = row.get('regionCode')
            booking = row.get('yumiBooking')
            if isinstance(booking, dict) and (booking.get('canRequest') is False or booking.get('depositRequired') is True):
                continue
            if (not isinstance(region, str) or not KOREAN_REGION.fullmatch(region) or
                    row.get('category') != 'restaurant' or
                    row.get('possiblyClosed') is True or row.get('yumiReservable') is False or
                    row.get('depositRequired') is True or
                    not isinstance(channels, list) or 'yumi' not in channels):
                continue
            searchable = tuple(_name(value) for value in (name, road, jibun))
            if all(any(term in value for value in searchable) for term in terms):
                found[place_id] = (label, {'place_id': place_id, 'name': name, 'address': displayed_address})
        return [place for label, place in found.values() if len(ids_by_label[label]) == 1]

    def _check_enquiry_venue(self, place_id):
        detail = self._request('GET', 'places/' + place_id, query={'fields': 'core'})
        region = detail.get('regionCode')
        if (detail.get('id') != place_id or detail.get('category') != 'restaurant' or
                not isinstance(region, str) or not KOREAN_REGION.fullmatch(region)):
            raise ProviderError('invalid_provider_response')
        booking = detail.get('yumiBooking')
        if not isinstance(booking, dict) or booking.get('partner') is not True:
            raise ProviderError('live_status_not_available')
        if detail.get('possiblyClosed') is True or booking.get('closedToday') is True:
            raise ProviderError('venue_day_off')
        if (booking.get('canRequest') is not True or detail.get('depositRequired') is True or
                booking.get('depositRequired') is True):
            raise ProviderError('reservation_not_available')

    def availability(self, place_id, party_size, reservation_time=None, *, ask=False, query_id=None):
        _identifier(place_id, PLACE_ID)
        _party(party_size)
        result = {'status': 'unknown', 'place_id': place_id, 'party_size': party_size,
                  'scope': 'now', 'query_id': None, 'verified_at': None, 'valid_until': None,
                  'verified_by': None, 'note': ''}
        if reservation_time is not None:
            if _time(reservation_time) is None:
                raise ProviderError('invalid_reservation_time')
            return dict(result, status='future_unverified', scope='scheduled')
        topic = f'party of {party_size}'
        if query_id is not None:
            _identifier(query_id)
            data = self._request('GET', 'live-status/' + query_id)
        elif ask is True:
            self._check_enquiry_venue(place_id)
            data = self._request('POST', 'live-status', body={
                'placeId': place_id, 'kind': 'seats', 'topic': topic,
                'question': f'지금 {party_size}명이 바로 앉을 수 있나요?',
            })
        else:
            data = self._request('GET', 'live-status', query={'placeId': place_id, 'topic': topic})
            if data.get('found') is not True:
                return result
        if (data.get('sandbox') or data.get('placeId', place_id) != place_id):
            return result
        if data.get('blocked') == 'closed_now':
            return dict(result, status='closed_now')
        reference = data.get('queryId')
        if (not isinstance(reference, str) or not REFERENCE.fullmatch(reference) or
                reference.startswith('sbx_') or (query_id is not None and query_id != reference) or
                data.get('placeId') != place_id or data.get('kind') != 'seats' or data.get('topic') != topic):
            return result
        state = data.get('status')
        if state in ('pending', 'no_response'):
            return dict(result, query_id=reference, status=state)
        verified, until = _time(data.get('verifiedAt')), _time(data.get('validUntil'))
        source = data.get('verifiedBy')
        if (not isinstance(state, str) or state not in SEAT_RESULTS or data.get('fresh') is not True or
                data.get('settled') is False or source not in ('merchant', 'screen') or
                not verified or not until or not verified <= self._now() < until or
                until - verified > timedelta(minutes=15 if source == 'merchant' else 5)):
            return result
        return dict(result, query_id=reference, status=SEAT_RESULTS[state], verified_by=source,
                    verified_at=data['verifiedAt'], valid_until=data['validUntil'], note=_note(data.get('note')))

    def create(self, place_id, party_size, reservation_time, guest_phone, idempotency_key, *,
               guest_name='', guest_email=''):
        _identifier(place_id, PLACE_ID)
        _identifier(idempotency_key)
        _party(party_size)
        when = _time(reservation_time)
        if not when or when <= self._now():
            raise ProviderError('invalid_reservation_time')
        phone = _text(guest_phone, 32)
        digits = re.sub(r'[- ()]', '', phone)
        if not re.fullmatch(r'(?:0[0-9]{8,10}|\+[1-9][0-9]{7,14})', digits):
            raise ProviderError('guest_phone_required')
        email = _text(guest_email, 254)
        if ((not digits.startswith(('0', '+82')) or guest_email) and
                not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email)):
            raise ProviderError('guest_email_required')
        name = _text(guest_name, 120)
        if guest_name and not name:
            raise ProviderError('invalid_guest_name')
        payload = {'placeId': place_id, 'reservationTime': when.astimezone(KST).isoformat(),
                   'guestCount': party_size, 'guestPhone': phone, 'idempotencyKey': idempotency_key,
                   'guestLanguage': 'ko'}
        if name:
            payload['guestName'] = name
        if email:
            payload['guestEmail'] = email
        data = self._request('POST', 'reservations', body=payload)
        return _receipt(data, expected_place=place_id, expected_time=when, expected_party=party_size)

    def status(self, reservation_id):
        _identifier(reservation_id)
        data = self._request('GET', 'reservations/' + reservation_id)
        return _receipt(data, expected_id=reservation_id)
