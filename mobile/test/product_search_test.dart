import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/pobi_chat.dart';
import 'package:pobi_mobile/product_search_chat.dart';
import 'package:pobi_mobile/shop_comparison.dart';
import 'package:pobi_mobile/task_views.dart';

import 'widget_test.dart' show FakeApi, Memory, paired, screenFont, screenshot;

const _c = '00000000-0000-4000-8000-000000000001';
const _t = '00000000-0000-4000-8000-000000000002';

typedef _FixtureOffer = ({
  String webName,
  int webPrice,
  String appRow,
  String itemId,
});
const _water = (
  webName: '샘물 생수 2L 6개',
  webPrice: 4800,
  appRow: '샘물 생수 2000ml 6개 · 5,900원',
  itemId: '12345',
);
const Map<String, _FixtureOffer> _catalogue = {
  '생수': _water,
  '샘물 생수': _water,
  '무향 세제': (
    webName: '시험용 무향 세제 1L 2개',
    webPrice: 8900,
    appRow: '시험용 무향 세제 1000ml 2개 · 9,900원',
    itemId: '12346',
  ),
};

class _SearchApi extends FakeApi {
  _SearchApi(super.memory);
  final searches = <Json>[], web = <Json>[];
  Completer<void>? phoneGate;
  Completer<Json>? firstWeb;
  bool lost = false, rejectWeb = false;
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/repurchase/owner/display-preview') {
      expect(body?['first'], {
        'source': '텐바이텐',
        'price': 8900,
        'url': 'https://www.10x10.co.kr/shopping/category_prd.asp?itemid=12346',
      });
      expect(body?['second'], {'source': '쿠팡', 'price': 9900});
      return {
        'id': 'public-preview',
        'title': body!['title'],
        'scope': '표시가',
        'reel': '대본',
        'blog': '글',
        'sample': false,
      };
    }
    if (path == '/v1/product-searches' || path == '/v1/product-searches/web') {
      expect(token, 'fixture-token');
      expect(method, 'POST');
      final offer = _catalogue[body!['query']];
      if (path.endsWith('/web')) {
        if (rejectWeb) throw const Problem('기기 등록 해제', 401);
        web.add({...body});
        if (web.length == 1 && firstWeb != null) return firstWeb!.future;
        return {
          'source': '텐바이텐',
          'status': offer == null ? 'empty' : 'ok',
          'searched_at': '2026-11-27T02:30:00Z',
          'items': [
            if (offer != null)
              {
                'name': offer.webName,
                'price': offer.webPrice,
                'url':
                    'https://www.10x10.co.kr/shopping/category_prd.asp?itemid=${offer.itemId}',
                'condition': '상품 상세 표시가 · 옵션별 가격, 쿠폰 적용 조건과 배송비는 판매 페이지에서 확인',
              },
          ],
        };
      }
      searches.add({...body});
      if (lost) throw const Problem('접수 응답 없음');
      await phoneGate?.future;
      for (final (id, place) in [(_c, 'coupang'), (_t, 'toss')]) {
        entries[id] = {
          'id': id,
          'kind': 'android_shop',
          'place': place,
          'state': place == 'toss'
              ? 'waiting_device'
              : (offer == null ? 'needs_user' : 'succeeded'),
          'product_query': body['query'],
          'summary': '상품 검색',
          'version': 1,
          'updated_at': '2026-11-27T02:31:00Z',
          if (place == 'coupang' && offer != null)
            'result': '쿠팡 상품 검색 · 집 안드로이드 · 화면 표시가\n${offer.appRow}',
        };
      }
      return {'coupang': _c, 'toss': _t};
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

Future<void> openChat(
  WidgetTester t,
  Desk desk, {
  bool labelPreview = false,
}) async {
  t.view.devicePixelRatio = 1;
  t.view.physicalSize = const Size(390, 844);
  addTearDown(t.view.resetDevicePixelRatio);
  addTearDown(t.view.resetPhysicalSize);
  final font = await screenFont(t);
  await t.pumpWidget(
    RepaintBoundary(
      key: const ValueKey('screen'),
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: pobiTheme(font: font),
        builder: labelPreview
            ? (context, child) => Column(
                children: [
                  Material(
                    color: const Color(0xff282e5b),
                    child: SizedBox(
                      width: double.infinity,
                      child: Padding(
                        padding: const EdgeInsets.symmetric(
                          vertical: 4,
                          horizontal: 12,
                        ),
                        child: Text(
                          '화면 미리보기  ·  시험 데이터',
                          textAlign: TextAlign.center,
                          style: TextStyle(
                            fontFamily: font,
                            color: Colors.white,
                            fontSize: 12,
                          ),
                        ),
                      ),
                    ),
                  ),
                  Expanded(child: child!),
                ],
              )
            : null,
        home: PobiChatPage(
          desk: desk,
          onReview: (_, _) async {},
          onPortfolio: () async {},
        ),
      ),
    ),
  );
  await t.pumpAndSettle();
}

