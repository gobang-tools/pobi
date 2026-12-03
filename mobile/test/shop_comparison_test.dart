import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/shop_comparison.dart';

Task offer(
  String place, {
  String title = '샘물 생수 2L × 6개',
  String price = '5,900원',
  String kind = 'android_shop',
  String source = '집 안드로이드',
  String condition = '화면 표시가',
  String state = 'succeeded',
  String updated = '2026-11-26T16:30:00.000000+00:00',
  String? result,
}) => Task({
  'id': 'fixture-$place',
  'place': place,
  'kind': kind,
  'state': state,
  'updated_at': updated,
  'result':
      result ?? '${shops[place]} 오늘 상품 · $source · $condition\n$title · $price',
});

void main() {
  test(
    'compares recorded prices for one matching identity, volume and count',
    () {
      final report = compareShopTasks(
        '샘물 생수',
        offer('coupang'),
        offer(
          'toss',
          title: '샘물 생수, 2000mL, 6개',
          price: '7,000원',
          kind: 'ios_shop',
          source: '사용자 확인',
        ),
      );
      for (final evidence in [
        '쿠팡이 1,100원',
        '5,900원',
        '7,000원',
        '집 안드로이드',
        '사용자 확인',
        '화면 표시가',
        '2026-11-27 01:30 KST',
        '배송비',
        '쿠폰',
      ]) {
        expect(report, contains(evidence));
      }
    },
  );

  test('matches each requested word even when the title adds a descriptor', () {
    final report = compareShopTasks(
      '무향 세제',
      offer('coupang', title: '무향 액체 세제 1L 2개'),
      offer('toss', title: '유향 액체 세제 1L 2개', price: '3,200원'),
    );
    expect(report, contains('5,900원'));
    expect(report, isNot(contains('3,200원')));
    expect(report, contains('비교 보류'));
  });

  test('handles normalized mass, explicit multiplier and equality', () {
    final report = compareShopTasks(
      '쌀',
      offer('coupang', title: '향미 쌀 0.5kg x 2'),
      offer('toss', title: '향미 쌀 500g 2개'),
    );
    expect(report, contains('같아요'));
  });

  test('keeps nonmatching and ambiguous offers out of comparison', () {
    for (final pair in [
      ('샘물 생수 2L 6개', '다른 생수 2L 6개'),
      ('샘물 생수 2L 6개', '샘물 생수 2L 2개'),
      ('샘물 생수 2L 6개', '샘물 생수 2kg 6개'),
      ('샘물 생수 2L', '샘물 생수 2L'),
      ('샘물 생수 6개', '샘물 생수 6개'),
      ('샘물 생수 1L 2L 6개', '샘물 생수 1L 2L 6개'),
      ('샘물 생수 1+1 2L 6개', '샘물 생수 1+1 2L 6개'),
      ('샘물 생수 총 2L 6개', '샘물 생수 총 2L 6개'),
      ('샘물 생수 2L 6개 2팩', '샘물 생수 2L 6개 2팩'),
      ('샘물 생수 1~2L 6개', '샘물 생수 1~2L 6개'),
    ]) {
      expect(
        compareShopTasks(
          '생수',
          offer('coupang', title: pair.$1),
          offer('toss', title: pair.$2),
        ),
        contains('비교 보류'),
        reason: pair.toString(),
      );
    }
    final unrelated = compareShopTasks('커피', offer('coupang'), offer('toss'));
    expect(unrelated, contains('찾지 못했어요'));
    expect(unrelated, isNot(contains('5,900원')));
    final multiple = compareShopTasks(
      '생수',
      offer(
        'coupang',
        result:
            '쿠팡 오늘 상품 · 집 안드로이드 · 화면 표시가\n샘물 생수 2L × 6개 · 5,900원\n다른 생수 2L × 6개 · 6,900원',
      ),
      offer('toss'),
    );
    expect(multiple, contains('비교 보류'));
    expect(multiple, contains('6,900원'));
  });

  test(
    'keeps membership, missing time and different observation days visible',
    () {
      final wow = compareShopTasks(
        '생수',
        offer('coupang', condition: '와우회원 표시가'),
        offer('toss'),
      );
      expect(wow, contains('와우회원 표시가'));
      expect(wow, contains('비교 보류'));
      for (final time in ['', '2026-11-25T00:00:00Z']) {
        final different = compareShopTasks(
          '생수',
          offer('coupang'),
          offer('toss', updated: time),
        );
        expect(different, contains('비교 보류'));
      }
    },
  );

  test(
    'shows each incomplete state independently without reviving stale rows',
    () {
      for (final state in [
        'failed',
        'cancelled',
        'running',
        'queued',
        'needs_user',
        'waiting_device',
      ]) {
        final report = compareShopTasks(
          '생수',
          null,
          offer('toss', state: state),
        );
        expect(report, contains('쿠팡'));
        expect(report, contains('토스쇼핑'));
        expect(report, contains(stateLabels[state]!));
        expect(report, isNot(contains('5,900원')));
      }
      final partial = compareShopTasks('생수', offer('coupang'), null);
      expect(partial, contains('5,900원'));
      expect(partial, contains('비교 보류'));
    },
  );

  test('does not repeat result data from the wrong store, origin or task', () {
    for (final task in [
      offer('toss'),
      offer('coupang', kind: 'web_place'),
      offer('coupang', kind: 'ios_shop'),
      offer('coupang', source: '웹'),
      offer('coupang', source: '사용자 확인', condition: '와우회원 표시가'),
      offer(
        'coupang',
        result: '토스쇼핑 오늘 상품 · 집 안드로이드 · 화면 표시가\n샘물 생수 2L 6개 · 5,900원',
      ),
      offer(
        'coupang',
        result: '쿠팡 오늘 상품 · 집 안드로이드 · 화면 표시가\n샘물 생수 2L 6개 · 5,900원\n잘못된 줄',
      ),
      Task({}),
    ]) {
      final report = compareShopTasks('생수', task, null);
      expect(report, isNot(contains('5,900원')));
      expect(report, contains('비교 보류'));
    }
  });
}
