import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/grocery_import.dart';
import 'package:pobi_mobile/grocery_page.dart';
import 'package:pobi_mobile/grocery_repeat.dart';
import 'package:pobi_mobile/grocery_said_items.dart';
import 'package:pobi_mobile/pobi_chat.dart';

import 'widget_test.dart' show FakeApi, Memory, paired, screenFont, screenshot;

Json _quote(int amount) => {
  'matched': true,
  'dawn': true,
  'minimum_met': true,
  'eta': '2026-11-28T05:40:00+09:00',
  'items_total': amount,
  'extra': 0,
  'coupon': 0,
  'shipping': 0,
  'total': amount,
  'eligible': true,
  'reason': '주문 조건 확인',
};
Json _basket(String id, String title, int saving) => {
  'id': id,
  'version': 7,
  'title': title,
  'usual': 'coupang',
  'deadline': '2026-11-28T07:00:00+09:00',
  'items': [
    {'name': '우유', 'spec': '1L', 'quantity': 2},
    {'name': '계란', 'spec': '대란 30구', 'quantity': 1},
  ],
  'quotes': {
    'coupang': _quote(28000),
    'kurly': _quote(25500),
    'naver': {
      ..._quote(24700),
      'eligible': false,
      'reason': '필요한 시각보다 늦게 도착할 예정이에요.',
    },
  },
  'winners': ['kurly'],
  'expected_saving': 2500,
  'actual': {
    'store': 'kurly',
    'paid': 27000 - saving,
    'points': 1000,
    'matched': true,
    'status': 'delivered',
    'unplanned': false,
    'arrived_at': '2026-11-28T05:48:30+09:00',
    'paid_at': '2026-11-27T20:55:36.220+09:00',
  },
  'actual_saving': saving,
  'cash_difference': saving,
  'on_time': true,
  'reason': '평소 주문액과 실제 지출을 비교했어요.',
};

class _Api extends FakeApi {
  _Api(super.memory);
  final rows = <Json>[];
  final writes = <(String, Json)>[];
  int listCalls = 0, priorCalls = 0;
  bool conflict = false, reject = false, failOnce = false;
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/repurchase/owner/overview') {
      priorCalls++;
      return {
        'items': [
          {'product_name': '계란', 'option': '대란 30구', 'quantity': 1},
        ],
      };
    }
    if (!path.startsWith('/v1/grocery/')) {
      return super.call(origin, method, path, token: token, body: body);
    }
    if (reject) throw const Problem('맥을 다시 연결하세요.', 401);
    final action = path.split('/').last;
    if (action == 'list') {
      listCalls++;
      if (offline) throw const Problem('맥 연결을 확인해 주세요.', 503);
      return {'baskets': rows.toList()};
    }
    final b = body!;
    writes.add((action, b));
    if (failOnce) {
      failOnce = false;
      throw const Problem('연결이 끊겼어요.', 503);
    }
    if (conflict) throw const Problem('다른 변경이 저장됐어요.', 409);
    if (action == 'create') {
      final record = {
        ...b,
        'version': 1,
        'quotes': <String, dynamic>{},
        'winners': <String>[],
        'expected_saving': null,
        'actual': null,
        'actual_saving': null,
        'on_time': null,
        'reason': '지금 비교할 수 있는 주문서가 없어요.',
      };
      rows.insert(0, record);
      return record;
    }
    final idx = rows.indexWhere((r) => r['id'] == b['id']);
    final original = rows[idx];
    expect(original['version'], b['version']);
    return rows[idx] = {
      ...original,
      'version': original['version'] + 1,
      if (action == 'quote')
        'quotes': <String, dynamic>{
          ...original['quotes'],
          b['store']: {
            ...b,
            'total': null,
            'eligible': false,
            'reason': '배송 조건 미확인',
          },
        }
      else ...{
        'actual': {
          ...b,
          'paid_at': b['paid_at'] ?? '2026-11-27T20:55:36.220+09:00',
        },
        'actual_saving': null,
        'on_time': null,
      },
    };
  }
}

Future<void> _tap(WidgetTester t, Finder f) async {
  await t.ensureVisible(f);
  await t.pumpAndSettle();
  await t.tap(f);
  await t.pumpAndSettle();
}

Finder _field(String label) => find.widgetWithText(TextFormField, label);

