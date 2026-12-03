import 'dart:convert';
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/request_text.dart';

class FixtureTrust extends HttpOverrides {
  FixtureTrust(String pem) {
    ca.setTrustedCertificatesBytes(utf8.encode(pem));
  }
  final ca = SecurityContext();
  @override
  HttpClient createHttpClient(SecurityContext? context) =>
      super.createHttpClient(ca);
}

class TestVault implements PrivateStore {
  String? contents;
  @override
  Future<void> clear() async {
    contents = null;
  }

  @override
  Future<String?> read() async => contents;
  @override
  Future<void> save(String value) async {
    contents = value;
  }

  @override
  Future<String?> publicKey() async => null;
  @override
  Future<String?> sign(String challenge) async => null;
}

void main() {
  final python =
      Platform.environment['POBI_TEST_PYTHON'] ?? '../.venv/bin/python';
  test(
    'Flutter HTTPS client pairs, reads DM work, submits, cancels, deletes and revokes through the actual service',
    () async {
      final fixture = await Process.start(python, ['test/https_fixture.py']);
      addTearDown(() async {
        await fixture.stdin.close();
        expect(await fixture.exitCode, 0);
      });
      final header = await fixture.stdout
          .transform(utf8.decoder)
          .transform(const LineSplitter())
          .first
          .timeout(const Duration(seconds: 12));
      final f = jsonDecode(header) as Json;
      await HttpOverrides.runWithHttpOverrides(() async {
        final origin = Uri.parse("https://127.0.0.1:${f['port']}");
        final health = await PobiApi().call(origin, 'GET', '/health');
        expect(health['service'], 'pobi-mobile');
        final vault = TestVault(), desk = Desk(PobiApi(), vault);
        await desk.start();
        expect(
          await desk.pair(
            'https://127.0.0.1:${f['port']}',
            f['code'],
            '시험 휴대폰',
          ),
          true,
          reason: desk.error,
        );
        expect(desk.byId(f['task'])!.summary, '서울역 위치 조회');
        final beforeChat = desk.tasks.map((task) => task.id).toSet();
        expect(await desk.geminiPlanStatus(), true);
        expect(desk.geminiPlanLabel, 'Google AI Pro');
        expect(
          await desk.geminiAnswer(topic: 'connection', intent: 'explain'),
          'Gemini 전용 시험 응답',
        );
        expect(await desk.chatPlanStatus(), true);
        expect(desk.chatWelcomePending, true);
        await desk.acknowledgeChatWelcome();
        expect(await desk.chatPlanStatus(), true);
        expect(desk.chatWelcomePending, false);
        expect(
          await desk.chatAnswer(topic: 'phone', intent: 'explain'),
          '시험용 구독 응답',
        );
        await desk.refresh();
        expect(desk.tasks.map((task) => task.id).toSet(), beforeChat);
        final shops = f['shops'] as Json;
        for (final (key, kind, store, state, marker) in [
          (
            'android_coupang',
            'android_shop',
            'coupang',
            'succeeded',
            '쿠팡 오늘 상품',
          ),
          ('android_toss', 'android_shop', 'toss', 'succeeded', '토스쇼핑 오늘 상품'),
          ('ios_coupang', 'ios_shop', 'coupang', 'needs_user', '골드박스 링크'),
          ('ios_toss', 'ios_shop', 'toss', 'needs_user', '토스 앱 열기'),
          ('offline', 'android_shop', 'coupang', 'waiting_device', 'USB'),
          ('locked', 'ios_shop', 'toss', 'needs_user', '잠금'),
        ]) {
          final id = shops[key] as String;
          expect(await desk.loadTask(id), true, reason: key);
          final task = desk.byId(id)!;
          expect(
            (task.kind, task.data['place'], task.state),
            (kind, store, state),
          );
          if (state == 'succeeded') {
            expect(task.data['result'], contains(marker));
            expect(task.data['result'], contains('국산 사과 1kg · 8,900원'));
            expect(task.data['result'], contains('무향 세탁세제 3L · 12,400원'));
          } else {
            expect(task.data['detail'], contains(marker));
            expect(task.data['result'], isNull);
          }
        }
        final shop = desk.byId(shops['ios_toss'])!;
        expect(
          await desk.reportShop(shop, [
            {'name': '시험 수건', 'price': 12900},
            {'name': '면 베개', 'price': 19900},
          ]),
          true,
          reason: desk.error,
        );
        expect(await desk.loadTask(shop.id), true);
        expect(
          desk.byId(shop.id)!.data['result'],
          '토스쇼핑 오늘 상품 · 사용자 확인 · 화면 표시가\n시험 수건 · 12,900원\n면 베개 · 19,900원',
        );
        expect(vault.contents, isNot(contains('시험 수건')));
        final (kind, place) = readRequest('토스 앱 열어서 오늘 상품 봐줘')!;
        expect(await desk.create(kind, place), true, reason: desk.error);
        final mobileShop = desk.tasks.singleWhere(
          (task) => task.kind == 'android_shop' && task.state == 'queued',
        );
        expect(mobileShop.data['place'], 'toss');
        expect(shops.values, isNot(contains(mobileShop.id)));
        String? dm;
        expect(await desk.openAdvisor((url) async => dm = url), true);
        expect(dm, 'https://discord.com/channels/@me/123456789');
        expect(await desk.create('web_rail', ''), true, reason: desk.error);
        final rail = desk.tasks.firstWhere((t) => t.kind == 'web_rail');
        expect(rail.summary, contains('서울역 → 부산역'));
        expect(await desk.loadTask(rail.id), true);
        expect(desk.byId(rail.id)!.state, 'queued');
        expect(await desk.action(rail, 'cancel'), true, reason: desk.error);
        expect(desk.byId(rail.id)!.state, 'cancelled');
        expect(await desk.deleteTask(rail.id), true, reason: desk.error);
        expect(desk.byId(rail.id), isNull);
        expect(await desk.create('mock_order', ''), true, reason: desk.error);
        final mock = desk.tasks.firstWhere((t) => t.kind == 'mock_order');
        expect(mock.matchesMock, true);
        expect(await desk.action(mock, 'approve'), false);
        expect(await desk.action(mock, 'reject'), true, reason: desk.error);
        expect(await desk.loadDevices(), true);
        expect(desk.devices.single['id'], desk.deviceId);
        expect(await desk.revoke(desk.deviceId!), true);
        expect(desk.paired, false);
        expect(vault.contents, isNull);
        fixture.stdin.writeln(mobileShop.id);
        await fixture.stdin.flush();
      }, FixtureTrust(f['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Set POBI_TEST_PYTHON to a Python with the server dependencies.',
  );
}
