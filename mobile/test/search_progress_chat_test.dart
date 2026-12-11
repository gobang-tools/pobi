import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';

import 'product_search_test.dart' show openChat;
import 'widget_test.dart' show FakeApi, Memory, paired, screenshot;

// All prices, app observations and network responses in these screen captures
// are scripted. They exercise the production chat without accessing a phone.
const _query = '무향 세제 1L 두 개';
const _ids = {
  'coupang': '00000000-0000-4000-8000-000000000001',
  'toss': '00000000-0000-4000-8000-000000000002',
};
const _stages = ['foreground', 'query_verified', 'submitted', 'results_read'];

Json _task(
  String place,
  String state,
  int stages, {
  String? detail,
  String? row,
}) => {
  'id': _ids[place],
  'kind': 'android_shop',
  'place': place,
  'product_query': _query,
  'summary': '${shops[place]} 상품 검색',
  'state': state,
  'version': 2,
  'updated_at': '2026-11-27T02:31:09+00:00',
  'search_progress': [
    for (var i = 0; i < stages; i++)
      {
        'stage': _stages[i],
        'at': '2026-11-27T02:31:0${i + 1}+00:00',
        if (i == 3) 'count': 1,
      },
  ],
  if (detail != null || row != null)
    'detail':
        detail ?? '지정한 집 안드로이드에서 ‘$_query’ 검색 결과의 상품명과 같은 카드에 표시된 가격을 읽었습니다.',
  if (row != null) 'result': '${shops[place]} 상품 검색 · 집 안드로이드 · 화면 표시가\n$row',
};

class _ProgressApi extends FakeApi {
  _ProgressApi(super.memory);
  bool unreadable = false;
  final readErrors = <String, Exception>{};
  final reads = <String, int>{};
  int receipts = 0;
  bool refused = false;
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/product-searches/web') {
      expect(body?['query'], _query);
      return {
        'source': '텐바이텐',
        'status': 'ok',
        'searched_at': '2026-11-27T02:30:00Z',
        'items': [
          // Existing synthetic detergent catalogue, product_search_test.dart.
          {
            'name': '시험용 무향 세제 1L 2개',
            'price': 8900,
            'condition': '상품 상세 표시가 · 옵션별 가격, 쿠폰 적용 조건과 배송비는 판매 페이지에서 확인',
            'url':
                'https://www.10x10.co.kr/shopping/category_prd.asp?itemid=12346',
          },
        ],
      };
    }
    if (path == '/v1/product-searches') {
      receipts++;
      expect(body?['query'], _query);
      if (refused) throw const Problem('계좌번호 123-456 연락처 010-0000-0000');
      return _ids;
    }
    if (method == 'GET' && path.startsWith('/v1/tasks/')) {
      final id = path.split('/').last;
      reads.update(id, (n) => n + 1, ifAbsent: () => 1);
      final error = readErrors[id];
      if (error != null) throw error;
    }
    if (unreadable && path == '/v1/tasks/${_ids['coupang']}') {
      throw const SocketException('연락처 010-0000-0000');
    }
    return super.call(origin, method, path, token: token, body: body);
  }

  void store(Json task) => entries[task['id'] as String] = task;
}

Future<void> _search(
  WidgetTester t,
  _ProgressApi api, {
  bool labelPreview = false,
}) async {
  await openChat(t, await paired(api.memory, api), labelPreview: labelPreview);
  await t.enterText(find.byType(TextField), '$_query, 웹이랑 내 앱에서 찾아줘');
  await t.tap(find.byTooltip('메시지 보내기'));
  await t.pumpAndSettle();
  expect(
    t
        .widget<TextField>(find.byKey(const ValueKey('product-search-query')))
        .controller!
        .text,
    _query,
  );
  await t.tap(find.text('검색어 보내기'));
  await t.pumpAndSettle();
}

Finder _inShop(String shop, String text) => find.descendant(
  of: find.byKey(ValueKey('search-progress-$shop')),
  matching: find.textContaining(text),
);

Future<void> _show(WidgetTester t, Finder target) async {
  await Scrollable.ensureVisible(t.element(target), alignment: 0.04);
  await t.pumpAndSettle();
}

