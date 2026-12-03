import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/shop_comparison.dart';

const query = '무향 세제 1L 두 개';
const webCondition = '상품 상세 표시가 · 옵션별 가격, 쿠폰 적용 조건과 배송비는 판매 페이지에서 확인';

Json webOffer(String title, {String condition = webCondition}) => {
  'source': '텐바이텐',
  'searched_at': '2026-11-27T02:00:00Z',
  'status': 'ok',
  'items': [
    {
      'name': title,
      'condition': condition,
      'price': 6000,
      'url': 'https://www.10x10.co.kr/shopping/category_prd.asp?itemid=42',
    },
  ],
};

Task appOffer(String place, List<String> titles, {String keyword = query}) =>
    Task({
      'kind': 'android_shop',
      'place': place,
      'product_query': keyword,
      'state': 'succeeded',
      'updated_at': '2026-11-27T03:00:00Z',
      'result': [
        '${shops[place]} 상품 검색 · 집 안드로이드 · 화면 표시가',
        for (final title in titles) '$title · 7,000원',
      ].join('\n'),
    });

void main() {
  test(
    'numeric brand and model are identity, package is the trailing specification',
    () {
      for (final (requested, title, compare) in [
        ('2080 치약 120g 3개', '2080 치약 120g 3개', true),
        ('비타민 B12 정제 50g 2개', '비타민 B12 정제 50g 2개', true),
        ('세제 AB-120 1L 2개', '세제 AB-120 1000ml 2개', true),
        ('세제 AB-120 1L 2개', '세제 AB-1200 1L 2개', false),
        ('듀얼 세제', '듀얼 세제 500ml-1L 2L 2개', false),
        ('비타민 B12 정제 50g 2개', '비타민 B120 정제 50g 2개', false),
        ('2080 치약 120g 3개', '2080 치약 120g 2개', false),
        ('듀얼 세제', '듀얼 세제 500ml 1L 2개', false),
        ('모델 B12', '모델 B120 50g 2개', false),
      ]) {
        final report = productSearchReport(
          requested,
          webOffer(title),
          appOffer('coupang', [title], keyword: requested),
          null,
        );
        expect(
          report.comparison.isNotEmpty,
          compare,
          reason: '$requested / $title',
        );
      }
      final differentModels = productSearchReport(
        '모델',
        webOffer('모델 B1 23 50g 2개'),
        appOffer('coupang', ['모델 B12 3 50g 2개'], keyword: '모델'),
        null,
      );
      expect(differentModels.comparison, isEmpty);
    },
  );

  test(
    'both sources require valid calendar fields before grouping by KST day',
    () {
      const title = '무향 세제 1L 2개';
      for (final (webAt, appAt, comparable) in [
        ('2026-11-31T03:00:00Z', '2026-12-01T03:00:00Z', false),
        ('2026-12-01T03:00:00Z', '2026-11-30T27:00:00Z', false),
        ('2026-02-29T01:00:00Z', '2026-03-01T01:00:00Z', false),
        ('2024-02-29T15:00:00.123456Z', '2024-03-01T00:00:00+09:00', true),
        ('2024-02-29T14:59:59Z', '2024-03-01T00:00:00+09:00', false),
        ('2026-11-27T10:00:00+09:60', '2026-11-27T00:00:00Z', false),
      ]) {
        final web = webOffer(title)..['searched_at'] = webAt;
        final app = appOffer('coupang', [title], keyword: title);
        app.data['updated_at'] = appAt;
        expect(
          productSearchReport(title, web, app, null).comparison.isNotEmpty,
          comparable,
          reason: '$webAt / $appAt',
        );
      }
    },
  );

  test(
    'corrupt or incomplete execution evidence cannot feed price comparisons',
    () {
      const title = '무향 세제 1L 2개';
      final a = appOffer('coupang', [title]);
      const at = '2026-11-27T03:00:00Z';
      final steps = [
        {'stage': 'foreground', 'at': at},
        {'stage': 'query_verified', 'at': at},
        {'stage': 'submitted', 'at': at},
        {'stage': 'results_read', 'at': at, 'count': 1},
      ];
      Task native(Object progress) => Task({
        ...a.data,
        'search_progress': progress,
        'detail': '지정한 집 안드로이드에서 ‘$query’ 검색 결과의 상품명과 같은 카드에 표시된 가격을 읽었습니다.',
      });
      for (final evidence in [
        [steps.first],
        [steps[1], steps.first, ...steps.skip(2)],
        [
          ...steps.take(3),
          {...steps.last, 'count': 2},
        ],
        [
          ...steps.take(3),
          {...steps.last, 'at': '2026-11-32T03:00:00Z'},
        ],
        [...steps, steps.last],
        '손상',
      ]) {
        final report = productSearchReport(
          query,
          webOffer(title),
          native(evidence),
          null,
        );
        expect(report.comparison, isEmpty);
        expect(report.apps.first, isNot(contains('7,000원')));
        expect(report.appResultCounts, isEmpty);
      }
      final afterClockCorrection = [
        ...steps.take(3),
        {...steps.last, 'at': '2026-11-27T02:59:59Z'},
      ];
      expect(
        productSearchReport(
          query,
          webOffer(title),
          native(afterClockCorrection),
          null,
        ).comparison,
        hasLength(1),
      );
      final report = productSearchReport(
        query,
        webOffer(title),
        native(steps),
        null,
      );
      expect(report.comparison, hasLength(1));
      expect(report.appResultCounts, {'coupang': 1});
    },
  );

  test(
    'the hold includes the concrete quantity mismatch when only one source qualifies',
    () {
      final report = productSearchReport(
        query,
        webOffer('무향 세제 1L 1개'),
        appOffer('coupang', ['무향 세제 1L 2개']),
        null,
      );
      expect(report.comparisonHold, contains('판매처가 한 곳'));
      expect(report.comparisonHold, contains('수량 다름 · 요청 2개 / 상품 1개'));
      expect(report.appResultCounts, {'coupang': 1});
      final match = productSearchReport(
        query,
        webOffer('무향 세제 1L 2개'),
        appOffer('coupang', ['무향 세제 1L 2개']),
        null,
      );
      expect(match.comparisonHold, isNull);
    },
  );

  test('each app result explains its own match independently', () {
    const names = ['맑은 무향 세제 1L 2개', '무향 세제 1L 1개', '무향 섬유유연제 1L 2개'];
    final app = productSearchReport(
      query,
      null,
      appOffer('coupang', names),
      null,
    ).apps.first;
    for (final (name, reason) in [
      (names[0], '요청 규격 일치'),
      (names[1], '수량 다름 · 요청 2개 / 상품 1개'),
      (names[2], '연관 상품 · 상품명에 “세제” 없음'),
    ]) {
      expect(app, contains('$name · 7,000원\n$reason'));
    }
  });

  test(
    'partial requests match the specified amount and guard numeric boundaries',
    () {
      for (final (keyword, title, compares, reason) in [
        ('무향 세제 1L', '무향 세제 1000ml 2개', true, '요청 용량·중량 일치'),
        ('무향 세제 1L', '무향 세제 11L 2개', false, '용량·중량 다름'),
        ('무향 세제 두 개', '무향 세제 1L 12개', false, '수량 다름'),
        ('무향 세제 2개', '무향 세제 1L 2개', true, '요청 수량 일치'),
        ('무향 세제 1L', '무향 세제용 펌프 1L 2개', false, '연관 상품'),
      ]) {
        final report = productSearchReport(
          keyword,
          webOffer(title),
          appOffer('coupang', [title], keyword: keyword),
          null,
        );
        expect(report.apps.first, contains(reason));
        expect(report.comparison.isNotEmpty, compares);
      }
    },
  );

  test('reports the observed reason a comparison is pending', () {
    const title = '무향 세제 1L 2개';
    final a = appOffer('coupang', [title]), b = appOffer('toss', [title]);
    final duplicateSource = appOffer('toss', [title, '무향 세제 1000ml 2개']);
    final old = Task({...b.data, 'updated_at': '2026-11-25T03:00:00Z'});
    final member = Task({
      ...a.data,
      'result': (a.data['result'] as String).replaceFirst('화면 표시가', '와우회원 표시가'),
    });
    for (final (left, right, reason) in [
      (a, null, '판매처가 한 곳'),
      (a, old, '기록 날짜'),
      (member, b, '회원가'),
      (a, duplicateSource, '같은 판매처에'),
      (a, appOffer('toss', ['다른 상표 무향 세제 1L 2개']), '상품명·옵션·규격'),
    ]) {
      final report = productSearchReport(query, null, left, right);
      expect(report.comparisonHold, startsWith('비교 보류 ·'));
      expect(report.comparisonHold, contains(reason));
      expect(report.comparison, isEmpty);
    }
  });

  test(
    'newly attested native results require a matching summary and legacy data still reads',
    () {
      final a = appOffer('coupang', ['무향 세제 1L 2개']);
      final events = [
        {'stage': 'foreground', 'at': '2026-11-27T03:00:00Z'},
      ];
      final rejected = Task({
        ...a.data,
        'search_progress': events,
        'detail': '대상 불일치',
      });
      expect(
        productSearchReport(query, null, rejected, null).apps.first,
        isNot(contains('7,000원')),
      );
      expect(
        productSearchReport(query, null, a, null).apps.first,
        contains('7,000원'),
      );
    },
  );

  test(
    'web and apps use the same labels and only eligible packages compare',
    () {
      for (final (title, reason, compares) in [
        ('무향 세제 1000ml 두개입', '요청 규격 일치', true),
        ('무향 세제 1L × 2', '요청 규격 일치', true),
        ('무향 세제 500ml 2개', '용량·중량 다름 · 요청 1L / 상품 500ml', false),
        ('무향 세제 1L 열두 개', '수량 다름 · 요청 2개 / 상품 12개', false),
        ('무향 섬유유연제 1L 2개', '연관 상품', false),
        ('무향 세제용 공병 1L 2개', '연관 상품', false),
        ('무향 세제 전용 펌프 1L 2개', '연관 상품', false),
        ('무향 세제 1L', '규격 미확인', false),
        ('무향 세제 1L 2개 옵션 선택', '옵션 확인 필요', false),
        ('티셔츠 1L 2개', '검색어 불일치', false),
      ]) {
        final report = productSearchReport(
          query,
          webOffer(title),
          null,
          appOffer('toss', [title]),
        );
        expect(
          report.items.single.matchReason,
          contains(reason),
          reason: title,
        );
        expect(report.apps.last, contains(reason), reason: title);
        expect(report.comparison.isNotEmpty, compares, reason: title);
      }
    },
  );

  test(
    'identical titles with an accessory suffix never compare on keywords alone',
    () {
      const keyword = '무향 세제', accessory = '무향 세제용 용기 1L 2개';
      final report = productSearchReport(
        keyword,
        webOffer(accessory),
        null,
        appOffer('toss', [accessory], keyword: keyword),
      );
      expect(report.comparison, isEmpty);
      expect(report.apps.last, contains('연관 상품'));
    },
  );

  test('a keyword-only search identifies what is actually confirmed', () {
    const keyword = '무향 세제', title = '맑은 무향 세제 1L 2개';
    final report = productSearchReport(
      keyword,
      webOffer(title),
      appOffer('coupang', [title], keyword: keyword),
      null,
    );
    expect(report.apps.first, contains('검색어 일치 · 요청 규격 미지정'));
    expect(report.comparison, hasLength(1));
  });

  test(
    'an ambiguous web price remains visible with the reason for exclusion',
    () {
      const title = '무향 세제 1L 2개';
      final report = productSearchReport(
        query,
        webOffer(title, condition: '옵션 최저가'),
        appOffer('coupang', [title]),
        null,
      );
      expect(report.items.single.matchReason, contains('가격 조건 확인 필요'));
      expect(report.comparison, isEmpty);
    },
  );

  test('only trusted shop-specific handoff guidance is displayed', () {
    final task = appOffer('coupang', ['무향 세제']);
    String status(String state, String detail) => productSearchReport(
      query,
      null,
      Task({...task.data, 'state': state, 'detail': detail}),
      null,
    ).apps.first;
    const why = '쇼핑 앱을 여는 데 필요한 화면을 확인하지 못했습니다.';
    String guidance(String shop) =>
        '$why 지정한 집 안드로이드에서 $shop 상품 검색 화면을 확인한 뒤 이어해 주세요.';
    expect(status('needs_user', guidance('쿠팡')), contains(why));
    expect(status('needs_user', guidance('토스쇼핑')), isNot(contains(why)));
    expect(status('needs_user', '임의 원문'), isNot(contains('임의 원문')));
    expect(status('running', ''), contains('작업 접수됨'));
  });
}
