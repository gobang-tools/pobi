import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:html/parser.dart' as html;

typedef PopularItem = ({String name, int? rank});
typedef ShoppingList = ({List<PopularItem> items, String? basisDate});

enum ShoppingStore {
  naver(
    '네이버',
    '네이버플러스 스토어 · 많이 구매한 BEST',
    '전체 일간 순위에서 스마트스토어 상품만 표시해요.',
    'https://snxbest.naver.com/product/best/buy?ageType=ALL&categoryId=A&periodType=DAILY&sortType=PRODUCT_BUY',
  ),
  coupang(
    '쿠팡',
    '쿠팡 · 베스트셀링 연속 수상',
    '쿠팡 베스트 어워즈에 실린 순서로 표시해요.',
    'https://pages.coupang.com/m/149139',
  );

  const ShoppingStore(this.tab, this.heading, this.description, this.address);
  final String tab, heading, description, address;

  ShoppingList parse(String source) {
    final document = html.parse(source);
    final items = <PopularItem>[];
    String? date;
    if (this == naver) {
      final note =
          document
              .querySelector('[class*="chartListResponsive_tooltip__"] p')
              ?.text ??
          '';
      if (!note.contains('구매 데이터')) {
        throw const FormatException('Unknown chart');
      }
      date = RegExp(r'(\d{1,2}\.\d{1,2}\.)\s*기준').firstMatch(note)?.group(1);
      final list = document.querySelector(
        'ul[class*="bestProductListResponsive_best_product_list"]',
      );
      if (list == null) throw const FormatException('Missing chart');
      final seen = <int>{};
      for (final row in list.children) {
        final href = row
            .querySelector('a[class*="ProductCardResponsive_link__"]')
            ?.attributes['href'];
        final uri = Uri.tryParse(href ?? '');
        if (uri?.scheme != 'https' || uri?.host != 'smartstore.naver.com') {
          continue;
        }
        final name =
            row.querySelector('strong[id^="title_"]')?.text.trim() ?? '';
        final label =
            row.querySelector('strong[class*="_ranking__"]')?.text.trim() ?? '';
        final match = RegExp(r'^([1-9]\d*)\s*위$').firstMatch(label);
        if (name.isEmpty || match == null) continue;
        final rank = int.parse(match.group(1)!);
        if (seen.add(rank)) items.add((name: name, rank: rank));
        if (items.length == 10) break;
      }
    } else {
      for (final list in document.querySelectorAll('.product-list')) {
        if (list.querySelector('.product-list-header__title')?.text.trim() !=
            '베스트셀링 연속수상') {
          continue;
        }
        for (final title in list.querySelectorAll(
          '.product-unit-info__title',
        )) {
          final name = title.text.trim();
          if (name.isNotEmpty) items.add((name: name, rank: null));
          if (items.length == 10) break;
        }
        if (items.isNotEmpty) break;
      }
    }
    if (items.isEmpty) throw const FormatException('No verified list');
    return (items: items, basisDate: date);
  }

  Future<ShoppingList> load(HttpClient client) async {
    final request = await client.getUrl(Uri.parse(address));
    request.followRedirects = false;
    final response = await request.close();
    if (response.statusCode != HttpStatus.ok) {
      throw const HttpException('List unavailable');
    }
    final bytes = <int>[];
    await for (final chunk in response) {
      if (bytes.length + chunk.length > 2 * 1024 * 1024) {
        throw const FormatException('Page too large');
      }
      bytes.addAll(chunk);
    }
    return parse(utf8.decode(bytes));
  }
}

class ShoppingCatalog {
  ShoppingCatalog({this.fetch = _fetch});
  static final shared = ShoppingCatalog();
  final Future<ShoppingList?> Function(ShoppingStore) fetch;
  final _pending = <ShoppingStore, Future<ShoppingList?>>{};
  final _cache = <ShoppingStore, ({DateTime at, ShoppingList? list})>{};

  Future<ShoppingList?> load(ShoppingStore store, {bool refresh = false}) {
    final active = _pending[store];
    if (active != null) return active;
    final cached = _cache[store];
    if (!refresh &&
        cached != null &&
        DateTime.now().difference(cached.at) < const Duration(minutes: 5)) {
      return Future.value(cached.list);
    }
    final request = fetch(store)
        .then((list) {
          _cache[store] = (at: DateTime.now(), list: list);
          return list;
        })
        .whenComplete(() {
          _pending.remove(store);
        });
    _pending[store] = request;
    return request;
  }

  static Future<ShoppingList?> _fetch(ShoppingStore store) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 6);
    try {
      return await store.load(client).timeout(const Duration(seconds: 15));
    } on IOException {
      return null;
    } on TimeoutException {
      return null;
    } on FormatException {
      return null;
    } finally {
      client.close(force: true);
    }
  }
}