void main() {
  testWidgets(
    'visual companions link observed progress to timestamps without another search',
    (t) async {
      final api = _ProgressApi(Memory())
        ..store(_task('coupang', 'running', 0))
        ..store(_task('toss', 'queued', 0));
      await _search(t, api, labelPreview: true);
      final bear = find.byKey(const ValueKey('companion-coupang'));
      final bunny = find.byKey(const ValueKey('companion-toss'));
      final heading = find.text('“$_query” 검색 결과');
      await _show(t, heading);
      expect(
        find.descendant(of: bear, matching: find.text('0/4')),
        findsOneWidget,
      );
      await screenshot(t, 'frame-01');
      api.store(_task('coupang', 'running', 2));
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();
      expect(
        find.descendant(of: bear, matching: find.text('2/4')),
        findsOneWidget,
      );
      await _show(t, heading);
      await screenshot(t, 'frame-02');
      api.store(
        _task('coupang', 'succeeded', 4, row: '시험용 무향 세제 1L 2개 · 7,900원'),
      );
      api.store(
        _task(
          'toss',
          'needs_user',
          2,
          detail:
              '상품 검색칸이나 검색 실행을 확인하지 못했습니다. 지정한 집 안드로이드에서 토스쇼핑 상품 검색 화면을 확인한 뒤 이어해 주세요.',
        ),
      );
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();
      expect(
        find.descendant(of: bear, matching: find.text('4/4')),
        findsOneWidget,
      );
      expect(
        find.descendant(of: bunny, matching: find.text('2/4')),
        findsOneWidget,
      );
      expect(
        find.descendant(of: bunny, matching: find.text('확인 필요')),
        findsOneWidget,
      );
      expect(
        find.descendant(of: bunny, matching: find.text('마지막 · 검색어 입력')),
        findsOneWidget,
      );
      await _show(t, find.text('“$_query” 검색 결과'));
      await screenshot(t, 'search-companions');
      await t.tap(bunny);
      await t.pumpAndSettle();
      expect(_inShop('toss', '11:31:02').hitTestable(), findsOneWidget);
      expect(_inShop('toss', '검색 제출 확인'), findsNothing);
      expect(api.receipts, 1);
      await screenshot(t, 'toss-observations');
    },
  );

  testWidgets(
    'companions distinguish past observations from live status and stack on a narrow screen',
    (t) async {
      final api = _ProgressApi(Memory())
        ..store(
          _task('coupang', 'succeeded', 4, row: '시험용 무향 세제 1L 2개 · 7,900원'),
        )
        ..store(_task('toss', 'queued', 0));
      await _search(t, api);
      final bear = find.byKey(const ValueKey('companion-coupang'));
      final bunny = find.byKey(const ValueKey('companion-toss'));
      expect(
        find.descendant(of: bunny, matching: find.text('0/4')),
        findsOneWidget,
      );
      api.unreadable = true;
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();
      expect(
        find.descendant(of: bear, matching: find.text('응답 미확인')),
        findsOneWidget,
      );
      expect(
        find.descendant(of: bear, matching: find.text('마지막 · 상품 판독')),
        findsOneWidget,
      );
      expect(_inShop('coupang', '7,900원'), findsNothing);
      t.view.physicalSize = const Size(300, 844);
      t.platformDispatcher.textScaleFactorTestValue = 1.6;
      addTearDown(t.platformDispatcher.clearTextScaleFactorTestValue);
      await t.pumpAndSettle();
      expect(
        t.getTopLeft(bunny).dy,
        greaterThanOrEqualTo(t.getBottomLeft(bear).dy),
      );
      expect(t.takeException(), isNull);
      await t.pumpWidget(const SizedBox());
    },
  );
  for (final both in [true, false]) {
    testWidgets(
      'accepted search recovers automatically after first GET failure (both=$both)',
      (t) async {
        final api = _ProgressApi(Memory());
        for (final place in _ids.keys) {
          api.store(
            _task(place, 'succeeded', 4, row: '시험용 무향 세제 1L 2개 · 7,900원'),
          );
        }
        if (both) {
          api.readErrors[_ids['coupang']!] = const SocketException('offline');
        }
        api.readErrors[_ids['toss']!] = const Problem(
          'temporarily unavailable',
          503,
        );
        await _search(t, api);
        expect(_inShop('toss', '7,900원'), findsNothing);
        api.readErrors.clear();
        await t.pump(const Duration(seconds: 5));
        await t.pumpAndSettle();
        expect(_inShop('toss', '7,900원'), findsOneWidget);
        expect(api.receipts, 1);
        expect(api.reads[_ids['toss']], 2);
        if (both) {
          await _show(t, find.text('집 안드로이드 · 쇼핑 앱'));
          await screenshot(t, 'auto-recovered');
        }
      },
    );
  }

  testWidgets(
    'permanent errors stop, temporary errors exhaust their own budget and manual retry uses the same ids',
    (t) async {
      final api = _ProgressApi(Memory());
      final first = _ids['coupang']!, second = _ids['toss']!;
      api.readErrors[first] = const Problem('removed', 404);
      api.readErrors[second] = const Problem('busy', 503);
      await _search(t, api);
      for (var i = 0; i < 8; i++) {
        await t.pump(const Duration(seconds: 5));
        await t.pumpAndSettle();
      }
      expect(api.reads[first], 1);
      expect(api.reads[second], 4);
      api.readErrors.remove(second);
      api.store(_task('toss', 'succeeded', 4, row: '시험용 무향 세제 1L 2개 · 7,900원'));
      final refresh = find.text('앱 상태 새로고침');
      await _show(t, refresh);
      await t.tap(refresh);
      await t.pumpAndSettle();
      expect(_inShop('toss', '7,900원'), findsOneWidget);
      expect(api.receipts, 1);
    },
  );

  testWidgets(
    'polling replaces a receipt with only the steps observed on that app, then its rows',
    (t) async {
      final api = _ProgressApi(Memory())
        ..store(_task('coupang', 'running', 0))
        ..store(_task('toss', 'queued', 0));
      await _search(t, api);
      expect(_inShop('coupang', '실행 중'), findsNothing);
      expect(find.textContaining('앱 화면 확인됨'), findsNothing);
      expect(find.textContaining('검색어 입력 확인'), findsNothing);

      api.store(_task('coupang', 'running', 2));
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();
      expect(_inShop('coupang', '앱 화면 확인됨'), findsOneWidget);
      expect(_inShop('coupang', '검색어 입력 확인 · $_query'), findsOneWidget);
      expect(_inShop('toss', '검색어 입력 확인'), findsNothing);
      expect(find.textContaining('검색 제출 확인'), findsNothing);
      await _show(t, find.text('“$_query” 검색 결과'));
      await screenshot(t, 'synthetic-running');

      api.store(
        _task('coupang', 'succeeded', 4, row: '시험용 무향 세제 1000ml 2개 · 9,900원'),
      );
      api.store(_task('toss', 'succeeded', 4, row: '시험용 무향 세제 1L 1개 · 5,900원'));
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();
      for (final shop in _ids.keys) {
        expect(_inShop(shop, '검색 제출 확인'), findsOneWidget);
        expect(_inShop(shop, '상품·표시가 1건 확인'), findsOneWidget);
        final stages = ['앱 화면 확인됨', '검색어 입력 확인', '검색 제출 확인', '상품·표시가 1건 확인'];
        final positions = stages
            .map((s) => t.getTopLeft(_inShop(shop, s)).dy)
            .toList();
        expect(positions, orderedEquals([...positions]..sort()));
      }
      expect(find.text('요청 규격 일치'), findsOneWidget); // web row
      expect(_inShop('coupang', '요청 규격 일치'), findsOneWidget);
      expect(_inShop('toss', '수량 다름'), findsOneWidget);
      expect(find.textContaining('1,000원 낮아요'), findsOneWidget);
      await _show(t, find.text('“$_query” 검색 결과'));
      await screenshot(t, 'synthetic-results-web');
      await _show(t, find.text('집 안드로이드 · 쇼핑 앱'));
      await screenshot(t, 'synthetic-results-apps');
    },
  );

  testWidgets(
    'a stopped partial search and an unconnected phone show only attested steps',
    (t) async {
      final api = _ProgressApi(Memory())
        ..store(
          _task(
            'coupang',
            'needs_user',
            2,
            detail:
                '상품 검색칸이나 검색 실행을 확인하지 못했습니다. 지정한 집 안드로이드에서 쿠팡 상품 검색 화면을 확인한 뒤 이어해 주세요.',
          ),
        )
        ..store(
          _task(
            'toss',
            'waiting_device',
            0,
            detail: '허용한 집 안드로이드 한 대만 USB로 연결하고 디버깅 권한을 확인해 주세요.',
          ),
        );
      await _search(t, api);
      expect(_inShop('coupang', '검색어 입력 확인 · $_query'), findsOneWidget);
      expect(_inShop('coupang', '검색칸'), findsOneWidget);
      expect(_inShop('toss', '기기 연결 대기'), findsOneWidget);
      expect(_inShop('toss', '앱 화면 확인됨'), findsNothing);
      expect(find.textContaining('검색 제출 확인'), findsNothing);
      expect(find.textContaining('상품·표시가'), findsNothing);
      await _show(t, find.text('집 안드로이드 · 쇼핑 앱'));
      expect(find.textContaining('비교 보류'), findsOneWidget);
      await screenshot(t, 'synthetic-partial');
    },
  );

  testWidgets(
    'failed and cancelled tasks retain valid prefixes and reject raw errors and broken trails',
    (t) async {
      final api = _ProgressApi(Memory())
        ..store(_task('coupang', 'cancelled', 2))
        ..store(_task('toss', 'failed', 1, detail: '고객 전화 010-0000-0000'));
      (api.entries[_ids['toss']]!['search_progress'] as List).add({
        'stage': 'results_read',
        'at': '2026-11-27T02:31:06Z',
        'count': 1,
      });
      await _search(t, api);
      expect(_inShop('coupang', '취소'), findsOneWidget);
      expect(_inShop('coupang', '검색어 입력 확인'), findsOneWidget);
      expect(_inShop('toss', '실패'), findsOneWidget);
      expect(_inShop('toss', '앱 화면 확인됨'), findsOneWidget);
      expect(find.textContaining('상품·표시가'), findsNothing);
      expect(find.textContaining('010-'), findsNothing);
    },
  );

  testWidgets(
    'a task for a different source or query and a historical task cannot attest to a step',
    (t) async {
      final api = _ProgressApi(Memory())
        ..store({..._task('coupang', 'failed', 3), 'product_query': '다른 상품'})
        ..store({..._task('toss', 'failed', 3), 'place': 'coupang'});
      await _search(t, api);
      expect(find.textContaining('검색어 입력 확인'), findsNothing);
      api.store(
        _task('coupang', 'succeeded', 0, row: '시험용 무향 세제 1000ml 2개 · 9,900원')
          ..remove('search_progress'),
      );
      api.store({..._task('toss', 'failed', 3), 'kind': 'ios_shop'});
      final refresh = find.text('앱 상태 새로고침');
      await _show(t, refresh);
      await t.tap(refresh);
      await t.pumpAndSettle();
      expect(_inShop('coupang', '9,900원'), findsOneWidget);
      expect(find.textContaining('앱 화면 확인됨'), findsNothing);
      expect(find.textContaining('검색어 입력 확인'), findsNothing);
    },
  );

  testWidgets(
    'loss of contact after a visible step preserves what was seen and hides current status',
    (t) async {
      final api = _ProgressApi(Memory())
        ..store(_task('coupang', 'running', 1))
        ..store(_task('toss', 'queued', 0));
      await _search(t, api);
      api.unreadable = true;
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();
      expect(_inShop('coupang', '앱 화면 확인됨'), findsOneWidget);
      expect(_inShop('coupang', '미확인'), findsOneWidget);
      expect(_inShop('coupang', '실패'), findsNothing);
      expect(find.textContaining('010-'), findsNothing);
      await t.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'read count needs a valid native result for this query, matching rows and id',
    (t) async {
      const row = '시험용 무향 세제 1000ml 2개 · 9,900원';
      final api = _ProgressApi(Memory())
        ..store(
          _task('coupang', 'succeeded', 4, row: row, detail: '다른 상품에서 가져온 결과'),
        )
        ..store(_task('toss', 'succeeded', 4, row: row));
      (api.entries[_ids['toss']]!['search_progress'] as List).last['count'] = 2;
      await _search(t, api);
      expect(find.text('0/4'), findsNWidgets(2));
      expect(find.text('4/4'), findsNothing);
      expect(find.textContaining('상품·표시가'), findsNothing);
      expect(find.textContaining('앱 화면 확인됨'), findsNothing);
      api.store(_task('coupang', 'succeeded', 4, row: '임의의 판독 원문'));
      api.entries[_ids['toss']!] = {
        ..._task('toss', 'succeeded', 4, row: row),
        'id': _ids['coupang'],
      };
      await _show(t, find.text('앱 상태 새로고침'));
      await t.tap(find.text('앱 상태 새로고침'));
      await t.pumpAndSettle();
      expect(find.textContaining('상품·표시가'), findsNothing);
      expect(find.textContaining('임의의 판독 원문'), findsNothing);
      expect(_inShop('toss', '앱 화면 확인됨'), findsNothing);
    },
  );

  testWidgets('a rejected receipt never renders raw transport text', (t) async {
    final api = _ProgressApi(Memory())..refused = true;
    await _search(t, api);
    expect(find.textContaining('010-'), findsNothing);
    expect(find.textContaining('접수를 확인하지 못했어요'), findsOneWidget);
    expect(find.textContaining('앱 화면 확인됨'), findsNothing);
  });
}
