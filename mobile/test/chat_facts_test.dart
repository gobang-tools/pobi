import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/contest_feed.dart';
import 'package:pobi_mobile/shopping_rankings.dart';

import '../bin/chat_facts.dart';

String ref(String text) => sha256.convert(utf8.encode(text)).toString();

void main() {
  test('store facts preserve verified rankings and labelled awards order', () {
    final naver = shoppingFacts(ShoppingStore.naver, (
      items: [(rank: 3, name: '상품 A'), (rank: 11, name: '상품 B')],
      basisDate: '11.25.',
    ));
    expect((naver['items'] as List).last, {
      'rank': 11,
      'name': '상품 B',
      'ref': ref('상품 B'),
    });
    expect(naver['basisDate'], '11.25.');
    expect(naver['source'], ShoppingStore.naver.address);
    final coupang = shoppingFacts(ShoppingStore.coupang, (
      items: [(rank: null, name: '상품 A')],
      basisDate: null,
    ));
    expect((coupang['items'] as List).single, {
      'listingOrder': 1,
      'name': '상품 A',
      'ref': ref('상품 A'),
    });
    expect(coupang['basis'], contains('연속 수상'));
  });

  test(
    'orders ongoing events by the next deadline visible in the app and labels closed registration',
    () {
      final now = DateTime.utc(2030, 1, 10);
      AiContest event(
        String title, {
        int? signup,
        int? submit,
        bool archived = false,
      }) => AiContest(
        url: 'https://www.drivendata.org/competitions/1/sample/',
        title: title,
        summary: '',
        listedClosed: archived,
        registrationUtc: signup == null ? null : DateTime.utc(2030, 1, signup),
        submissionUtc: submit == null ? null : DateTime.utc(2030, 1, submit),
      );
      final result = contestFacts([
        event('unknown'),
        event('far', submit: 25),
        event('near', signup: 16),
        event('registered only', signup: 9, submit: 11),
        event('past', archived: true),
      ], now);
      final rows = result['items'] as List;
      expect(rows.map((row) => row['title']), [
        'registered only',
        'near',
        'far',
        'unknown',
      ]);
      expect(rows[1]['deadlines'], ['참가 접수 마감  2030.01.16 09:00 KST']);
      expect(rows.first['status'], contains('접수 마감'));
      expect(result['activeCount'], 4);
      expect(contestFacts([], now)['items'], isEmpty);
    },
  );

  test('hashes the full product name before display cleanup or truncation', () {
    final name = '원문  상품\n${'가' * 185}';
    final result = shoppingFacts(ShoppingStore.coupang, (
      items: [(name: name, rank: null)],
      basisDate: null,
    ));
    final row = (result['items'] as List).single;
    expect(row['name'], isNot(name));
    expect(row['ref'], ref(name));
  });

  test(
    'selection rechecks an active contest beyond the default first five',
    () {
      final entries = List.generate(
        8,
        (n) => AiContest(
          url: 'https://www.drivendata.org/competitions/${n + 1}/sample/',
          title: 'event $n',
          summary: '',
          listedClosed: n == 7,
        ),
      );
      final now = DateTime.utc(2030);
      expect((contestFacts(entries, now)['items'] as List).length, 5);
      final requested = {ref(entries[6].url), ref(entries[7].url)};
      final selected = contestFacts(entries, now, requested: requested);
      final row = (selected['items'] as List).single;
      expect(row['ref'], ref(entries[6].url));
      expect(row['source'], entries[6].url);
    },
  );
}
