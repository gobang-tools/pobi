import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/main.dart';
import 'package:pobi_mobile/request_text.dart';
import 'package:pobi_mobile/task_views.dart';

Json sample(String id, String kind, String state, String text) => {
  'id': id,
  'kind': kind,
  'state': state,
  'summary': text,
  'place': kind == 'mock_order' ? '' : '서울역',
  'target': {
    'web_place': '맥 웹',
    'ios_place': '맥 근처 아이폰',
    'mock_order': '모의 주문기',
  }[kind],
  'version': 1,
  'updated_at': '2026-11-25T02:04:00Z',
  'result': state == 'succeeded' ? '서울역 · 공개 조회 결과' : null,
  'detail': null,
  if (state == 'needs_approval')
    'approval': {
      'version': 1,
      'item': '시험 상품',
      'merchant': '포비 모의 상점',
      'amount': 1000,
      'currency': 'KRW',
      'quantity': 1,
      'expires_at': DateTime.now()
          .toUtc()
          .add(const Duration(minutes: 5))
          .toIso8601String(),
    },
};

class Memory implements PrivateStore {
  String? content, signed;
  bool biometrics = true, failWrite = false;
  @override
  Future<String?> read() async => content;
  @override
  Future<void> save(String text) async {
    if (failWrite) throw const Problem('저장 실패');
    content = text;
  }

  @override
  Future<void> clear() async {
    content = null;
  }

  @override
  Future<String?> publicKey() async => biometrics ? 'fixture-key' : null;
  @override
  Future<String?> sign(String challenge) async {
    signed = challenge;
    return biometrics ? 'fixture-signature' : null;
  }
}

class FakeApi implements Endpoint {
  FakeApi(this.memory);
  final Memory memory;
  final entries = <String, Json>{};
  final requests = <Json>[];
  bool loseReply = false, beforeWrite = false, revoked = false, offline = false;
  bool deletedAfterReceipt = false;
  String? advisor;
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    requests.add({
      'path': path,
      'method': method,
      'body': body == null ? null : {...body},
      'token': token,
      if (headers != null) 'headers': {...headers},
    });
    if (offline) throw const SocketException('fixture offline');
    if (path == '/v1/pair') {
      return {'token': 'fixture-token', 'device_id': 'my-phone'};
    }
    if (revoked) throw const Problem('기기 등록 해제', 401);
    expect(token, 'fixture-token');
    if (path == '/v1/assistant') return {'url': advisor};
    if (path == '/v1/chat/plan') return {'connected': false, 'pending': false};
    if (path == '/v1/chat/gemini/plan') {
      return {'connected': false, 'pending': false};
    }
    if (path == '/v1/grocery/list') return {'baskets': []};
    if (path == '/v1/devices') {
      return {
        'devices': [
          {'id': 'my-phone', 'label': '내 아이폰', 'revoked': false},
        ],
      };
    }
    if (path == '/v1/readiness') {
      return {'items': []};
    }
    if (path == '/v1/tasks' && method == 'GET') {
      return {'tasks': entries.values.toList()};
    }
    if (path == '/v1/tasks') {
      final p = body!, key = p['request_key'];
      expect(
        (jsonDecode(memory.content!) as Json)['pending']['request_key'],
        key,
      );
      if (deletedAfterReceipt) {
        throw const Problem('작업 삭제됨', 410);
      }
      if (beforeWrite) throw const SocketException('fixture request dropped');
      final t = entries.putIfAbsent(
        key,
        () => {
          ...sample(key, p['kind'], 'queued', '${p['place']} 위치 조회'),
          'place': p['place'],
        },
      );
      if (loseReply) throw const SocketException('fixture reply dropped');
      return t;
    }
    if (!path.startsWith('/v1/tasks/')) {
      throw const Problem('요청을 찾을 수 없습니다.', 404);
    }
    final id = path.split('/')[3], t = entries[id]!;
    if (path.endsWith('/report-shop')) {
      if (t['version'] != body?['version']) {
        throw const Problem('작업을 새로고침해 주세요.', 409);
      }
      return entries[id] = {
        ...t,
        'state': 'succeeded',
        'version': 2,
        'result': '사용자 확인 · 시험 상품 19,900원',
      };
    }
    if (path.endsWith('/home-check')) {
      if (t['version'] != body?['version']) throw const Problem('변경됨', 409);
      return {'proof': 'a' * 32};
    }
    if (path.endsWith('/challenge')) {
      return {'challenge': 'device-task-terms-nonce'};
    }
    if (path.endsWith('/approve')) {
      expect(body, {
        'version': 1,
        'challenge': 'device-task-terms-nonce',
        'signature': 'fixture-signature',
      });
      return {...t, 'state': 'succeeded', 'version': 2};
    }
    return t;
  }
}

Future<Desk> paired(Memory memory, FakeApi api) async {
  final desk = Desk(api, memory);
  await desk.start();
  expect(
    await desk.pair('https://pobi.invalid', 'fixture-code', '내 아이폰'),
    true,
  );
  return desk;
}

Future<void> screenshot(WidgetTester tester, String name) async {
  const output = String.fromEnvironment('SCREEN_OUTPUT');
  if (output.isEmpty) return;
  await tester.runAsync(() async {
    final root = tester.renderObject<RenderRepaintBoundary>(
      find.byKey(const ValueKey('screen')),
    );
    final image = await root.toImage(pixelRatio: 2);
    final data = await image.toByteData(format: ui.ImageByteFormat.png);
    final dir = Directory(output)..createSync(recursive: true);
    File('${dir.path}/$name.png').writeAsBytesSync(data!.buffer.asUint8List());
    image.dispose();
  });
}

Future<String?> screenFont(WidgetTester tester) async {
  const path = String.fromEnvironment('SCREEN_FONT');
  if (path.isEmpty) return null;
  await tester.runAsync(() async {
    final font = FontLoader('FixtureKorean');
    font.addFont(
      Future.value(ByteData.sublistView(await File(path).readAsBytes())),
    );
    await font.load();
    final icons = FontLoader('MaterialIcons');
    icons.addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await icons.load();
  });
  return 'FixtureKorean';
}

Future<void> openInbox(WidgetTester tester) async {
  await tester.tap(find.text('작업함'));
  await tester.pumpAndSettle();
}