void main() {
  test('a product before the web and app destinations stays editable', () {
    expect(
      productSearchSuggestion('무향 세제 1L 두 개, 웹이랑 내 앱에서 찾아줘'),
      '무향 세제 1L 두 개',
    );
    expect(productSearchSuggestion('무향 세제를 맥 웹과 앱에서 검색해줘'), '무향 세제');
    expect(productSearchSuggestion('쿠팡이랑 토스쇼핑에서 무향 세제 찾아줘'), isNull);
  });
  test(
    'a revoked web read forgets the session after the concurrent phone receipt settles',
    () async {
      final memory = Memory(),
          api = _SearchApi(memory)
            ..rejectWeb = true
            ..phoneGate = Completer<void>();
      final desk = await paired(memory, api);
      final phone = desk.createProductSearch(Desk.key(), '무향 세제');
      final web = expectLater(
        desk.searchProductWeb('무향 세제'),
        throwsA(isA<Problem>()),
      );
      api.phoneGate!.complete();
      await phone;
      await web;
      expect(desk.paired, isFalse);
      expect(memory.content, isNull);
    },
  );
  test('only a matching public price is compared across sources', () {
    Task offer(
      String condition, {
      String query = '생수',
      String title = '샘물 생수 2L 6개',
      String header = '상품 검색',
    }) => Task({
      'kind': 'android_shop',
      'product_query': query,
      'place': 'coupang',
      'state': 'succeeded',
      'updated_at': '2026-11-27T03:00:00Z',
      'result': '쿠팡 $header · 집 안드로이드 · $condition\n$title · 5,900원',
    });
    final web = {
      'source': '텐바이텐',
      'status': 'ok',
      'searched_at': '2026-11-27T00:00:00Z',
      'items': [
        {
          'name': '샘물 생수 2000mL 6개',
          'price': 4800,
          'url':
              'https://www.10x10.co.kr/shopping/category_prd.asp?itemid=12345',
          'condition': '상품 상세 표시가 · 옵션별 가격, 쿠폰 적용 조건과 배송비는 판매 페이지에서 확인',
        },
      ],
    };
    expect(
      productSearchReport('생수', web, offer('화면 표시가'), null).comparison.single,
      contains('1,100원'),
    );
    for (final row in [
      offer('와우회원 표시가'),
      offer('화면 표시가', title: '샘물 생수 1L 6개'),
      offer('화면 표시가', header: '오늘 상품'),
      offer('화면 표시가', query: '다른 생수'),
    ]) {
      expect(productSearchReport('생수', web, row, null).comparison, isEmpty);
    }
    final literalQuery = productSearchReport(
      '생수 두 개',
      web,
      offer('화면 표시가', query: '생수 두 개'),
      null,
    );
    expect(literalQuery.apps.first, contains('5,900원'));
    expect(literalQuery.comparison, isEmpty);
    for (final status in ['empty', 'unavailable']) {
      final result = productSearchReport(
        '생수',
        {...web, 'status': status, 'items': []},
        offer('화면 표시가'),
        null,
      );
      expect(result.items, isEmpty);
      expect(result.apps.first, contains('5,900원'));
      expect(result.comparison, isEmpty);
    }
  });
  test(
    'a request for two excludes twelve and blocked shops show their next step',
    () {
      const query = '생수 2개';
      Task offer(String place, String state) => Task({
        'kind': 'android_shop',
        'place': place,
        'product_query': query,
        'state': state,
        'updated_at': '2026-11-27T03:00:00Z',
        'detail': '집 안드로이드 잠금을 풀고 작업함에서 이어 주세요.',
        'result':
            '${shops[place]} 상품 검색 · 집 안드로이드 · 화면 표시가\n샘물 생수 2L 12개 · 6,000원',
      });
      final report = productSearchReport(
        query,
        null,
        offer('coupang', 'succeeded'),
        offer('toss', 'succeeded'),
      );
      expect(report.comparison, isEmpty);
      final blocked = productSearchReport(
        query,
        null,
        offer('coupang', 'needs_user'),
        null,
      );
      expect(blocked.apps.first, contains('잠금을 풀고'));
    },
  );
  test('a Korean pack count compares equivalent size notations', () {
    const query = '무향 세제 1L 두 개';
    Task offer(String place, String title, int price) => Task({
      'kind': 'android_shop',
      'product_query': query,
      'place': place,
      'state': 'succeeded',
      'updated_at': '2026-11-27T00:00:00Z',
      'result':
          '${shops[place]} 상품 검색 · 집 안드로이드 · 화면 표시가\n$title · $price,000원',
    });
    final a = offer('coupang', '무향 세제 1000ml 2개', 6);
    final b = offer('toss', '무향 세제 1L × 2개', 8);
    expect(
      productSearchReport(query, null, a, b).comparison.single,
      contains('2,000원'),
    );
    expect(
      productSearchReport(
        query,
        null,
        offer('coupang', '무향 세제 1000ml 12개', 6),
        offer('toss', '무향 세제 1L 12개', 8),
      ).comparison,
      isEmpty,
    );
  });
  testWidgets('links and private identifiers stay in the form', (t) async {
    final memory = Memory(), api = _SearchApi(memory);
    await openChat(t, await paired(memory, api));
    await t.tap(find.text('맥 웹·휴대폰 앱 상품 검색'));
    await t.pumpAndSettle();
    final field = find.byKey(const ValueKey('product-search-query'));
    for (final term in [
      'https://other.invalid',
      '연락 010-1234-5678',
      '주소 강남로 123',
      'ㅇㅅ',
    ]) {
      await t.enterText(field, term);
      await t.pump();
      expect(
        t
            .widget<FilledButton>(find.widgetWithText(FilledButton, '검색어 보내기'))
            .onPressed,
        isNull,
      );
    }
    expect(api.searches, isEmpty);
    expect(api.web, isEmpty);
  });
  test(
    'product model names ending in 프로 accept numbers and street addresses are withheld',
    () {
      expect(canonicalProductQuery('에어팟 프로 2'), '에어팟 프로 2');
      expect(canonicalProductQuery('고프로 12'), '고프로 12');
      for (final address in [
        '강남구 역삼로 123',
        '테헤란로 123',
        '신림동 123-4',
        '101동 1203호',
        '주소 강남로 123',
      ]) {
        expect(canonicalProductQuery(address), isNull, reason: address);
      }
    },
  );
  testWidgets(
    'a product size is enough to open review with no destination named',
    (t) async {
      final memory = Memory(), api = _SearchApi(memory);
      await openChat(t, await paired(memory, api));
      await t.enterText(find.byType(TextField), '삼다수 2L 찾아줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(
        t
            .widget<TextField>(
              find.byKey(const ValueKey('product-search-query')),
            )
            .controller!
            .text,
        '삼다수 2L',
      );
      expect(api.web, isEmpty);
      expect(api.searches, isEmpty);
      expect(productSearchSuggestion('무선 이어폰 상품을 찾아줘'), '무선 이어폰');
      for (final text in [
        '부산역 찾아줘',
        '내일 오전 열차 찾아줘',
        '인기 상품 찾아줘',
        '공모전 찾아줘',
        '상품 검색 기록 찾아줘',
      ]) {
        expect(productSearchSuggestion(text), isNull);
      }
    },
  );
  test(
    'both authenticated endpoints use the same canonical term and reject private strings',
    () async {
      final memory = Memory(), api = _SearchApi(memory);
      final desk = await paired(memory, api);
      await desk.searchProductWeb('  샘물   생수 ');
      expect(api.web, [
        {'query': '샘물 생수'},
      ]);
      for (final query in ['https://example.org', 'ㅇㅅ', '010-1234-5678']) {
        await expectLater(
          Future.sync(() => desk.searchProductWeb(query)),
          throwsA(isA<Problem>()),
        );
        await expectLater(
          desk.createProductSearch(Desk.key(), query),
          throwsA(isA<Problem>()),
        );
      }
      expect(api.web, hasLength(1));
      expect(api.searches, isEmpty);
    },
  );
  testWidgets('a search handoff shows its query without shelf reporting', (
    t,
  ) async {
    final memory = Memory(), api = _SearchApi(memory);
    final desk = await paired(memory, api);
    final task = Task({
      'id': _c,
      'kind': 'android_shop',
      'place': 'toss',
      'state': 'needs_user',
      'product_query': '무향 세제',
      'summary': '토스쇼핑 상품 검색',
      'updated_at': '2026-11-27T00:00:00Z',
      'version': 1,
    });
    await t.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: TaskDetail(desk: desk, task: task),
          ),
        ),
      ),
    );
    desk.tasks = [task];
    expect(desk.recentMatch('android_shop', 'toss'), isNull);
    expect(find.text('직접 확인한 상품 입력'), findsNothing);
    expect(find.textContaining('무향 세제'), findsWidgets);
    expect(find.textContaining('오늘 상품'), findsNothing);
  });

  testWidgets(
    'an interrupted query survives restart and editing sends a separate key',
    (t) async {
      final memory = Memory(), api = _SearchApi(memory)..lost = true;
      final desk = await paired(memory, api);
      final query = find.byKey(const ValueKey('product-search-query'));
      Future<void> submit(Desk session, String term) async {
        await openChat(t, session);
        await t.tap(find.text('맥 웹·휴대폰 앱 상품 검색'));
        await t.pumpAndSettle();
        await t.enterText(query, term);
        await t.pump();
        await t.tap(find.text('검색어 보내기'));
        await t.pumpAndSettle();
        await t.pumpWidget(const SizedBox());
      }

      await submit(desk, '무향 세제');
      final restarted = Desk(api, memory);
      await restarted.start();
      await submit(restarted, '생수');
      api.lost = false;
      await submit(restarted, ' 무향   세제 ');
      expect(api.searches.map((r) => r['query']), ['무향 세제', '생수', '무향 세제']);
      expect(api.searches[0]['request_key'], api.searches[2]['request_key']);
      expect(
        api.searches[0]['request_key'],
        isNot(api.searches[1]['request_key']),
      );
    },
  );

  testWidgets(
    'starting a new query ignores late results from the preceding request',
    (t) async {
      final memory = Memory(),
          api = _SearchApi(memory)
            ..firstWeb = Completer<Json>()
            ..phoneGate = Completer<void>();
      await openChat(t, await paired(memory, api));
      await t.tap(find.text('맥 웹·휴대폰 앱 상품 검색'));
      await t.pumpAndSettle();
      final field = find.byKey(const ValueKey('product-search-query'));
      Future<void> submit(String term) async {
        await t.enterText(field, term);
        await t.pump();
        await t.tap(find.text('검색어 보내기'));
        await t.pumpAndSettle();
      }

      await submit('커피');
      await Scrollable.ensureVisible(
        t.element(find.text('새 검색')),
        alignment: 0.3,
      );
      await t.pumpAndSettle();
      await t.tap(find.text('새 검색'));
      await t.pumpAndSettle();
      await submit('생수');
      api.phoneGate!.complete();
      api.firstWeb!.complete({
        'source': '텐바이텐',
        'status': 'empty',
        'searched_at': '2026-11-27T01:00:00Z',
        'items': [],
      });
      await t.pumpAndSettle();
      expect(api.searches.map((r) => r['query']), ['커피', '생수']);
      expect(find.textContaining('4,800원'), findsWidgets);
      expect(find.text('“생수” 검색 결과'), findsOneWidget);
    },
  );

  testWidgets('an explicit iPhone search never offers an Android submission', (
    t,
  ) async {
    final memory = Memory(), api = _SearchApi(memory);
    await openChat(t, await paired(memory, api));
    await t.enterText(find.byType(TextField), '맥 웹과 아이폰 앱에서 생수 찾아줘');
    await t.tap(find.byTooltip('메시지 보내기'));
    await t.pumpAndSettle();
    expect(find.text('검색어 보내기'), findsNothing);
    expect(api.web, isEmpty);
    expect(api.searches, isEmpty);
  });
  testWidgets(
    'default detergent search keeps the same product from chat to results',
    (t) async {
      final memory = Memory(), api = _SearchApi(memory);
      await openChat(t, await paired(memory, api));
      await t.enterText(find.byType(TextField), '맥 웹과 휴대폰 앱에서 무향 세제를 검색해줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      final field = find.byKey(const ValueKey('product-search-query'));
      expect(t.widget<TextField>(field).controller!.text, '무향 세제');
      expect(api.web, isEmpty);
      expect(api.searches, isEmpty);
      await screenshot(t, 'review');

      await t.tap(find.text('검색어 보내기'));
      await t.pumpAndSettle();
      expect(api.web.single['query'], '무향 세제');
      expect(api.searches.single['query'], '무향 세제');
      expect(find.text('“무향 세제” 검색 결과'), findsOneWidget);
      expect(find.textContaining('시험용 무향 세제 1L 2개 · 8,900원'), findsOneWidget);
      expect(
        find.textContaining('시험용 무향 세제 1000ml 2개 · 9,900원'),
        findsOneWidget,
      );
      expect(find.textContaining('1,000원 낮아요'), findsOneWidget);
      expect(find.textContaining('생수'), findsNothing);
      await screenshot(t, 'combined-result');
      final draft = find.text('이 가격으로 글 만들기').first;
      await t.ensureVisible(draft);
      await t.pumpAndSettle();
      await t.tap(draft);
      await t.pumpAndSettle();
      expect(find.text('릴스 대본'), findsOneWidget);
      expect(find.text('내 맥에 저장하기'), findsOneWidget);
    },
  );

  testWidgets(
    'explicit Mac web and phone request previews and edits its query before posting',
    (t) async {
      final memory = Memory(), api = _SearchApi(memory);
      final desk = await paired(memory, api);
      await openChat(t, desk);
      expect(find.text('맥 웹·휴대폰 앱 상품 검색'), findsOneWidget);
      await t.enterText(find.byType(TextField), '맥 웹과 휴대폰 앱에서 무향 세제를 검색해줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      final query = find.byKey(const ValueKey('product-search-query'));
      expect(t.widget<TextField>(query).controller!.text, '무향 세제');
      expect(api.searches, isEmpty);
      expect(api.web, isEmpty);
      await t.enterText(query, '샘물 생수');
      await t.testTextInput.receiveAction(TextInputAction.done);
      await t.pumpAndSettle();
      api.phoneGate = Completer<void>();
      await t.tap(find.text('검색어 보내기'));
      await t.pumpAndSettle();
      expect(api.web, [
        {'query': '샘물 생수'},
      ]);
      expect(api.searches.single['query'], '샘물 생수');
      expect(find.textContaining('4,800원'), findsOneWidget);
      api.phoneGate!.complete();
      await t.pumpAndSettle();
      expect(find.textContaining('5,900원'), findsOneWidget);
      expect(find.textContaining('기기 연결 대기'), findsOneWidget);
      expect(find.textContaining('1,100원'), findsOneWidget);
      final calls = <MethodCall>[];
      const channel = MethodChannel('pobi/private');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (method) async {
        calls.add(method);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await t.ensureVisible(find.text('상품 원문 열기'));
      await t.tap(find.text('상품 원문 열기'));
      await t.pumpAndSettle();
      expect(calls.single.method, 'openProductSource');
      expect(
        calls.single.arguments,
        'https://www.10x10.co.kr/shopping/category_prd.asp?itemid=12345',
      );
    },
  );
}
