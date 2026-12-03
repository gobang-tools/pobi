"""An isolated loopback Pobi listener for the Flutter HTTPS contract test."""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
from unittest.mock import Mock, patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'server'))
from ledger import Ledger
import executors
import shopping
from service import listener, work_one
from subscription_chat import SubscriptionChat
from chat_sources import PHONE_GUIDE
from test_shopping import APK_BYTES, ShopPhone, probe_reply
from test_shopping_ios_usb import Mac, PIN


@contextmanager
def serving(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def exercise_shopping_channels(db, discord, folder):
    cases = [
        ('android_coupang', '쿠팡 앱을 열어서 오늘 상품을 봐줘', 'succeeded', '완료'),
        ('android_toss', '토스 앱 열어서 오늘 상품 봐줘', 'succeeded', '완료'),
        ('ios_coupang', '아이폰에서 쿠팡 오늘 상품 봐줘', 'needs_user', '직접 확인 필요'),
        ('ios_toss', '아이폰에서 토스쇼핑 오늘 상품 봐줘', 'needs_user', '직접 확인 필요'),
        ('offline', '쿠팡 오늘 상품 봐줘', 'waiting_device', '기기 연결 대기'),
        ('locked', '아이폰에서 토스 앱 열어서 오늘 상품 봐줘', 'needs_user', '직접 확인 필요'),
    ]
    probe = folder / 'fixture-probe.apk'
    probe.write_bytes(APK_BYTES)
    ids = json.loads(discord(commands=[words for _, words, _, _ in cases]))
    by_id = dict(zip(ids, (case[0] for case in cases), strict=True))

    def dispatch(task, *, is_current):
        case = by_id[task['id']]
        shop = task['place']
        if task['kind'] == 'android_shop':
            device = ShopPhone(shop)
            if case == 'offline':
                device.listing = 'List of devices attached\n'
        else:
            device = Mac(shop)
            if case == 'locked':
                device.lock['passcodeRequired'] = True
        # Replace the transport, not the dispatched work or ledger result.
        with patch.object(executors, '_run', device):
            return executors.execute(task, is_current=is_current)

    with patch.object(shopping, 'PROBE_APK', probe), patch.dict(os.environ, {
            'POBI_ANDROID_SERIAL': 'serial-01', 'POBI_IOS_USB_SHA256': PIN}):
        for _ in cases:
            assert work_one(db, dispatch)
        assert not work_one(db, dispatch)
    discord(statuses=[dict(id=id_, state=state, label=label)
                      for id_, (_, _, state, label) in zip(ids, cases, strict=True)])
    return {case: id_ for id_, case in by_id.items()}


def compare_on_fixture(db, folder, mode):
    apk = folder / 'comparison.apk'
    apk.write_bytes(APK_BYTES)
    devices = {}
    prior = None

    def dispatch(task, *, is_current, report_progress=None):
        nonlocal prior
        place = task['place']
        query = task.get('product_query')
        device = ShopPhone(place, search_query=query) if query else ShopPhone(place)
        devices[place] = device
        size, price = ('1L', 8900) if place == 'coupang' else ('1000ml', 9900)
        name = '합성 마우스' if query == '마우스' else '맑은 무향 세제'
        device.reply = probe_reply({'shop': place, **({'product_query': query} if query else {}), 'items': [
            {'name': f'{name} {size} × 2개', 'price': price},
            {'name': '다른 상품 1kg', 'price': 8000},
        ]})
        if prior:
            device.focus = prior.focus
            assert task.get('comparison_previous_shop') == 'coupang'
            if mode == 'locked':
                device.trust = device.trust.replace('Locked=0', 'Locked=1')

        def transport(argv):
            if prior and 'instrument' in argv and 'coupang' in argv:
                assert device.focus == prior.activity and 'enter_shop' not in argv
                if query:
                    assert argv[argv.index('search_step') + 1] == 'read'
                return prior.reply
            return device(argv)

        with patch.object(executors, '_run', transport):
            outcome = executors.execute(task, is_current=is_current, report_progress=report_progress)
        prior = device
        return outcome

    with patch('service.execute', dispatch), patch.object(shopping, 'PROBE_APK', apk), patch.dict(os.environ, {
            'POBI_ANDROID_SERIAL': 'serial-01'}):
        assert work_one(db)
        if mode != 'cancelled':
            assert work_one(db)
        assert not work_one(db)
    if mode == 'cancelled':
        assert list(devices) == ['coupang']
    if mode == 'locked':
        assert all('start' not in args and 'instrument' not in args for args in devices['toss'].calls)


def dining_fixture(sent, method, path, *, query=None, body=None):
    # The only simulated boundary is HeyYumi. No external call or diner contact.
    place_id = '11700001'
    venue = dict(id=place_id, name='시험식당', category='restaurant', regionCode='1111010100',
                 address={'road': '서울시 시험로'}, reservationChannels=['yumi'], yumiReservable=True)
    now = datetime.now(timezone.utc)
    if path == 'places' and method == 'GET':
        assert query['keyword'] == '시험식당'
        return [venue]
    if path == 'places/' + place_id and method == 'GET':
        return dict(venue, yumiBooking=dict(partner=True, canRequest=True))
    if path.startswith('live-status'):
        if method == 'POST':
            assert body['placeId'] == place_id and body['topic'] == 'party of 2'
        return dict(found=True, fresh=True, settled=True, kind='seats', status='available',
                    queryId='fixtureQuery', placeId=place_id, topic='party of 2', verifiedBy='merchant',
                    verifiedAt=now.isoformat(), validUntil=(now + timedelta(minutes=10)).isoformat())
    if method == 'POST' and path == 'reservations':
        assert body['placeId'] == place_id and body['guestCount'] == 2 and body['idempotencyKey']
        assert body['guestPhone'] == '01000000000' and not sent
        sent.update(body)
        return dict(status='pending', reservationId='fixtureReceipt', placeId=place_id)
    if method == 'GET' and path == 'reservations/fixtureReceipt':
        return dict(status='confirmed', reservationId='fixtureReceipt', placeId=place_id,
                    reservationTime=sent['reservationTime'], guestCount=sent['guestCount'])
    raise AssertionError('Unexpected fixture endpoint')


def main():
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root)
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'pobi-loopback-test')])
        now = datetime.now(timezone.utc)
        authority_key = ec.generate_private_key(ec.SECP256R1())
        authority = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'pobi fixture root')])
        def base(subject, public):
            return (x509.CertificateBuilder().subject_name(subject).issuer_name(authority)
                    .public_key(public).serial_number(x509.random_serial_number())
                    .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1)))
        ca_cert = (base(authority, authority_key.public_key())
                   .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                   .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
                   .sign(authority_key, hashes.SHA256()))
        leaf_cert = (base(name, key.public_key())
                     .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                     .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
                     .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                     .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
                     .sign(authority_key, hashes.SHA256()))
        cert = ca_cert.public_bytes(serialization.Encoding.PEM)
        (folder / 'cert.pem').write_bytes(leaf_cert.public_bytes(serialization.Encoding.PEM))
        (folder / 'key.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(folder / 'cert.pem', folder / 'key.pem')
        db = Ledger(folder / 'fixture.sqlite')
        if '--stage4' in sys.argv:
            from custom_sites import CustomSiteStore
            from web_session import WebSessionManager

            def stage4_dns(host, port=443, *args, **kwargs):
                return [(2, 1, 6, '', ('93.184.216.34', int(port or 443)))]

            class _Stage4FakeDriver:
                def __init__(self):
                    self.running = False
                    self.page_url = ''
                    self.title = '오늘의집'
                    self.gate = 'captcha'

                def is_running(self):
                    return self.running

                def open_url(self, url):
                    self.running = True
                    self.page_url = url
                    return self.observe()

                def observe(self):
                    return {
                        'url': self.page_url,
                        'title': self.title,
                        'excerpt': '보안 문자 확인' if self.gate == 'captcha' else '상품 장바구니 확인 가능',
                        'gate': self.gate,
                        'buttons': [{'id': 0, 'label': '장바구니 담기', 'commit': False, 'payment': False}],
                        'inputs': [],
                        'screenshot_b64': None,
                    }

                def observe_light(self):
                    return {
                        'url': self.page_url,
                        'title': self.title,
                        'excerpt': '보안 문자 확인' if self.gate == 'captcha' else '장바구니 확인 가능',
                        'gate': self.gate,
                        'buttons': [],
                        'inputs': [],
                        'screenshot_b64': None,
                    }

                def focus_window(self):
                    return {'focused': True}

                def clear_cookies(self):
                    self.gate = None
                    return {'cleared': True, 'running': self.running}

            driver = _Stage4FakeDriver()
            custom_store = CustomSiteStore(folder, resolver=stage4_dns)
            web_mgr = WebSessionManager(
                folder / 'WebSessionBrowser',
                custom_sites=custom_store,
                ip_resolver=stage4_dns,
                driver=driver,
            )
            with serving(listener(
                '127.0.0.1', 0, db, threading.Event(), remote=True, context=ctx,
                web_session=web_mgr, custom_sites=custom_store,
            )) as server:
                print(json.dumps(dict(port=server.server_port, ca=cert.decode(), code=db.issue_pair_code())), flush=True)
                for command in sys.stdin:
                    cmd = command.strip()
                    if cmd == 'clear_gate':
                        driver.gate = None
                        print('cleared_gate', flush=True)
            return
        if '--dining' in sys.argv:
            from functools import partial
            with patch('dining_provider.HeyYumiProvider._request', side_effect=partial(dining_fixture, {})), serving(
                    listener('127.0.0.1', 0, db, threading.Event(), remote=True, context=ctx)) as server:
                print(json.dumps(dict(port=server.server_port, ca=cert.decode(),
                                      code=db.issue_pair_code())), flush=True)
                sys.stdin.read()
            return
        if '--comparison' in sys.argv or '--product-search' in sys.argv:
            web = nullcontext()
            if '--product-search' in sys.argv and '--live-web' not in sys.argv:
                def web_fixture(query):
                    assert query == '무향 세제'
                    return dict(source='텐바이텐', searched_at=now.isoformat(), status='ok', items=[
                        dict(name='맑은 무향 세제 1L × 2개', price=9500, condition='웹 표시가',
                             url='https://www.10x10.co.kr/shopping/category_prd.asp?itemid=1234')])
                web = patch('product_web.search_web', side_effect=web_fixture)
            with web, serving(listener('127.0.0.1', 0, db, threading.Event(),
                                  remote=True, context=ctx)) as server:
                print(json.dumps(dict(port=server.server_port, ca=cert.decode(),
                                      code=db.issue_pair_code())), flush=True)
                for command in sys.stdin:
                    case = command.strip()
                    assert case in ('full', 'locked', 'cancelled')
                    compare_on_fixture(db, folder, case)
                    print('ready', flush=True)
            return
        local = db.create_device('시험 DM', role='discord')
        dm = db.authenticate(local['token'])
        with serving(listener('127.0.0.1', 0, db, threading.Event())) as loopback:
            def discord(**payload):
                message = dict(port=loopback.server_port, key=local['token'], **payload)
                proc = subprocess.run(['node', str(Path(__file__).with_name('shopping_dm_fixture.cjs'))],
                                      input=json.dumps(message), capture_output=True, text=True, timeout=15)
                if proc.returncode:
                    raise RuntimeError(proc.stderr)
                return proc.stdout

            shops = exercise_shopping_channels(db, discord, folder)
            requested = db.create(dm, 'dm-fixture-request', 'web_place', '서울역')
            chat = SubscriptionChat(folder)
            provider = Mock()
            provider.status.return_value = {'connected': True}

            def fixture_answer(question, facts):
                assert '휴대폰' in question and facts == PHONE_GUIDE
                return '시험용 구독 응답'

            provider.answer.side_effect = fixture_answer
            provider.answer_free.side_effect = lambda prompt, history=None: (
                f'ChatGPT 일반 시험 응답 ({len(history or [])}턴): {prompt}'
            )
            gemini = SubscriptionChat(folder, 'gemini')
            google = Mock()
            google.status.return_value = {'connected': True, 'plan': 'Google AI Pro'}
            def google_answer(question, facts):
                assert 'Gemini' in question and '연결 확인' in facts
                return 'Gemini 전용 시험 응답'
            google.answer.side_effect = google_answer
            google.answer_free.side_effect = lambda prompt, history=None: (
                f'Gemini 일반 시험 응답 ({len(history or [])}턴): {prompt}'
            )
            with patch.object(chat, '_client', return_value=provider), patch.object(gemini, '_client', return_value=google), serving(listener(
                    '127.0.0.1', 0, db, threading.Event(), remote=True,
                    context=ctx, discord_dm='123456789', chat=chat, gemini=gemini)) as server:
                print(json.dumps(dict(port=server.server_port, ca=cert.decode(), code=db.issue_pair_code(),
                                      task=requested['id'], shops=shops)), flush=True)
                mobile_task_id = sys.stdin.readline().strip()
                if mobile_task_id:
                    discord(statuses=[
                        dict(id=shops['ios_toss'], state='succeeded', label='완료'),
                        dict(id=mobile_task_id, state='queued', label='접수'),
                    ])


if __name__ == '__main__':
    main()
