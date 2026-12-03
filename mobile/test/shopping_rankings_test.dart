import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/shopping_rankings.dart';

void main() {
  String naverRow(int rank, String host) =>
      '''
    <li><a class="twoTierProductCardResponsive_link__x" href="https://$host/main/products/100"></a>
    <strong class="twoTierProductCardResponsive_ranking__x">$rank<span>위</span></strong>
    <strong id="title_100">테스트 상품 $rank</strong></li>''';

  test(
    'Naver preserves original ranks and excludes other sellers and lists',
    () {
      final rows = ShoppingStore.naver.parse('''
      <div class="chartListResponsive_tooltip__z"><p>11.24. 기준, 네이버플러스 스토어 구매 데이터를 활용</p></div>
      <ul class="bestProductListResponsive_best_product_list_responsive__x">
      ${naverRow(1, 'mall.example')}${naverRow(2, 'smartstore.naver.com')}</ul>
      <ul>${naverRow(3, 'smartstore.naver.com')}</ul>''');
      expect(rows.items.single.name, '테스트 상품 2');
      expect(rows.items.single.rank, 2);
      expect(rows.basisDate, '11.24.');
    },
  );

  test(
    'Coupang shows only repeat best-selling awardees without numeric ranks',
    () {
      String group(String title, String item) =>
          '''
      <div class="product-list"><div class="product-list-header__title">$title</div>
      <span class="product-unit-info__title">$item</span></div>''';
      final result = ShoppingStore.coupang.parse(
        group('광고', '광고 상품') +
            group('베스트셀링 연속수상', '수상 상품') +
            group('신상품', '신상품 예시'),
      );
      expect(result.items.single.name, '수상 상품');
      expect(result.items.single.rank, isNull);
    },
  );

  test('empty, access-denied and unknown layouts are unavailable', () {
    for (final store in ShoppingStore.values) {
      for (final text in ['', '<h1>Access Denied</h1>', '<div>상품 예시</div>']) {
        expect(() => store.parse(text), throwsFormatException);
      }
    }
  });
}