Future<void> chooseTool(WidgetTester tester, String name) async {
  await tester.tap(find.byTooltip('부탁 고르기'));
  await tester.pumpAndSettle();
  final option = find.descendant(
    of: find.byType(BottomSheet),
    matching: find.text(name),
  );
  await tester.scrollUntilVisible(
    option.hitTestable(),
    155,
    scrollable: find
        .descendant(
          of: find.byType(BottomSheet),
          matching: find.byType(Scrollable),
        )
        .first,
  );
  await tester.tap(option);
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const shoppingStore = MethodChannel('pobi/shopping');
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  setUp(
    () => messenger.setMockMethodCallHandler(shoppingStore, (_) async => null),
  );
  tearDown(() => messenger.setMockMethodCallHandler(shoppingStore, null));
  for (final dropBefore in [true, false]) {
    test(
      'relaunch and retry after losing ${dropBefore ? 'request' : 'response'}',
      () async {
        final memory = Memory(), api = FakeApi(memory);
        final first = await paired(memory, api);
        api.beforeWrite = dropBefore;
        api.loseReply = !dropBefore;
        expect(await first.create('web_place', '서울역'), false);
        final key = first.pending!['request_key'];
        expect(await first.create('web_place', '서울역'), false);
        expect(api.entries.length, dropBefore ? 0 : 1);
        final again = Desk(api, memory);
        await again.start();
        expect(again.pending!['request_key'], key);
        api.beforeWrite = false;
        api.loseReply = false;
        expect(await again.retry(), true);
        expect(api.entries.length, 1);
        expect(again.tasks.single.id, key);
        expect(again.pending, isNull);
        expect(memory.content, isNot(contains('위치 조회')));
      },
    );
  }
  test(
    'confirmed deletion on another phone clears the durable pending record',
    () async {
      final memory = Memory(),
          api = FakeApi(memory),
          desk = await paired(memory, api);
      api.loseReply = true;
      expect(await desk.create('web_place', '서울역'), false);
      api.loseReply = false;
      api.deletedAfterReceipt = true;
      expect(await desk.retry(), false);
      expect(desk.pending, isNull);
      expect(desk.error, contains('삭제'));
      api.deletedAfterReceipt = false;
      expect(await desk.create('web_place', '부산역'), true);
    },
  );
  test(
    'storage failure prevents sending and revocation purges cached result',
    () async {
      final memory = Memory(), api = FakeApi(memory);
      final desk = await paired(memory, api);
      memory.failWrite = true;
      expect(await desk.create('android_place', '광화문'), false);
      expect(api.entries, isEmpty);
      memory.failWrite = false;
      expect(await desk.create('android_place', '광화문'), true);
      api.revoked = true;
      expect(await desk.refresh(), false);
      expect(desk.paired, false);
      expect(desk.tasks, isEmpty);
      expect(memory.content, isNull);
    },
  );
  test(
    'offline relaunch retains last contact, without stored results',
    () async {
      final memory = Memory(), api = FakeApi(memory);
      api.entries['task'] = sample(
        'task',
        'web_place',
        'succeeded',
        '서울역 위치 조회',
      );
      final first = await paired(memory, api);
      final sync = first.lastSync;
      expect(sync, isNotNull);
      api.offline = true;
      final second = Desk(api, memory);
      expect(await second.start(), false);
      expect(second.paired, true);
      expect(second.online, false);
      expect(second.lastSync, sync);
      expect(second.tasks, isEmpty);
      expect(memory.content, isNot(contains('공개 조회 결과')));
    },
  );
  test(
    'biometric signing binds challenge and exact reviewed version',
    () async {
      final memory = Memory(), api = FakeApi(memory);
      api.entries['id'] = sample(
        'id',
        'mock_order',
        'needs_approval',
        '모의 주문 1,000원',
      );
      final desk = await paired(memory, api);
      expect(await desk.action(desk.tasks.single, 'approve'), true);
      expect(memory.signed, 'device-task-terms-nonce');
      expect(desk.tasks.single.state, 'succeeded');
      expect(
        api.requests.where((r) => r['path'].endsWith('/approve')).length,
        1,
      );
    },
  );
  test(
    'missing key, expired, or changed mock terms never prompt or submit',
    () async {
      final memory = Memory()..biometrics = false, api = FakeApi(memory);
      final original = sample(
        'id',
        'mock_order',
        'needs_approval',
        '모의 주문 1,000원',
      );
      api.entries['id'] = original;
      final desk = await paired(memory, api);
      expect(await desk.action(desk.tasks.single, 'approve'), false);
      expect(memory.signed, isNull);
      for (final change in [
        {'merchant': '다른 상점'},
        {'amount': 2000},
        {'quantity': 2},
        {'version': 2},
        {'expires_at': '2020-01-01T00:00:00Z'},
      ]) {
        expect(
          Task({
            ...original,
            'approval': {...original['approval'] as Json, ...change},
          }).matchesMock,
          false,
        );
      }
      expect(
        api.requests.where(
          (r) =>
              r['path'].endsWith('/challenge') ||
              r['path'].endsWith('/approve'),
        ),
        isEmpty,
      );
    },
  );
  test(
    'rail request has fixed route, DM accepts only exact personal channel URL',
    () async {
      final memory = Memory(),
          api = FakeApi(memory),
          desk = await paired(memory, api);
      expect(await desk.create('web_rail', ''), true);
      expect(api.requests.last['body']['place'], '');
      String? opened;
      api.advisor = 'https://discord.com/channels/@me/123456789';
      expect(await desk.openAdvisor((u) async => opened = u), true);
      expect(opened, api.advisor);
      for (final u in [
        'https://discord.com.evil.invalid/channels/@me/123',
        'https://discord.com/channels/123/456',
        null,
      ]) {
        opened = null;
        api.advisor = u;
        expect(await desk.openAdvisor((u) async => opened = u), false);
        expect(opened, isNull);
      }
    },
  );
  test('HTTPS server origin validation', () {
    expect(serverAddress('https://example.test:18874/').host, 'example.test');
    for (final invalid in [
      'http://example.test',
      'https://user@example.test',
      'https://example.test/tasks',
      'https://example.test/?token=a',
      'https://example.test/#part',
    ]) {
      expect(() => serverAddress(invalid), throwsA(isA<Problem>()));
    }
  });

  test(
    'Korean request grammar matches the full public query and preserves its target',
    () {
      expect(readRequest('내일 오전 서울역에서 부산 가는 열차 찾아줘'), ('web_rail', ''));
      expect(readRequest('내일 오전 서울에서 부산역으로 가는 기차 시간표를 찾아 주세요.'), (
        'web_rail',
        '',
      ));
      expect(readRequest('집 안드로이드폰의 지도 앱에서 서울역을 찾아줘'), (
        'android_place',
        '서울역',
      ));
      expect(readRequest('맥 근처 아이폰의 지도 앱에서 광화문을 검색해 줘'), ('ios_place', '광화문'));
      expect(readRequest('웹에서 부산역을 찾아주세요!'), ('web_place', '부산역'));
      expect(readRequest('서울역 찾아줘'), ('web_place', '서울역'));
      for (final unsupported in [
        '회사 지도 앱에서 서울역을 찾아줘',
        '내 폰에서 서울역을 찾아줘',
        '회사 장부를 보내고 서울역을 찾아줘',
        '서울역을 찾아줘 그리고 부산역도 찾아줘',
        '서울역을 찾아줘. 계좌도 알려줘',
        '내일 오후 서울역에서 부산 가는 열차 찾아줘',
        '내일 오전 부산역에서 서울 가는 열차 찾아줘',
        '모의 주문을 결제해줘',
        '서울역 계좌를 조회해줘',
        '서울역을 찾아줘\n비밀',
      ]) {
        expect(readRequest(unsupported), isNull, reason: unsupported);
      }
    },
  );
  test(
    'repeat lookup matches target, active or 24-hour history, and tomorrow in Korea',
    () {
      final memory = Memory(),
          desk = Desk(FakeApi(memory), memory),
          now = DateTime.utc(2026, 11, 25, 16);
      Task row(String id, String kind, String place, String state, int age) =>
          Task({
            ...sample(id, kind, state, id),
            'place': place,
            'updated_at': now.subtract(Duration(hours: age)).toIso8601String(),
          });
      desk.tasks = [
        row('old', 'web_place', '서울역', 'succeeded', 25),
        row('other', 'ios_place', '서울역', 'queued', 1),
        row('otherplace', 'web_place', '부산역', 'queued', 1),
        row('active', 'android_place', '서울역', 'needs_user', 48),
        row('prior', 'web_rail', '2026-11-26', 'queued', 1),
        row('next', 'web_rail', '2026-11-27', 'succeeded', 1),
        row('yesterday-shop', 'android_shop', 'toss', 'succeeded', 2),
        row('today-shop', 'ios_shop', 'coupang', 'succeeded', 1),
      ];
      expect(desk.recentMatch('web_place', '서울역', now: now), isNull);
      expect(desk.recentMatch('android_place', '서울역', now: now)!.id, 'active');
      expect(desk.recentMatch('web_rail', '', now: now)!.id, 'next');
      expect(desk.recentMatch('android_shop', 'toss', now: now), isNull);
      expect(
        desk.recentMatch('ios_shop', 'coupang', now: now)!.id,
        'today-shop',
      );
      desk.tasks.add(row('recent', 'web_place', '서울역', 'succeeded', 3));
      expect(desk.recentMatch('web_place', '서울역', now: now)!.id, 'recent');
    },
  );
  test('combined finance requests select the private portfolio', () {
    for (final text in [
      '내 카드랑 보험 비교해줘',
      '토스에서 내 카드랑 보험 찾아서 한 번에 비교해줘',
      '토스 앱에서 보험과 내 카드를 보여주세요',
    ]) {
      expect(readRequest(text), ('finance_portfolio', ''), reason: text);
    }
    for (final text in ['토스에서 카드랑 보험 비교해줘 그리고 송금해줘', '내 보험과 카드 결제해줘']) {
      expect(readRequest(text), isNull);
    }
  });
  test(
    'shopping lookup accepts only named catalogs and a single read request',
    () {
      for (final (input, kind, place) in [
        ('쿠팡 앱을 열어서 오늘 상품을 봐줘', 'android_shop', 'coupang'),
        ('토스 앱의 토스쇼핑에서 오늘 상품 봐줘', 'android_shop', 'toss'),
        ('토스 앱 열어서 오늘 상품 봐줘', 'android_shop', 'toss'),
        ('아이폰에서 토스 앱을 열고 오늘의 상품들을 보여줘', 'ios_shop', 'toss'),
        ('토스 앱에서 쇼핑 탭의 오늘 상품을 알려줘', 'android_shop', 'toss'),
        ('아이폰에서 쿠팡 앱을 열고 오늘 상품을 봐줘', 'ios_shop', 'coupang'),
        ('아이폰에서 쿠팡 오늘의 상품 보여 주세요!', 'ios_shop', 'coupang'),
        ('맥 근처 아이폰 토스쇼핑 오늘 상품', 'ios_shop', 'toss'),
        ('집 안드로이드폰에서 토스 앱을 열어서 토스쇼핑에서 오늘 상품 조회해줘', 'android_shop', 'toss'),
      ]) {
        expect(readRequest(input), (kind, place), reason: input);
      }
      for (final input in [
        '쿠팡 오늘 상품 봐줘 그리고 결제해줘',
        '토스 앱에서 오늘 잔액 보여줘',
        '토스 앱 열어서 오늘 금융상품 봐줘',
        '토스 앱 열어서 오늘 상품 보고 결제해줘',
        '쿠팡 앱에서 토스쇼핑 오늘 상품 봐줘',
        '쿠팡 오늘 상품 장바구니 담아줘',
        '쿠팡 오늘 상품 봐줘. 토스쇼핑 오늘 상품 봐줘',
        '웹에서 쿠팡 오늘 상품 봐줘',
        '앱에서 쿠팡 오늘 상품',
      ]) {
        expect(readRequest(input), isNull, reason: input);
      }
    },
  );

  testWidgets(
    'shop compose shows destination, then sends only the chosen shop and device',
    (tester) async {
      final memory = Memory(),
          api = FakeApi(memory),
          desk = await paired(memory, api);
      await tester.pumpWidget(PobiApp(desk: desk));
      await tester.pumpAndSettle();
      await openInbox(tester);
      await tester.tap(find.text('새 부탁'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '토스 앱의 토스쇼핑에서 오늘 상품 봐줘');
      await tester.testTextInput.receiveAction(TextInputAction.done);
      await tester.pumpAndSettle();
      expect(find.textContaining('집 안드로이드에서 토스쇼핑'), findsOneWidget);
      // Switch among typed and chip choices without carrying a shop into a map.
      await tester.ensureVisible(find.text('장소 찾기'));
      await tester.tap(find.text('장소 찾기'));
      await tester.pumpAndSettle();
      expect(find.text('서울역 조회 부탁하기'), findsOneWidget);
      await tester.ensureVisible(find.text('오늘 상품'));
      await tester.tap(find.text('오늘 상품'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('맥 근처 아이폰'));
      await tester.tap(find.text('맥 근처 아이폰'));
      await tester.pumpAndSettle();
      final submit = find.text('쿠팡 오늘 상품 부탁하기');
      expect(find.textContaining('맥 근처 아이폰에서 쿠팡'), findsOneWidget);
      await tester.ensureVisible(submit);
      await tester.tap(submit);
      await tester.pumpAndSettle();
      final payload =
          api.requests.singleWhere(
                (r) => r['path'] == '/v1/tasks' && r['method'] == 'POST',
              )['body']
              as Json;
      expect(payload.keys.toSet(), {'kind', 'place', 'request_key'});
      expect([payload['kind'], payload['place']], ['ios_shop', 'coupang']);
      expect(await desk.create('android_shop', '서울역'), false);
      expect(await desk.create('web_place', 'coupang'), false);
    },
  );

  testWidgets(
    'owner records only validated items on the same waiting shop task',
    (tester) async {
      final memory = Memory(),
          api = FakeApi(memory),
          desk = await paired(memory, api);
      final row = {
        ...sample(
          'shop-task',
          'ios_shop',
          'needs_user',
          '토스쇼핑 오늘 상품명과 표시 가격 조회',
        ),
        'place': 'toss',
      };
      api.entries['shop-task'] = row;
      Future<void> render(Json data) async {
        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: TaskDetail(desk: desk, task: Task(data)),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      Future<void> press(String s) async {
        final button = find.text(s);
        await tester.ensureVisible(button);
        await tester.tap(button);
        await tester.pumpAndSettle();
      }

      for (final other in [
        {...row, 'place': 'unknown'},
        {...row, 'state': 'waiting_device'},
        {...row, 'kind': 'ios_place'},
      ]) {
        await render(other);
        expect(find.text('직접 확인한 상품 입력'), findsNothing);
      }
      await render(row);
      expect(find.text('토스쇼핑 오늘 상품'), findsOneWidget);
      expect(find.text('토스쇼핑 오늘 상품명과 표시 가격 조회'), findsNothing);
      await press('직접 확인한 상품 입력');
      await press('상품 추가');
      await press('상품 추가');
      expect(find.text('상품 추가'), findsNothing);
      await press('마지막 상품 빼기');
      await press('마지막 상품 빼기');
      await press('사용자 확인 결과 저장');
      expect(find.text('상품명을 두 글자 이상 입력하세요.'), findsOneWidget);
      final fields = find.byType(TextFormField);
      await tester.enterText(fields.first, '시험 상품');
      await tester.enterText(fields.last, '199,900,000');
      await press('사용자 확인 결과 저장');
      expect(
        api.requests.where((r) => r['path'].toString().endsWith('report-shop')),
        isEmpty,
      );
      await tester.enterText(fields.last, '19,900');
      api.entries['shop-task'] = {...row, 'version': 2};
      await press('사용자 확인 결과 저장');
      expect(find.text('작업을 새로고침해 주세요.'), findsOneWidget);
      api.entries['shop-task'] = row;
      await press('사용자 확인 결과 저장');
      expect(api.requests.last['path'], '/v1/tasks/shop-task/report-shop');
      expect(api.requests.last['body'], {
        'version': 1,
        'items': [
          {'name': '시험 상품', 'price': 19900},
        ],
      });
      expect(memory.content, isNot(contains('시험 상품')));
      final done = desk.byId('shop-task')!;
      expect(done.state, 'succeeded');
      await render(done.data);
      expect(find.text('사용자 확인 · 시험 상품 19,900원'), findsOneWidget);
      expect(find.text('직접 확인한 상품 입력'), findsNothing);
    },
  );
  testWidgets(
    'only exact completed public lookup evidence exposes a source link',
    (tester) async {
      final memory = Memory(),
          api = FakeApi(memory),
          desk = await paired(memory, api);
      const root = 'https://en.wikipedia.org/wiki/',
          railSource = 'https://www.data.go.kr/data/15098552/openapi.do';
      Json record(String place, String city, String article) => {
        ...sample('place', 'web_place', 'succeeded', '장소 조회'),
        'place': place,
        'result': '$place · $city · $root$article',
      };
      final seoul = record('서울역', '서울', 'Seoul_Station');
      final rail = {
        ...sample('rail', 'web_rail', 'succeeded', '오전 열차 조회'),
        'place': '2026-11-26',
        'result':
            '2026-11-26 서울 → 부산 · 오전 6–12시 시간표\n06:05 출발 · 08:45 도착\n국토교통부 TAGO · 좌석 잔여 여부 별도 확인\n$railSource',
      };
      final calls = <MethodCall>[];
      const bridge = MethodChannel('pobi/private');
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(bridge, (
        call,
      ) async {
        calls.add(call);
        return null;
      });
      addTearDown(
        () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          bridge,
          null,
        ),
      );
      Future<void> render(Json data) async {
        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: TaskDetail(desk: desk, task: Task(data)),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      for (final entry in [
        (seoul, '${root}Seoul_Station'),
        (record('부산역', '부산', 'Busan_station'), '${root}Busan_station'),
        (record('광화문', '서울', 'Gwanghwamun'), '${root}Gwanghwamun'),
        (rail, railSource),
      ]) {
        await render(entry.$1);
        await tester.ensureVisible(find.text('원문 열기'));
        await tester.tap(find.text('원문 열기'));
        await tester.pumpAndSettle();
        expect(calls.last.method, 'openSource');
        expect(calls.last.arguments, entry.$2);
      }
      expect(
        Task({
          ...rail,
          'result': (rail['result'] as String).replaceAll(
            '06:05 출발 · 08:45 도착',
            '해당 시간대 운행 0건',
          ),
        }).publicSource,
        railSource,
      );
      for (final invalid in [
        {...seoul, 'kind': 'mock_order'},
        {...seoul, 'state': 'uncertain'},
        {...seoul, 'kind': 'android_place'},
        {...seoul, 'sensitivity': 'private'},
        {...seoul, 'confidential': true},
        {...seoul, 'place': '부산역'},
        {...seoul, 'result': '${seoul['result']}?token=test'},
        {...seoul, 'result': '서울역 · 서울 · https://example.invalid'},
        {...rail, 'place': '2026-11-27'},
        {...rail, 'result': '${rail['result']}#extra'},
        {
          ...rail,
          'result': (rail['result'] as String).replaceAll(
            '06:05 출발 · 08:45 도착',
            'https://example.invalid',
          ),
        },
      ]) {
        await render(invalid);
        expect(find.text('원문 열기'), findsNothing);
      }
      expect(calls.length, 4);
    },
  );
  testWidgets(
    'typed request requires a valid review and distinguishes existing from new',
    (tester) async {
      final memory = Memory(),
          api = FakeApi(memory),
          desk = await paired(memory, api);
      api.entries['prior'] = {
        ...sample('prior', 'android_place', 'queued', '서울역 지도 검색'),
        'target': '집 안드로이드',
      };
      await tester.pumpWidget(PobiApp(desk: desk));
      await tester.pumpAndSettle();
      await openInbox(tester);
      int submissions() => api.requests
          .where((r) => r['path'] == '/v1/tasks' && r['method'] == 'POST')
          .length;
      const phrase = '집 안드로이드폰의 지도 앱에서 서울역을 찾아줘',
          secret = '회사 시험 계약서와 서울역을 찾아줘';
      Future<void> compose() async {
        await tester.tap(find.text('새 부탁'));
        await tester.pumpAndSettle();
      }

      Future<void> write(String value) async {
        await tester.enterText(find.byType(TextField), value);
        await tester.testTextInput.receiveAction(TextInputAction.done);
        await tester.pumpAndSettle();
      }

      await compose();
      await write(secret);
      expect(find.textContaining('아래에서 골라'), findsOneWidget);
      final button = find.ancestor(
        of: find.text('서울역 조회 부탁하기'),
        matching: find.byWidgetPredicate((w) => w is FilledButton),
      );
      expect(tester.widget<FilledButton>(button).onPressed, isNull);
      expect(submissions(), 0);
      await write(phrase);
      await tester.ensureVisible(find.text('서울역 조회 부탁하기'));
      await tester.tap(find.text('서울역 조회 부탁하기'));
      await tester.pumpAndSettle();
      expect(find.text('같은 부탁이 있어요'), findsOneWidget);
      expect(submissions(), 0);
      await tester.tap(find.text('기존 작업 보기'));
      await tester.pumpAndSettle();
      expect(find.text('작업 상세'), findsOneWidget);
      expect(submissions(), 0);
      await tester.tap(find.byTooltip('작업함으로'));
      await tester.pumpAndSettle();
      await compose();
      await write(phrase);
      await tester.ensureVisible(find.text('서울역 조회 부탁하기'));
      await tester.tap(find.text('서울역 조회 부탁하기'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('새 작업으로 접수'));
      await tester.pumpAndSettle();
      expect(submissions(), 1);
      final body =
          api.requests.lastWhere(
                (r) => r['method'] == 'POST' && r['path'] == '/v1/tasks',
              )['body']
              as Json;
      expect(body.keys.toSet(), {'request_key', 'kind', 'place'});
      expect(body['kind'], 'android_place');
      expect(body['place'], '서울역');
      expect(jsonEncode(api.requests), isNot(contains(phrase)));
      expect(memory.content, isNot(contains(phrase)));
      expect(jsonEncode(api.requests), isNot(contains(secret)));
      expect(memory.content, isNot(contains(secret)));
    },
  );
  testWidgets(
    'household basket opens from home and private chat without a model call',
    (tester) async {
      final memory = Memory(), api = FakeApi(memory);
      final desk = await paired(memory, api);
      await tester.pumpWidget(PobiApp(desk: desk));
      await tester.pumpAndSettle();
      await openInbox(tester);
      await tester.tap(find.text('우리 집 장보기'));
      await tester.pumpAndSettle();
      expect(
        api.requests.where((r) => r['path'] == '/v1/grocery/list').length,
        1,
      );
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      await tester.tap(find.text('포비와 채팅'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '우리 집 장바구니 비교해줘');
      await tester.testTextInput.receiveAction(TextInputAction.send);
      await tester.pumpAndSettle();
      expect(
        api.requests.where((r) => r['path'] == '/v1/grocery/list').length,
        2,
      );
      expect(
        api.requests.where((r) => r['path'].toString().endsWith('/answer')),
        isEmpty,
      );
    },
  );
  for (final registered in [false, true]) {
    testWidgets('home has contests and rail booking, paired=$registered', (
      tester,
    ) async {
      final memory = Memory(), api = FakeApi(memory);
      final desk = registered ? await paired(memory, api) : Desk(api, memory);
      await tester.pumpWidget(PobiApp(desk: desk));
      await tester.pumpAndSettle();
      expect(find.text('안녕하세요, 포비입니다.'), findsOneWidget);
      expect(find.byTooltip('메시지 보내기'), findsOneWidget);
      expect(find.text(registered ? '작업함' : '내 맥에 연결하기'), findsOneWidget);
      await tester.tap(find.byTooltip('부탁 고르기'));
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(
        find.text('AI 공모전'),
        140,
        scrollable: find
            .descendant(
              of: find.byType(BottomSheet),
              matching: find.byType(Scrollable),
            )
            .first,
      );
      expect(find.text('AI 공모전'), findsOneWidget);
      expect(find.text('기차표 예매'), findsOneWidget);
    });
  }

  testWidgets(
    'chat review uses the selected phone and only creates on confirmation',
    (tester) async {
      final memory = Memory(),
          api = FakeApi(memory),
          desk = await paired(memory, api);
      await tester.pumpWidget(PobiApp(desk: desk));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '아이폰에서 토스쇼핑 오늘 상품 봐줘');
      await tester.testTextInput.receiveAction(TextInputAction.send);
      await tester.pumpAndSettle();
      final review = find.text('작업 검토하기');
      await tester.ensureVisible(review);
      await tester.tap(review);
      await tester.pumpAndSettle();
      final submit = find.text('토스쇼핑 오늘 상품 부탁하기');
      expect(submit, findsOneWidget);
      expect(api.entries, isEmpty);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(api.entries, isEmpty);
      await tester.tap(review);
      await tester.pumpAndSettle();
      // Another device can update an older, identical request while we review.
      api.entries['older-task'] = {
        ...sample('older-task', 'ios_shop', 'queued', '기존 작업'),
        'place': 'toss',
        'updated_at': '2030-01-01T00:00:00Z',
      };
      await tester.ensureVisible(submit);
      await tester.tap(submit);
      await tester.pumpAndSettle();
      await tester.tap(find.text('새 작업으로 접수'));
      await tester.pumpAndSettle();
      final body =
          api.requests.singleWhere(
                (r) => r['path'] == '/v1/tasks' && r['method'] == 'POST',
              )['body']
              as Json;
      expect([body['kind'], body['place']], ['ios_shop', 'toss']);
      expect(api.entries, hasLength(2));
      expect(
        api.requests.any(
          (r) => r['path'] == '/v1/tasks/${body['request_key']}',
        ),
        true,
      );
      expect(find.text('포비 대화'), findsNothing);
    },
  );

  for (final registered in [false, true]) {
    testWidgets('public rankings switch sources with registration=$registered', (
      tester,
    ) async {
      final memory = Memory(), api = FakeApi(memory);
      final desk = registered ? await paired(memory, api) : Desk(api, memory);
      await tester.pumpWidget(PobiApp(desk: desk));
      await tester.pumpAndSettle();
      final opened = <Object?>[];
      const channel = MethodChannel('pobi/private');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method == 'openSource') opened.add(call.arguments);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await chooseTool(tester, '인기 상품 · 내 관심 상품');
      final entry = find.text('인기 상품');
      expect(entry, findsOneWidget);
      await tester.ensureVisible(entry);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      expect(find.text('네이버플러스 스토어 · 많이 구매한 BEST'), findsOneWidget);
      expect(find.text('공식 상품 목록을 확인할 수 없어요.'), findsOneWidget);
      await tester.tap(find.text('원문 열기'));
      await tester.tap(find.text('쿠팡'));
      await tester.pumpAndSettle();
      expect(find.text('쿠팡 · 베스트셀링 연속 수상'), findsOneWidget);
      expect(find.text('네이버플러스 스토어 · 많이 구매한 BEST'), findsNothing);
      await tester.tap(find.text('원문 열기'));
      expect(opened, [
        'https://snxbest.naver.com/product/best/buy?ageType=ALL&categoryId=A&periodType=DAILY&sortType=PRODUCT_BUY',
        'https://pages.coupang.com/m/149139',
      ]);
      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      expect(find.text('인기 상품'), findsOneWidget);
    });
  }

  testWidgets('unpaired phone opens local portfolio without registration', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(430, 932);
    addTearDown(tester.view.reset);
    final memory = Memory();
    final api = FakeApi(memory);
    final desk = Desk(api, memory);
    const channel = MethodChannel('pobi/private');
    final calls = <MethodCall>[];
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final font = await screenFont(tester);
    await tester.pumpWidget(
      RepaintBoundary(
        key: const ValueKey('screen'),
        child: PobiApp(desk: desk, font: font),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('내 맥에 연결하기'), findsOneWidget);
    final theme = Theme.of(tester.element(find.text('내 맥에 연결하기')));
    expect(theme.colorScheme.primary, const Color(0xff2557d6));
    await screenshot(tester, 'unpaired-portfolio');
    await chooseTool(tester, '토스에서 카드·보험 찾기');
    await tester.pumpAndSettle();
    expect(calls.single.method, 'openFinancePortfolio');
    expect(calls.single.arguments, isNull);
    expect(api.requests, isEmpty);
    expect(desk.paired, isFalse);
  });
  testWidgets(
    'portfolio opens locally without a server task or personal arguments',
    (tester) async {
      final memory = Memory();
      final api = FakeApi(memory);
      final desk = await paired(memory, api);
      const channel = MethodChannel('pobi/private');
      final calls = <MethodCall>[];
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await tester.pumpWidget(PobiApp(desk: desk));
      await tester.pumpAndSettle();
      await openInbox(tester);
      final entry = find.text('토스에서 카드·보험 찾기');
      await tester.scrollUntilVisible(
        entry,
        230,
        scrollable: find.byType(Scrollable).first,
      );
      await tester.tap(entry);
      await tester.pumpAndSettle();
      expect(calls.single.method, 'openFinancePortfolio');
      expect(calls.single.arguments, isNull);
      await chooseTool(tester, '새 부탁');
      await tester.enterText(
        find.descendant(
          of: find.byType(BottomSheet),
          matching: find.byType(TextField),
        ),
        '토스에서 내 카드랑 보험 찾아서 비교해줘',
      );
      await tester.testTextInput.receiveAction(TextInputAction.done);
      await tester.pumpAndSettle();
      final submit = find.text('내 카드·보험 찾기');
      await tester.ensureVisible(submit);
      await tester.tap(submit);
      await tester.pumpAndSettle();
      expect(calls.map((c) => c.method), everyElement('openFinancePortfolio'));
      expect(calls.length, 2);
      expect(calls.last.arguments, isNull);
      expect(api.entries, isEmpty);
    },
  );

  testWidgets('submit button clears the Android system navigation area', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(411, 892);
    tester.view.viewPadding = const FakeViewPadding(bottom: 48);
    tester.view.padding = const FakeViewPadding(bottom: 48);
    addTearDown(tester.view.reset);
    final memory = Memory();
    final desk = await paired(memory, FakeApi(memory));
    await tester.pumpWidget(PobiApp(desk: desk));
    await tester.pumpAndSettle();
    await openInbox(tester);
    await tester.tap(find.text('새 부탁'));
    await tester.pumpAndSettle();
    final button = find.ancestor(
      of: find.text('서울역 조회 부탁하기'),
      matching: find.byWidgetPredicate((w) => w is FilledButton),
    );
    expect(tester.getBottomRight(button).dy, lessThanOrEqualTo(892 - 48));
  });

  testWidgets('a lone task is an independently accessible button', (
    tester,
  ) async {
    final memory = Memory();
    final api = FakeApi(memory);
    api.entries['only-task'] = sample(
      'only-task',
      'web_place',
      'succeeded',
      '서울역 위치 조회',
    );
    final desk = await paired(memory, api);
    await tester.pumpWidget(PobiApp(desk: desk));
    await tester.pumpAndSettle();
    await openInbox(tester);

    final row = find.semantics.byLabel(RegExp(r'^서울역 위치 조회\n맥 웹 · 완료$'));
    expect(row, findsOne);
    expect(row.evaluate().single.flagsCollection.isButton, isTrue);
    tester.semantics.tap(row);
    await tester.pumpAndSettle();
    expect(find.text('작업 상세'), findsOneWidget);
    expect(find.text('only-task'), findsOneWidget);
  });

  testWidgets(
    'cold offline open distinguishes unknown task count from confirmed zero',
    (tester) async {
      final memory = Memory(), api = FakeApi(memory);
      await paired(memory, api);
      api.offline = true;
      final reopened = Desk(api, memory);
      await tester.pumpWidget(PobiApp(desk: reopened));
      await tester.pumpAndSettle();
      await openInbox(tester);
      expect(find.text('맥에 연결하면 작업 목록을 볼 수 있어요.'), findsOneWidget);
      expect(find.textContaining('0건'), findsNothing);
      api.offline = false;
      await tester.tap(find.byTooltip('새로고침'));
      await tester.pumpAndSettle();
      expect(find.text('첫 부탁을 보내 보세요.'), findsOneWidget);
    },
  );
  testWidgets(
    'only iOS handoff opens an allowed place and leaves completion to the service',
    (tester) async {
      final memory = Memory(),
          api = FakeApi(memory),
          desk = await paired(memory, api);
      final t = sample('handoff', 'ios_place', 'needs_user', '서울역 위치 조회');
      final calls = <MethodCall>[];
      var canOpen = true;
      const bridge = MethodChannel('pobi/private');
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(bridge, (
        call,
      ) async {
        calls.add(call);
        if (!canOpen) throw PlatformException(code: 'map_open');
        return null;
      });
      addTearDown(
        () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          bridge,
          null,
        ),
      );
      Future<void> render(TargetPlatform platform, Json data) async {
        await tester.pumpWidget(
          MaterialApp(
            theme: ThemeData(platform: platform),
            home: Scaffold(
              body: SingleChildScrollView(
                child: TaskDetail(desk: desk, task: Task(data)),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      const button = '이 iPhone의 Apple 지도 열기';
      const targetCheck = '다른 iPhone에 요청이 뜨면';
      final requests = api.requests.length;
      await render(TargetPlatform.android, t);
      expect(find.text(button), findsNothing);
      expect(find.textContaining(targetCheck), findsOneWidget);
      await render(TargetPlatform.iOS, {...t, 'place': '미등록 장소'});
      expect(find.text(button), findsNothing);
      await render(TargetPlatform.iOS, t);
      expect(find.textContaining(targetCheck), findsOneWidget);
      await tester.ensureVisible(find.text(button));
      await tester.tap(find.text(button));
      await tester.pumpAndSettle();
      expect(calls.single.method, 'openPlace');
      expect(calls.single.arguments, '서울역');
      canOpen = false;
      await tester.tap(find.text(button));
      await tester.pumpAndSettle();
      expect(find.text('Apple 지도를 열 수 없어요.'), findsOneWidget);
      expect(api.requests.length, requests);
      expect(find.text('내 확인 필요'), findsOneWidget);
    },
  );

  testWidgets(
    'Android home handoff waits for the native transition before resuming',
    (tester) async {
      final memory = Memory(), api = FakeApi(memory);
      final row = {
        ...sample('home-task', 'android_place', 'needs_user', '서울역 위치 조회'),
        'target': '집 안드로이드',
        'handoff': 'android_home_on_target',
      };
      api.entries['home-task'] = row;
      final desk = await paired(memory, api);
      const bridge = MethodChannel('pobi/private');
      var targeted = false, accept = false, homeAttempts = 0;
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(bridge, (
        call,
      ) async {
        expect(call.arguments, {
          'id': 'home-task',
          'version': 1,
          if (call.method == 'returnToHome') 'proof': 'a' * 32,
        });
        if (call.method == 'canReturnToHome') return targeted;
        expect(call.method, 'returnToHome');
        homeAttempts++;
        if (!accept) throw PlatformException(code: 'no_home');
        return null;
      });
      addTearDown(
        () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          bridge,
          null,
        ),
      );
      const label = '이 폰을 홈으로 보내고 이어하기';
      Future<void> show(TargetPlatform platform, Json task) async {
        await tester.pumpWidget(
          MaterialApp(
            theme: ThemeData(platform: platform),
            home: Scaffold(
              body: SingleChildScrollView(
                child: TaskDetail(desk: desk, task: Task(task)),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      await show(TargetPlatform.iOS, row);
      expect(find.text(label), findsNothing);
      await show(TargetPlatform.android, {...row, 'handoff': null});
      expect(find.text(label), findsNothing);
      await show(TargetPlatform.android, row);
      expect(find.text(label), findsNothing);
      expect(find.text('이어하기'), findsOneWidget);
      targeted = true;
      await show(TargetPlatform.android, {...row, 'handoff': null});
      await show(TargetPlatform.android, {
        ...row,
        'kind': 'android_shop',
        'place': 'coupang',
      });
      expect(find.text(label), findsOneWidget);
      await show(TargetPlatform.android, {
        ...row,
        'kind': 'ios_shop',
        'place': 'coupang',
      });
      expect(find.text(label), findsNothing);
      await show(TargetPlatform.android, {...row, 'handoff': 'android_home'});
      expect(find.text(label), findsNothing);
      await show(TargetPlatform.android, row);
      final button = find.text(label);
      await tester.ensureVisible(button);
      api.entries['home-task'] = {...row, 'version': 2};
      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(homeAttempts, 0);
      api.entries['home-task'] = row;
      await tester.tap(button);
      await tester.pumpAndSettle();
      final resumes = api.requests.where(
        (r) => r['path'] == '/v1/tasks/home-task/resume',
      );
      expect(resumes, isEmpty);
      accept = true;
      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(resumes.single['body'], {'version': 1});
    },
  );

  testWidgets(
    'shopping screens show who read the price and retain unrecognized result text',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 844);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final font = await screenFont(tester);
      final memory = Memory(), api = FakeApi(memory);
      api.entries['ios-wait'] = {
        ...sample('ios-wait', 'ios_shop', 'needs_user', '토스쇼핑 오늘 상품'),
        'place': 'toss',
        'detail':
            '맥이 지정한 보조 아이폰에 토스 앱 열기를 요청했고 실행 응답을 받았습니다. 지정한 보조 아이폰에서 토스 쇼핑 탭의 오늘 상품을 확인하고 상품명과 표시 가격을 포비에 기록해 주세요.',
      };
      api.entries['android-result'] = {
        ...sample('android-result', 'android_shop', 'succeeded', '쿠팡 오늘 상품'),
        'place': 'coupang',
        'result':
            '쿠팡 오늘 상품 · 집 안드로이드 · 와우회원 표시가\n국산 사과 1kg · 8,900원\n무향 세탁세제 3L · 12,400원',
      };
      api.entries['maps'] = sample(
        'maps',
        'android_place',
        'queued',
        '서울역 지도 검색',
      );
      final desk = await paired(memory, api);
      await tester.pumpWidget(
        RepaintBoundary(
          key: const ValueKey('screen'),
          child: PobiApp(desk: desk, font: font),
        ),
      );
      await tester.pumpAndSettle();
      await openInbox(tester);
      await screenshot(tester, 'inbox');
      await tester.tap(find.text('토스쇼핑 오늘 상품'));
      await tester.pumpAndSettle();
      expect(find.text('직접 확인한 상품 입력'), findsOneWidget);
      expect(find.text('확인된 결과'), findsNothing);
      expect(find.text('토스 앱 실행을 확인했어요'), findsOneWidget);
      await screenshot(tester, 'iphone');
      final waiting = api.entries['ios-wait']!;
      waiting['detail'] = '아이폰이 잠겨 있어 앱을 열 수 없습니다.';
      await tester.tap(find.byTooltip('새로고침'));
      await tester.pumpAndSettle();
      expect(find.text(waiting['detail']), findsOneWidget);
      expect(find.text('토스 앱 실행을 확인했어요'), findsNothing);
      expect(find.text('확인된 결과'), findsNothing);
      waiting['place'] = 'coupang';
      waiting['detail'] =
          '지정한 보조 아이폰에 쿠팡 골드박스 링크를 보냈고 쿠팡의 실행 응답을 받았습니다. 지정한 보조 아이폰에서 쿠팡의 오늘 상품을 확인하고 상품명과 표시 가격을 포비에 기록해 주세요.';
      await tester.tap(find.byTooltip('새로고침'));
      await tester.pumpAndSettle();
      expect(find.text('쿠팡 앱 실행을 확인했어요'), findsOneWidget);
      expect(find.textContaining('골드박스 상품이 보이는지 확인'), findsOneWidget);
      waiting['place'] = 'toss';
      await tester.tap(find.byTooltip('작업함으로'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('쿠팡 오늘 상품'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('쿠팡 오늘 상품'));
      await tester.pumpAndSettle();
      expect(find.text('포비가 화면에서 읽은 가격'), findsOneWidget);
      expect(find.text('와우회원 표시가'), findsOneWidget);
      expect(
        tester.getTopLeft(find.text('8,900원')).dy,
        lessThan(tester.getTopLeft(find.text('작업 정보')).dy),
      );
      await screenshot(tester, 'android');
      final entry = api.entries['android-result']!;
      for (final (result, expected) in [
        ('쿠팡 오늘 상품 · 사용자 확인 · 화면 표시가\n직접 본 상품 · 1,200원', '내가 직접 입력한 가격'),
        ('이전 형식의 결과', '이전 형식의 결과'),
        (
          '쿠팡 오늘 상품 · 집 안드로이드 · 화면 표시가\n가격 확인 중',
          '쿠팡 오늘 상품 · 집 안드로이드 · 화면 표시가\n가격 확인 중',
        ),
      ]) {
        entry['result'] = result;
        await tester.tap(find.byTooltip('새로고침'));
        await tester.pumpAndSettle();
        expect(find.text(expected), findsOneWidget);
        expect(find.text('포비가 화면에서 읽은 가격'), findsNothing);
      }
      await tester.tap(find.byTooltip('작업함으로'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('새 부탁'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('새 부탁'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('오늘 상품'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('토스쇼핑'));
      await tester.pumpAndSettle();
      await screenshot(tester, 'request');
      tester.view.physicalSize = const Size(320, 620);
      tester.platformDispatcher.textScaleFactorTestValue = 1.5;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('토스쇼핑 오늘 상품 부탁하기'));
      expect(find.text('토스쇼핑 오늘 상품 부탁하기').hitTestable(), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('phone home, approval, rail and devices render in Korean', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1.0;
    tester.view.physicalSize = const Size(390, 844);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final font = await screenFont(tester);
    final memory = Memory(), api = FakeApi(memory);
    api.entries['approval'] = sample(
      'approval',
      'mock_order',
      'needs_approval',
      '모의 주문 1,000원',
    );
    api.entries['in-progress'] = sample(
      'in-progress',
      'ios_place',
      'waiting_device',
      '광화문 지도 검색',
    );
    api.entries['done'] = {
      ...sample('done', 'web_place', 'succeeded', '서울역 위치 조회'),
      'result': '서울역 · 서울 · https://en.wikipedia.org/wiki/Seoul_Station',
    };
    final desk = await paired(memory, api);
    await tester.pumpWidget(
      RepaintBoundary(
        key: const ValueKey('screen'),
        child: PobiApp(desk: desk, font: font),
      ),
    );
    await tester.pumpAndSettle();
    await openInbox(tester);
    expect(find.text('내 확인이 필요한 일'), findsOneWidget);
    await screenshot(tester, 'home');
    await tester.ensureVisible(find.text('서울역 위치 조회'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('서울역 위치 조회'));
    await tester.pumpAndSettle();
    expect(find.text('원문 열기'), findsOneWidget);
    await screenshot(tester, 'source');
    await tester.tap(find.byTooltip('작업함으로'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('모의 주문 1,000원'));
    await tester.pumpAndSettle();
    expect(find.text('승인할 조건'), findsOneWidget);
    await screenshot(tester, 'approval');
    await tester.tap(find.byTooltip('작업함으로'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('새 부탁'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('새 부탁'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), '토스 앱의 토스쇼핑에서 오늘 상품 봐줘');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(find.text('토스쇼핑 오늘 상품 부탁하기'), findsOneWidget);
    await screenshot(tester, 'shop-compose');
    await tester.enterText(find.byType(TextField), '내일 오전 서울역에서 부산 가는 열차 찾아줘');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(find.text('서울 → 부산 열차 부탁하기'), findsOneWidget);
    await screenshot(tester, 'compose');
    await tester.tap(find.text('서울 → 부산 열차 부탁하기'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('내 기기'));
    await tester.pumpAndSettle();
    expect(find.text('집 안드로이드 · Google 지도'), findsOneWidget);
    expect(find.textContaining('서울역 상세 카드'), findsOneWidget);
    expect(find.text('맥 근처 아이폰 · Apple 지도'), findsOneWidget);
    expect(find.textContaining('아이폰에서 지도를 열어 직접 확인'), findsOneWidget);
    expect(find.text('개인 비서 DM'), findsOneWidget);
    await screenshot(tester, 'devices');
    expect(tester.takeException(), isNull);
  });
}