void main() {
  late Desk desk;
  late _Api api;
  setUp(() async {
    final memory = Memory();
    api = _Api(memory);
    desk = await paired(memory, api);
  });
  Future<void> page(
    WidgetTester t, {
    GroceryRepeatRequest? repeat,
    List<Json> saidItems = const [],
  }) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(410, 860);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    final font = await screenFont(t);
    await t.pumpWidget(
      RepaintBoundary(
        key: const ValueKey('screen'),
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: pobiTheme(font: font),
          home: GroceryPage(desk: desk, repeat: repeat, saidItems: saidItems),
        ),
      ),
    );
    await t.pumpAndSettle();
  }

  testWidgets('세 곳의 현재 주문 조건과 제외 사유를 한 화면에서 본다', (t) async {
    final row = _basket('today', '우리 집 아침 장보기', 0);
    row['actual'] = null;
    row['quotes']['coupang'] = {
      ..._quote(28000),
      'items_total': 30000,
      'coupon': 2000,
    };
    row['quotes']['kurly'] = {
      ..._quote(29000),
      'items_total': 30000,
      'coupon': 5000,
      'shipping': 4000,
    };
    row['winners'] = ['coupang'];
    row['expected_saving'] = 0;
    final tomorrow = DateTime.now().toUtc().add(const Duration(hours: 33));
    final date = tomorrow.toIso8601String().substring(0, 10);
    row['deadline'] = '${date}T07:00:00+09:00';
    row['reason'] = '조건이 확인된 곳 중 가장 낮은 주문액이에요.';
    for (final entry in (row['quotes'] as Json).entries) {
      final time = entry.key == 'naver' ? '10:00' : '05:40';
      entry.value['eta'] = '${date}T$time:00+09:00';
    }
    api.rows.add(row);
    await page(t);
    await _tap(t, find.text('우리 집 아침 장보기'));
    expect(find.text('3곳 중 2곳 비교 가능'), findsOneWidget);
    expect(find.text('쿠팡이 컬리보다 1,000원 저렴해요.'), findsOneWidget);
    expect(
      find.text('쿠폰 할인 5,000원 · 배송비 4,000원').hitTestable(),
      findsOneWidget,
    );
    expect(
      find.textContaining(RegExp(r'도착 예정 \d{2}/\d{2} 05:40')).hitTestable(),
      findsNWidgets(2),
    );
    expect(find.textContaining('필요한 시각보다 늦게').hitTestable(), findsOneWidget);
    await screenshot(t, 'three-store-comparison');
    await t.pumpWidget(const SizedBox());
  });

  testWidgets('주문서와 다른 계산액은 두 금액과 제외 이유를 보여준다', (t) async {
    final row = _basket('repeat', '지난 품목으로 다시 장보기', 0);
    row['actual'] = null;
    row['winners'] = ['coupang'];
    row['expected_saving'] = null;
    row['quotes']['coupang'].addAll({
      'checkout_total': 28000,
      'checkout_match': 'matched',
    });
    row['quotes']['kurly'] = {
      ..._quote(25000),
      'items_total': 30000,
      'coupon': 5000,
      'checkout_total': 25500,
      'checkout_delta': 500,
      'checkout_match': 'mismatch',
      'eligible': false,
      'reason': '계산액과 주문서 합계가 달라 추천에서 제외했어요.',
    };
    final day = DateTime.now()
        .toUtc()
        .add(const Duration(hours: 33))
        .toIso8601String()
        .substring(0, 10);
    row['deadline'] = '${day}T07:00:00+09:00';
    row['reason'] = '주문 조건이 확인된 곳은 한 곳이에요.';
    for (final e in (row['quotes'] as Json).entries) {
      final arrival = e.key == 'naver' ? '10:00' : '05:40';
      e.value['eta'] = '${day}T$arrival:00+09:00';
    }
    api.rows.add(row);
    await page(t);
    await _tap(t, find.text('지난 품목으로 다시 장보기'));
    expect(find.text('3곳 중 1곳 비교 가능'), findsOneWidget);
    expect(find.text('확인된 구매처  쿠팡  28,000원'), findsOneWidget);
    expect(find.text('계산 25,000원 · 주문서 25,500원'), findsOneWidget);
    expect(find.text('500원 차이'), findsOneWidget);
    await t.ensureVisible(find.text('계산액과 주문서 합계가 달라 추천에서 제외했어요.'));
    await t.pumpAndSettle();
    await screenshot(t, 'checkout-difference');
    await t.pumpWidget(const SizedBox());
  });

  testWidgets(
    'empty plan, explicitly selected purchase history, more items, quote review and paid record',
    (t) async {
      await page(t);
      expect(find.textContaining('아직 장바구니가 없어요'), findsOneWidget);
      await _tap(t, find.text('새 장바구니'));
      expect(api.priorCalls, 0);
      await t.enterText(_field('장바구니 이름'), '아침 장보기');
      await _tap(t, find.text('지난 구매에서 담기'));
      await _tap(t, find.text('계란'));
      await _tap(t, find.text('품목 추가'));
      await t.enterText(_field('상품명').last, '우유');
      await t.enterText(_field('규격·옵션').last, '1L');
      await t.enterText(_field('수량').last, '2');
      await _tap(t, find.text('장바구니 저장'));
      expect(api.writes.single.$2['items'], [
        {'name': '계란', 'quantity': 1, 'spec': '대란 30구'},
        {'name': '우유', 'quantity': 2, 'spec': '1L'},
      ]);
      expect(api.writes.single.$2['deadline'], endsWith('+09:00'));
      await _tap(t, find.byTooltip('쿠팡 견적 입력'));
      expect(find.text('주문 화면 선택'), findsOneWidget);
      await screenshot(t, 'grocery-quote');
      await t.enterText(_field('적용 쿠폰 할인'), '4800');
      t.widget<GroceryImportButton>(find.byType(GroceryImportButton)).onRead({
        'items_total': '22000',
        'eta': '2026-11-28T04:00:00+09:00',
        ...readGroceryEvidence(
          '포인트 차감 전 주문서 합계 24,000원\n쿠폰 만료 2026-11-27 23:00\n주문 마감 2026-11-27 22:40',
          kind: 'quote',
        ),
      });
      await t.pump();
      expect(
        t
            .widget<TextField>(
              find.descendant(
                of: _field('적용 쿠폰 할인'),
                matching: find.byType(TextField),
              ),
            )
            .controller!
            .text,
        '',
      );
      expect(api.writes, hasLength(1));
      final submit = find.widgetWithText(FilledButton, '견적 저장');
      expect(t.widget<FilledButton>(submit).onPressed, isNull);
      await _tap(t, find.text('방금 이 주문서의 금액과 배송 조건을 확인했어요'));
      api.failOnce = true;
      await _tap(t, submit);
      expect(find.text('연결이 끊겼어요.'), findsOneWidget);
      final first = api.writes.last.$2;
      await _tap(t, submit);
      expect(api.writes.last.$2, equals(first));
      expect(first['checked_at'], isA<String>());
      final quote = api.writes.last.$2;
      expect(quote['coupon'], isNull);
      expect(quote['dawn'], isNull);
      expect(quote['eta'], '2026-11-28T04:00:00+09:00');
      expect(quote['expires_at'], '2026-11-27T22:40:00+09:00');
      expect(quote['items_total'], 22000);
      expect(quote['checkout_total'], 24000);
      expect(find.text('배송 조건 미확인'), findsOneWidget);
      await _tap(t, find.text('실제 주문 기록하기'));
      await t.enterText(_field('실제 결제액 (사용 포인트 제외)'), '18000');
      await t.enterText(_field('사용한 기존 포인트'), '2000');
      await _tap(t, find.text('주문 기록 저장'));
      expect(api.writes.last.$2['unplanned'], isNull);
      expect(api.writes.last.$2['paid'], 18000);
      expect(api.writes.last.$2['points'], 2000);
      expect(find.byTooltip('쿠팡 견적 입력'), findsNothing);
      expect(find.textContaining('실제 지출 20,000원'), findsOneWidget);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await t.pumpAndSettle();
      expect(api.listCalls, 2);
    },
    variant: TargetPlatformVariant.only(TargetPlatform.iOS),
  );

  testWidgets(
    'history net includes overspend, excludes returns and unknown; detail and receipt edit',
    (t) async {
      api.rows.addAll([
        _basket('cost', '토요일 아침 장보기', -500),
        _basket('save', '금요일 장보기', 2500),
        {
          ..._basket('cancelled', '취소한 장보기', 10000),
          'actual': {'status': 'cancelled'},
        },
        {..._basket('missing', '확인 중인 장보기', 0), 'actual_saving': null},
      ]);
      await page(t);
      expect(find.text('+2,000원'), findsOneWidget);
      expect(find.text('차액이 확인된 장보기 2건'), findsOneWidget);
      await screenshot(t, 'grocery-history');
      await _tap(t, find.text('토요일 아침 장보기'));
      expect(find.text('-500원'), findsNWidgets(2));
      expect(find.text('+2,500원'), findsOneWidget);
      expect(find.textContaining('기한 내 도착'), findsWidgets);
      await screenshot(t, 'grocery-comparison');
      await t.ensureVisible(find.text('결제·도착 기록 수정'));
      await t.pumpAndSettle();
      await screenshot(t, 'grocery-actual');
      await _tap(t, find.text('결제·도착 기록 수정'));
      final before = api.listCalls;
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await t.pumpAndSettle();
      expect(api.listCalls, before);
      await _tap(t, find.text('배송 완료'));
      await _tap(t, find.text('반품').last);
      await _tap(t, find.text('주문 기록 저장'));
      expect(api.writes.last.$2['status'], 'returned');
      expect(api.writes.last.$2['paid_at'], '2026-11-27T20:55:36.220+09:00');
      expect(api.writes.last.$2['arrived_at'], '2026-11-28T05:48:30+09:00');
      expect(find.text('컬리 · 반품'), findsOneWidget);
    },
  );

  testWidgets(
    'conflict requires refresh, retry cannot overwrite frozen quotes',
    (t) async {
      final b = {
        ..._basket('test', '주말 장보기', 1000),
        'actual': null,
        'actual_saving': null,
      };
      api.rows.add(b);
      await page(t);
      await _tap(t, find.text('주말 장보기'));
      await _tap(t, find.byTooltip('컬리 견적 입력'));
      await _tap(t, find.text('방금 이 주문서의 금액과 배송 조건을 확인했어요'));
      api.conflict = true;
      await _tap(t, find.text('견적 저장'));
      expect(find.text('다른 변경이 저장됐어요.'), findsOneWidget);
      expect(
        t
            .widget<FilledButton>(find.widgetWithText(FilledButton, '견적 저장'))
            .onPressed,
        isNull,
      );
      api.rows[0] = _basket('test', '주말 장보기', 1000);
      await _tap(t, find.text('최신 기록 다시 읽기'));
      expect(find.byTooltip('컬리 견적 입력'), findsNothing);
      expect(find.text('결제·도착 기록 수정'), findsOneWidget);
    },
  );

  testWidgets(
    'late delivery is explicit, zero differs from pending and losing the owner drops history',
    (t) async {
      final b = _basket('late', '기한이 지난 장보기', 0);
      b['actual']['arrived_at'] = '2026-11-28T08:15:00+09:00';
      b.addAll({
        'actual_saving': null,
        'on_time': false,
        'reason': '필요한 시각보다 늦게 도착해 절약 실적에서 제외해요.',
      });
      api.rows.add(b);
      await page(t);
      expect(find.text('미측정'), findsOneWidget);
      await _tap(t, find.text('기한이 지난 장보기'));
      expect(find.textContaining('기한 지나 도착'), findsWidgets);
      expect(find.textContaining('실제 지출 28,000원'), findsOneWidget);
      await _tap(t, find.byType(BackButton));
      api.rows.add(_basket('zero', '제값에 산 장보기', 0));
      await _tap(t, find.byTooltip('다시 조회'));
      expect(find.text('0원'), findsOneWidget);
      expect(find.text('차액이 확인된 장보기 1건'), findsOneWidget);
      api.reject = true;
      await _tap(t, find.byTooltip('다시 조회'));
      expect(find.textContaining('홈에서 내 맥을 연결하면'), findsOneWidget);
      expect(find.text('제값에 산 장보기'), findsNothing);
    },
  );

  testWidgets(
    'selecting a cached basket reads it again and displayed quotes expire in the foreground',
    (t) async {
      final initial = {..._basket('fresh', '저장 당시 이름', 0), 'actual': null};
      api.rows.add(initial);
      await page(t);
      final updated = {
        ...initial,
        'title': '최신 장바구니',
        'quotes': <String, dynamic>{
          'kurly': {
            ..._quote(25500),
            'expires_at': DateTime.now()
                .toUtc()
                .add(const Duration(seconds: 5))
                .toIso8601String(),
          },
        },
      };
      api.rows[0] = updated;
      await _tap(t, find.text('저장 당시 이름'));
      expect(find.text('최신 장바구니'), findsOneWidget);
      expect(api.listCalls, 2);
      api.rows[0] = {
        ...updated,
        'winners': <String>[],
        'expected_saving': null,
        'quotes': <String, dynamic>{
          'kurly': {
            ..._quote(25500),
            'eligible': false,
            'reason': '주문서의 쿠폰 또는 주문 마감이 지났어요.',
          },
        },
      };
      await t.pump(const Duration(seconds: 7));
      await t.pumpAndSettle();
      expect(api.listCalls, 3);
      expect(find.text('주문서의 쿠폰 또는 주문 마감이 지났어요.'), findsOneWidget);
      await t.pump(const Duration(minutes: 1));
      expect(api.listCalls, 3);
    },
  );

  for (final prompt in [
    '지난번 장보기 이어서 비교해 줘',
    '지난번 장보기 그대로 이번 쿠폰이랑 배송비까지 넣으면 어디가 얼마 싸?',
    '상품명과 수량을 다시 입력하지 않고, 이번 쿠폰과 배송비를 반영해 어디가 얼마 싼지 보여줘',
  ]) {
    testWidgets('지난번 장보기 채팅에서 수량 재입력 없이 저장한다 — $prompt', (t) async {
      final prior = _basket('prior', '먼저 만든 지난 결제', 500);
      final older = _basket('older', '더 오래된 결제', 100);
      older['actual']['paid_at'] = '2025-01-01T10:00:00+09:00';
      api.rows.addAll([
        {...prior, 'id': 'draft', 'title': '새 초안', 'actual': null},
        {
          ...prior,
          'id': 'returned',
          'title': '반품',
          'actual': {...prior['actual'], 'status': 'returned'},
        },
        older,
        prior,
      ]);
      await t.pumpWidget(
        MaterialApp(
          home: PobiChatPage(
            desk: desk,
            onReview: (_, _) async {},
            onPortfolio: () async {},
          ),
        ),
      );
      await t.pumpAndSettle();
      await t.enterText(find.byType(TextField), prompt);
      await t.testTextInput.receiveAction(TextInputAction.send);
      await t.pumpAndSettle();
      expect(find.text('지난 주문으로 다시 비교'), findsOneWidget);
      expect(find.text('먼저 만든 지난 결제'), findsOneWidget);
      expect(find.text('반품'), findsNothing);
      await _tap(t, find.text('먼저 만든 지난 결제'));
      expect(find.text('1L'), findsOneWidget);
      expect(api.writes, isEmpty);
      await _tap(t, find.text('장바구니 저장'));
      expect(api.writes.single.$2['items'], prior['items']);
      expect(find.text('견적 미입력'), findsNWidgets(3));
    });
  }

  testWidgets('채팅에서 지정한 품목만 복사하고 새 주문서 세 곳을 기다린다', (t) async {
    final original = _basket('original', '주말 주문', 2500);
    original['items'].add({'name': '무향 세제', 'spec': '2L', 'quantity': 3});
    api.rows.add(original);
    final request = GroceryRepeatRequest.parse('지난번 우유랑 세제, 내일 아침까지 어디가 싸?')!;
    expect(request.terms, ['우유', '세제']);
    await page(t, repeat: request);
    expect(find.textContaining('무향 세제 2L × 3'), findsOneWidget);
    await screenshot(t, 'previous-grocery');
    await _tap(t, find.text('주말 주문'));
    expect(find.text('대란 30구'), findsNothing);
    expect(api.writes, isEmpty);
    await _tap(t, find.text('장바구니 저장'));
    final fields = api.writes.single.$2;
    expect(fields['id'], isNot('original'));
    expect(fields['items'], [original['items'][0], original['items'][2]]);
    expect(fields.keys.toSet(), {'title', 'items', 'usual', 'deadline', 'id'});
    expect(find.text('견적 미입력'), findsNWidgets(3));
    expect(original['actual_saving'], 2500);
  });

  testWidgets('부분 일치나 취소 주문은 제외하고 자료를 읽지 못하면 다시 조회한다', (t) async {
    final old = _basket('old', '예전 주문', 0);
    api.rows.addAll([
      old,
      {
        ...old,
        'actual': {...old['actual'], 'status': 'cancelled'},
      },
    ]);
    final request = GroceryRepeatRequest.parse('지난번 우유랑 세제 어디가 싸?')!;
    api.offline = true;
    await page(t, repeat: request);
    expect(find.textContaining('조건에 맞는 지난 결제 기록이 없어요.'), findsNothing);
    api.offline = false;
    await _tap(t, find.text('최신 기록 다시 읽기'));
    expect(find.textContaining('조건에 맞는 지난 결제 기록이 없어요.'), findsOneWidget);
    expect(find.text('예전 주문'), findsNothing);
    expect(api.writes, isEmpty);
  });

  testWidgets('주문 선택 사이 반품됐으면 새 비교를 시작하지 않는다', (t) async {
    final old = _basket('old', '저녁 장보기', 500);
    api.rows.add(old);
    await page(t, repeat: const GroceryRepeatRequest([]));
    api.rows[0] = {
      ...old,
      'version': 8,
      'actual': {...old['actual'], 'status': 'returned'},
    };
    await _tap(t, find.text('저녁 장보기'));
    expect(find.textContaining('지난 주문이 바뀌었어요'), findsOneWidget);
    expect(find.text('장바구니 저장'), findsNothing);
    expect(api.writes, isEmpty);
  });

  testWidgets('작성 중인 비교는 같은 번호의 견적을 새로 읽는다', (t) async {
    final row = {..._basket('open', '오늘 장보기', 0), 'actual': null};
    api.rows.add(row);
    await page(t, repeat: const GroceryRepeatRequest([]));
    await _tap(t, find.text('작성 중인 장바구니 이어서 비교'));
    await _tap(t, find.text('오늘 장보기'));
    expect(find.text('장바구니 비교'), findsOneWidget);
    expect(api.listCalls, 2);
    expect(api.writes, isEmpty);
  });

  const saidSentence =
      '내일 아침에 먹을 샤브샤브 밀키트랑 애호박 새벽배송으로 시키려는데 장바구니 총액 어디가 제일 낫지?';
  String fieldText(WidgetTester t, Finder f) =>
      t.widget<TextFormField>(f).controller!.text;

  testWidgets('문장에서 읽은 품목이 새 장바구니 양식에 채워져 열린다', (t) async {
    await page(t, saidItems: groceryItemsSaid(saidSentence));
    expect(find.text('새 장바구니'), findsOneWidget);
    expect(fieldText(t, _field('상품명').at(0)), '샤브샤브 밀키트');
    expect(fieldText(t, _field('상품명').at(1)), '애호박');
    expect(fieldText(t, _field('장바구니 이름')), '샤브샤브 밀키트 · 애호박');
    expect(find.textContaining('말씀하신 품목'), findsOneWidget);
    expect(find.textContaining('지난 주문의 품목'), findsNothing);
    expect(api.writes, isEmpty);
    await t.enterText(_field('규격·옵션').at(0), '2인분');
    await t.enterText(_field('규격·옵션').at(1), '1개');
    await _tap(t, find.text('장바구니 저장'));
    expect(api.writes.single.$1, 'create');
    expect(api.writes.single.$2['items'], [
      {'name': '샤브샤브 밀키트', 'spec': '2인분', 'quantity': 1},
      {'name': '애호박', 'spec': '1개', 'quantity': 1},
    ]);
    expect(find.text('견적 미입력'), findsNWidgets(3));
  });

  testWidgets('채워진 양식에서 뒤로 가면 저장 없이 장보기 기록으로 돌아간다', (t) async {
    await page(t, saidItems: groceryItemsSaid(saidSentence));
    await _tap(t, find.byType(BackButton));
    expect(find.text('우리 집 장보기'), findsOneWidget);
    expect(find.textContaining('아직 장바구니가 없어요'), findsOneWidget);
    expect(_field('상품명'), findsNothing);
    await _tap(t, find.byTooltip('다시 조회'));
    expect(_field('상품명'), findsNothing);
    expect(api.writes, isEmpty);
  });

  testWidgets('장보기 기록을 읽지 못하면 양식을 열지 않고 다시 읽은 뒤 연다', (t) async {
    api.offline = true;
    await page(t, saidItems: groceryItemsSaid(saidSentence));
    expect(_field('상품명'), findsNothing);
    api.offline = false;
    await _tap(t, find.text('최신 기록 다시 읽기'));
    expect(fieldText(t, _field('상품명').at(0)), '샤브샤브 밀키트');
  });

  Future<void> chat(WidgetTester t, String prompt) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(410, 860);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    await t.pumpWidget(
      MaterialApp(
        home: PobiChatPage(
          desk: desk,
          onReview: (_, _) async {},
          onPortfolio: () async {},
        ),
      ),
    );
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField), prompt);
    await t.testTextInput.receiveAction(TextInputAction.send);
    await t.pumpAndSettle();
  }

  testWidgets('채팅에서 말한 새 품목이 양식에 담기고 답은 장부가 하는 일만 말한다', (t) async {
    await chat(t, saidSentence);
    expect(find.text('새 장바구니'), findsOneWidget);
    expect(fieldText(t, _field('상품명').at(0)), '샤브샤브 밀키트');
    expect(fieldText(t, _field('상품명').at(1)), '애호박');
    expect(api.writes, isEmpty);
    await _tap(t, find.byType(BackButton));
    await t.pageBack();
    await t.pumpAndSettle();
    expect(find.textContaining('샤브샤브 밀키트 · 애호박'), findsOneWidget);
    expect(find.textContaining('가격을 자동으로 찾지는 않아요'), findsOneWidget);
    expect(find.text('우리 집 장보기'), findsOneWidget);
  });

  testWidgets('앞 차례에 말한 품목은 "싼 걸로 비교해" 같은 다음 말에서 양식에 담긴다', (t) async {
    await chat(t, '우리 영감님 드실 두유 한 박스 시켜야 쓰겠는데');
    expect(_field('상품명'), findsNothing);
    await t.enterText(find.byType(TextField), '검은콩 든 비싼 거 말고 아까 그 싼 놈으로 비교해바');
    await t.testTextInput.receiveAction(TextInputAction.send);
    await t.pumpAndSettle();
    expect(fieldText(t, _field('상품명')), '두유');
    expect(fieldText(t, _field('규격·옵션')), '한 박스');
    expect(api.writes, isEmpty);
  });

  testWidgets('맥을 연결하지 않았으면 품목을 적어 두었다고 말하지 않는다', (t) async {
    final memory = Memory();
    desk = Desk(FakeApi(memory), memory);
    await chat(t, saidSentence);
    expect(find.textContaining('적어 두었어요'), findsNothing);
    expect(_field('상품명'), findsNothing);
  });

  testWidgets('품목을 말하지 않은 장보기 문장은 양식을 열지 않는다', (t) async {
    await chat(t, '우리 집 장보기');
    expect(_field('상품명'), findsNothing);
    expect(find.textContaining('아직 장바구니가 없어요'), findsOneWidget);
  });

  test('일반 장보기·재구매·열차와 지난 주문 비교를 구분한다', () {
    for (final phrase in ['우리 집 장보기', '우유 다시 사기', '지난번 기차표 어디가 싸?']) {
      expect(GroceryRepeatRequest.parse(phrase), isNull, reason: phrase);
    }
    for (final phrase in ['지난번 장보기 이어서 비교해 줘', '지난 주문으로 다시 장보기']) {
      expect(GroceryRepeatRequest.parse(phrase)?.terms, isEmpty);
    }
    expect(GroceryRepeatRequest.parse('지난번에 산 우유랑 세제 다시 비교해줘')?.terms, [
      '우유',
      '세제',
    ]);
  });

  test('이번 쿠폰·배송비 조건을 지난 구매의 품목명으로 검색하지 않는다', () {
    for (final text in [
      '상품명과 수량을 다시 입력하지 않고, 이번 쿠폰과 배송비를 반영해 어디가 얼마 싼지 보여줘',
      '지난 장바구니 그대로 이번 쿠폰과 배송비까지 비교해 줘',
      '지난번 장보기 그대로 이번 쿠폰이랑 배송비까지 넣으면 어디가 얼마 싸?',
    ]) {
      expect(GroceryRepeatRequest.parse(text)?.terms, isEmpty, reason: text);
    }
    expect(
      GroceryRepeatRequest.parse('지난번에 산 우유랑 세제 이번 쿠폰이랑 배송비까지 비교해 줘')?.terms,
      ['우유', '세제'],
    );
    expect(GroceryRepeatRequest.parse('지난번 기차표 이번 쿠폰까지 넣으면 어디가 얼마 싸?'), isNull);
  });

  testWidgets('다시 장보기는 품목과 평소 구매처를 복사하고 새 견적을 기다린다', (t) async {
    final original = {
      ..._basket('old', '주말 장보기', 2500),
      'usual': 'naver',
      'deadline': '2020-02-01T07:00:00+09:00',
    };
    api.rows.add(original);
    await page(t);
    await _tap(t, find.text('주말 장보기'));
    await _tap(t, find.text('이 품목으로 다시 장보기'));
    expect(api.writes, isEmpty);
    await _tap(t, find.byType(BackButton));
    expect(api.writes, isEmpty);
    expect(find.textContaining('실제 지출 25,500원'), findsOneWidget);
    await _tap(t, find.text('이 품목으로 다시 장보기'));
    expect(find.text('1L'), findsOneWidget);
    expect(find.text('대란 30구'), findsOneWidget);
    await screenshot(t, 'repeat-basket');
    await t.enterText(_field('수량').first, '3');
    api.failOnce = true;
    await _tap(t, find.text('장바구니 저장'));
    await _tap(t, find.text('장바구니 저장'));
    expect(api.writes, hasLength(2));
    final draft = api.writes.first.$2;
    expect(api.writes.last.$2, draft);
    expect(draft.keys.toSet(), {'id', 'title', 'items', 'usual', 'deadline'});
    expect(draft['id'], isNot('old'));
    expect(draft['usual'], 'naver');
    expect(draft['title'], original['title']);
    final tomorrow = DateTime.now().toUtc().add(const Duration(hours: 33));
    final deadline = DateTime.parse(
      draft['deadline'],
    ).toUtc().add(const Duration(hours: 9));
    expect(
      [
        deadline.year,
        deadline.month,
        deadline.day,
        deadline.hour,
        deadline.minute,
      ],
      [tomorrow.year, tomorrow.month, tomorrow.day, 7, 0],
    );
    expect(draft['items'], [
      {'name': '우유', 'spec': '1L', 'quantity': 3},
      {'name': '계란', 'spec': '대란 30구', 'quantity': 1},
    ]);
    expect(original['items'][0]['quantity'], 2);
    expect(api.rows, hasLength(2));
    expect(api.rows.first['actual'], isNull);
    expect(api.rows.first['quotes'], isEmpty);
    expect(find.text('견적 미입력'), findsNWidgets(3));
    await _tap(t, find.byType(BackButton));
    expect(find.text('차액이 확인된 장보기 1건'), findsOneWidget);
    expect(find.text('+2,500원'), findsOneWidget);
  });

  testWidgets('쿠폰 만료 재조회가 끊기면 기존 최저가를 숨기고 재연결로 복구한다', (t) async {
    final original = {
      ..._basket('promo', '오늘 장보기', 0),
      'actual': null,
      'quotes': {
        'coupang': _quote(28000),
        'kurly': {
          ..._quote(25500),
          'expires_at': DateTime.now()
              .toUtc()
              .add(const Duration(seconds: 5))
              .toIso8601String(),
        },
      },
    };
    api.rows.add(original);
    await page(t);
    await _tap(t, find.text('오늘 장보기'));
    expect(find.textContaining('확인된 최저가'), findsOneWidget);
    api.offline = true;
    await t.pump(const Duration(seconds: 7));
    await t.pumpAndSettle();
    expect(api.listCalls, 3);
    expect(find.textContaining('최저가'), findsNothing);
    expect(find.text('+2,500원'), findsNothing);
    expect(find.text('최신 기록 다시 읽기'), findsOneWidget);
    api.offline = false;
    api.rows[0] = {
      ...original,
      'quotes': {'coupang': _quote(28000)},
      'winners': ['coupang'],
      'expected_saving': null,
    };
    await _tap(t, find.text('최신 기록 다시 읽기'));
    expect(find.textContaining('확인된 구매처  쿠팡'), findsOneWidget);
    expect(find.text('+2,500원'), findsNothing);
  });

  testWidgets(
    'new receipt clears old store conditions and accepts exact imported arrival seconds',
    (t) async {
      api.rows.add(_basket('s', '우리 아침', 2000));
      await page(t);
      await _tap(t, find.text('우리 아침'));
      await _tap(t, find.text('결제·도착 기록 수정'));
      await _tap(t, find.text('컬리').first);
      await _tap(t, find.text('쿠팡').last);
      t.widget<GroceryImportButton>(find.byType(GroceryImportButton)).onRead({
        'paid': '18000',
        'points': '0',
        'arrived_at': '2026-11-28T07:00:59+09:00',
      });
      await t.pump();
      await _tap(t, find.text('결제 완료'));
      await _tap(t, find.text('배송 완료').last);
      await _tap(t, find.text('주문 기록 저장'));
      expect(api.writes, isEmpty);
      expect(find.text('시각을 입력해 주세요.'), findsOneWidget);
      await t.enterText(_field('실제 결제 시각 (한국시간)'), '2026-11-27 21:00');
      final question = find.byWidgetPredicate(
        (w) =>
            w is InputDecorator &&
            w.decoration.labelText == '계획에 없던 상품도 구매했나요?',
      );
      await _tap(
        t,
        find.descendant(
          of: question,
          matching: find.byType(DropdownButton<String>),
        ),
      );
      await _tap(t, find.text('예').last);
      await _tap(t, find.text('주문 기록 저장'));
      final result = api.writes.single.$2;
      expect(result['store'], 'coupang');
      expect(result['unplanned'], true);
      expect(result['paid_at'], '2026-11-27T21:00:00+09:00');
      expect(result['arrived_at'], '2026-11-28T07:00:59+09:00');
      expect(find.textContaining('07:00:59'), findsOneWidget);
    },
  );
}
