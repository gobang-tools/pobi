import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/grocery_import.dart';

void main() {
  test('주문서 합계는 포인트 사용 전이라고 명시된 금액만 옮긴다', () {
    expect(
      readGroceryEvidence(
        '포인트 사용 전 결제예정금액 12,500원\n카드결제금액 12,000원',
        kind: 'quote',
      ),
      {'checkout_total': '12500'},
    );
    expect(
      readGroceryEvidence('포인트 사용 전 결제예정금액 12,500원', kind: 'actual'),
      isEmpty,
    );
    expect(
      readGroceryEvidence('결제예정금액 12,000원\n포인트 사용 500P', kind: 'quote'),
      isEmpty,
    );
  });
  test(
    'Coupang and Kurly quotes accept only explicit basket-level amounts',
    () {
      expect(
        readGroceryEvidence('''
총 상품금액 32,000원
쿠폰 할인 −1,500원
배송비 무료
배송 조건 추가 구매액 2,000원
결제 예정 금액 32,500원
도착 예정 2026년 11월 28일 (토) 오전 7:00
주문번호 73110609
배송지 우리집
''', kind: 'quote'),
        {
          'coupon': '1500',
          'shipping': '0',
          'extra': '2000',
          'eta': '2026-11-28T07:00:00+09:00',
        },
      );
      expect(
        readGroceryEvidence(
          '주문상품금액\n25,200원\n쿠폰 할인금액\n-300원\n최종 배송비 3,000원',
          kind: 'quote',
        ),
        {'items_total': '25200', 'coupon': '300', 'shipping': '3000'},
      );
    },
  );

  test(
    'whole basket with extras and a single product price are never the planned subtotal',
    () {
      expect(
        readGroceryEvidence(
          '총 상품금액 32,000원\n배송 조건 추가 구매액 2,000원',
          kind: 'quote',
        ),
        {'extra': '2000'},
      );
      expect(
        readGroceryEvidence(
          '원래 살 상품 합계 30,000원\n추가 구매 금액 2,000원',
          kind: 'quote',
        ),
        {'items_total': '30000', 'extra': '2000'},
      );
      expect(readGroceryEvidence('상품금액 15,000원', kind: 'quote'), isEmpty);
      expect(readGroceryEvidence('배송비 0원\n배송비: 착불', kind: 'quote'), isEmpty);
      expect(
        readGroceryEvidence('총 상품금액 32,000원\n추가 구매 금액: 확인 필요', kind: 'quote'),
        isEmpty,
      );
    },
  );

  test(
    'Npay receipt separates actually used points from accrued points and cash',
    () {
      expect(
        readGroceryEvidence('''
Npay 포인트 사용 2,000P
적립 예정 450P
카드 결제금액 28,000원
총 결제금액 30,000원
배송완료 2026-11-28T06:04:55+09:00
결제 일시 2026-11-27 21:15
주문일 2026-11-27 20:52
도착 예정 2026-11-28 07:00
''', kind: 'actual'),
        {
          'points': '2000',
          'paid': '28000',
          'arrived_at': '2026-11-28T06:04:55+09:00',
          'paid_at': '2026-11-27T21:15:00+09:00',
        },
      );
      expect(
        readGroceryEvidence(
          '총 결제금액 25,000원\n예정 적립금 0원\n도착 예정 내일 아침',
          kind: 'actual',
        ),
        isEmpty,
      );
      expect(
        readGroceryEvidence(
          '카드 결제금액 28000원\n포인트 사용 500원\n결제하기',
          kind: 'actual',
        ),
        isEmpty,
      );
      expect(
        readGroceryEvidence(
          '포인트 사용 500원\n배송완료 2026-11-28 06:00',
          kind: 'quote',
        ),
        isEmpty,
      );
    },
  );

  test(
    'leaves conflicting, combined, repeated and malformed money for manual entry',
    () {
      expect(
        readGroceryEvidence('''
배송비 0원
배송비 3,000원
배송비 0원
상품금액 20,000원 18,000원
쿠폰 할인 -1,00원
추가 구매 금액 -1000원
''', kind: 'quote'),
        isEmpty,
      );
      expect(
        readGroceryEvidence(
          '카드 결제금액 500원\n현금 결제금액 500원\n포인트 사용 500P',
          kind: 'actual',
        ),
        {'points': '500'},
      );
      expect(
        readGroceryEvidence(
          '결제예정금액 38,000원\n최대 쿠폰 할인 100원\n3만원 이상 무료배송',
          kind: 'quote',
        ),
        isEmpty,
      );
      expect(
        readGroceryEvidence(
          '쿠폰 할인\n3,000원',
          kind: 'quote',
          allowFollowingLine: false,
        ),
        isEmpty,
      );
      expect(
        readGroceryEvidence('배송비 1P\n쿠폰 할인 100\n상품금액 19 500원', kind: 'quote'),
        isEmpty,
      );
    },
  );

  test('쿠폰 만료와 주문 마감 중 실제로 더 이른 시각을 견적에 옮긴다', () {
    const order =
        '쿠폰 할인 -1,000원\n쿠폰 만료 2026-11-28T13:00:00Z\n주문 마감 2026-11-28 21:40';
    expect(readGroceryEvidence(order, kind: 'quote'), {
      'coupon': '1000',
      'expires_at': '2026-11-28T21:40:00+09:00',
    });
    expect(readGroceryEvidence(order, kind: 'actual'), isEmpty);
    expect(readGroceryEvidence('주문 마감\n2026-11-28 21:40', kind: 'quote'), {
      'expires_at': '2026-11-28T21:40:00+09:00',
    });
    expect(
      readGroceryEvidence('쿠폰 만료 2026-11-28 22:00\n주문 마감: 오늘 밤', kind: 'quote'),
      isNot(contains('expires_at')),
    );
  });

  test('dates require a valid full date and unambiguous time', () {
    for (final date in [
      '내일 오전 7:00',
      '11/28 07:00',
      '2026-11-28',
      '2026-02-30 07:00',
      '2026-11-28 (일) 07:00',
      '2026-11-28 7:60',
      '2026-11-28 07:00~09:00',
      '2026-11-28 07:00+18:00',
      '2026-11-2807:00',
      '2026-11-28 오후 13:30',
    ]) {
      expect(
        readGroceryEvidence('도착예정 $date', kind: 'quote'),
        isEmpty,
        reason: date,
      );
    }
    expect(
      readGroceryEvidence(
        '도착 예정 2026.11.28.(토) 오후 12:10',
        kind: 'quote',
      )['eta'],
      '2026-11-28T12:10:00+09:00',
    );
    expect(
      readGroceryEvidence(
        '실제 도착 2026-11-28T08:30:00Z',
        kind: 'actual',
      )['arrived_at'],
      '2026-11-28T08:30:00Z',
    );
  });

  test(
    'never carries over the original order, private labels or an unrecognized kind',
    () {
      const privateText =
          '홍길동 고객님\n주문번호 123456789\n배송지 서울특별시\n성명: 홍길동\n문 앞 비밀번호 1234\n배송비 2,500원';
      expect(readGroceryEvidence(privateText, kind: 'quote'), {
        'shipping': '2500',
      });
      expect(readGroceryEvidence(privateText, kind: 'other'), isEmpty);
      expect(readGroceryEvidence('X' * 33000, kind: 'quote'), isEmpty);
    },
  );

  testWidgets('판매처가 다르거나 여러 곳이면 주문 값을 옮길 수 없다', (tester) async {
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    var source = '';
    messenger.setMockMethodCallHandler(
      SystemChannels.platform,
      (call) async =>
          call.method == 'Clipboard.getData' ? {'text': source} : null,
    );
    addTearDown(
      () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
    );
    final read = <Map<String, String>>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: GroceryImportButton(
            store: 'coupang',
            kind: 'quote',
            onRead: read.add,
          ),
        ),
      ),
    );
    for (final header in ['마켓컬리 주문서', '쿠팡\n네이버 스마트스토어']) {
      source = '$header\n배송비 무료';
      await tester.tap(find.text('주문서 글 붙여넣기'));
      await tester.pumpAndSettle();
      expect(find.text('주문서 판매처를 확인해 주세요'), findsOneWidget);
      expect(find.text('입력칸에 옮기기'), findsNothing);
      await tester.tap(find.text('닫기'));
      await tester.pumpAndSettle();
    }
    expect(read, isEmpty);
    source = '쿠팡 주문서\n배송비 무료';
    await tester.tap(find.text('주문서 글 붙여넣기'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('입력칸에 옮기기'));
    expect(read, [
      {'shipping': '0'},
    ]);
  });

  testWidgets(
    'owner selects the photo, reviews values and explicitly confirms a planned subtotal',
    (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      final calls = <MethodCall>[];
      final read = <Map<String, String>>[];
      const bridge = MethodChannel('pobi/private');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(bridge, (call) async {
        calls.add(call);
        if (call.method == 'pickGroceryScreen') {
          return '총 상품금액 44,000원\n배송비 무료\n전화번호 010-0000-0000';
        }
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(bridge, null));
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: GroceryImportButton(
              store: 'kurly',
              kind: 'quote',
              onRead: read.add,
            ),
          ),
        ),
      );
      expect(calls, isEmpty);
      await tester.tap(find.text('컬리 장바구니'));
      await tester.pumpAndSettle();
      expect(calls.single.method, 'openGroceryCart');
      expect(calls.single.arguments, 'kurly');
      await tester.tap(find.text('주문 화면 선택'));
      await tester.pumpAndSettle();
      expect(find.textContaining('010-'), findsNothing);
      expect(
        tester
            .widget<CheckboxListTile>(
              find.widgetWithText(CheckboxListTile, '원래 살 상품 합계'),
            )
            .value,
        false,
      );
      expect(read, isEmpty);
      await tester.tap(find.text('취소'));
      await tester.pumpAndSettle();
      expect(read, isEmpty);
      await tester.tap(find.text('주문 화면 선택'));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<FilledButton>(find.widgetWithText(FilledButton, '입력칸에 옮기기'))
            .onPressed,
        isNull,
      );
      await tester.tap(find.text('컬리 주문서가 맞아요'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('원래 살 상품 합계'));
      await tester.tap(find.text('입력칸에 옮기기'));
      await tester.pumpAndSettle();
      expect(read.single, {'items_total': '44000', 'shipping': '0'});
      expect(calls.map((call) => call.method), [
        'openGroceryCart',
        'pickGroceryScreen',
        'pickGroceryScreen',
      ]);
      debugDefaultTargetPlatformOverride = null;
    },
  );

  testWidgets(
    'a pasted receipt stays local and blank input remains editable by hand',
    (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      String text = '받는 사람 홍길동';
      final clipboardCalls = <String>[];
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.getData') {
          clipboardCalls.add(call.method);
          return {'text': text};
        }
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
      );
      final read = <Map<String, String>>[];
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: GroceryImportButton(
              store: 'naver',
              kind: 'actual',
              onRead: read.add,
            ),
          ),
        ),
      );
      expect(clipboardCalls, isEmpty);
      expect(find.text('주문 화면 선택'), findsNothing);
      await tester.tap(find.text('주문서 글 붙여넣기'));
      await tester.pumpAndSettle();
      expect(find.textContaining('직접 적어 주세요'), findsOneWidget);
      text = 'Npay 포인트 사용 300P\n주문번호 667788';
      await tester.tap(find.text('주문서 글 붙여넣기'));
      await tester.pumpAndSettle();
      expect(read, isEmpty);
      await tester.tap(find.text('입력칸에 옮기기'));
      await tester.pumpAndSettle();
      expect(read.single, {'points': '300'});
      expect(clipboardCalls.length, 2);
      debugDefaultTargetPlatformOverride = null;
    },
  );
}
