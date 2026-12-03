import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/grocery_repeat.dart';

import 'https_service_test.dart' show FixtureTrust, TestVault;

void main() {
  final python =
      Platform.environment['POBI_TEST_PYTHON'] ?? '../.venv/bin/python';
  test(
    'household quote, checkout and arrival survive a paired app restart',
    () async {
      final process = await Process.start(python, [
        'test/https_fixture.py',
        '--comparison',
      ]);
      final lines = StreamIterator(
        process.stdout.transform(utf8.decoder).transform(const LineSplitter()),
      );
      final errors = process.stderr.transform(utf8.decoder).join();
      addTearDown(() async {
        await process.stdin.close();
        expect(await process.exitCode, 0, reason: await errors);
        await lines.cancel();
      });
      expect(await lines.moveNext(), true);
      final meta = jsonDecode(lines.current) as Json;
      await HttpOverrides.runWithHttpOverrides(() async {
        final vault = TestVault();
        final desk = Desk(PobiApi(), vault);
        await desk.start();
        expect(
          await desk.pair(
            "https://127.0.0.1:${meta['port']}",
            meta['code'],
            '가족 장보기 시험',
          ),
          true,
        );
        final deadline = DateTime.now()
            .toUtc()
            .add(const Duration(hours: 7))
            .toIso8601String();
        final id = desk.groceryId();
        final plan = {
          'id': id,
          'title': '아침 장보기',
          'usual': 'coupang',
          'deadline': deadline,
          'items': [
            {'name': '우유', 'spec': '1L', 'quantity': 2},
            {'name': '계란', 'spec': '특란 10구', 'quantity': 1},
          ],
        };
        var record = await desk.grocerySave('create', plan);
        expect((await desk.grocerySave('create', plan))['id'], id);
        Future<void> quote(
          String store,
          int items,
          int coupon,
          bool dawn,
        ) async {
          record = await desk.grocerySave('quote', {
            'id': id,
            'version': record['version'],
            'store': store,
            'items_total': items,
            'coupon': coupon,
            'shipping': 0,
            'extra': 0,
            'matched': true,
            'minimum_met': true,
            'dawn': dawn,
            'eta': deadline,
          });
        }

        await quote('coupang', 32000, 0, true);
        await quote('kurly', 32000, 3000, true);
        await quote('naver', 27000, 0, false);
        expect(record['winners'], ['kurly']);
        expect(record['expected_saving'], 3000);
        final actual = {
          'id': id,
          'store': 'kurly',
          'paid': 28500,
          'points': 1000,
          'unplanned': false,
          'matched': true,
        };
        record = await desk.grocerySave('actual', {
          ...actual,
          'version': record['version'],
          'status': 'paid',
          'arrived_at': null,
        });
        expect(record['actual_saving'], isNull);
        record = await desk.grocerySave('actual', {
          ...actual,
          'version': record['version'],
          'status': 'delivered',
          'arrived_at': DateTime.now().toUtc().toIso8601String(),
        });
        expect(record['actual_saving'], 2500);
        expect(record['on_time'], true);
        expect(record['cash_difference'], 2500);
        final next = Desk(PobiApi(), vault);
        await next.start();
        final restored = (await next.groceryList())['baskets'] as List;
        expect(restored.single['actual_saving'], 2500);
        expect((await next.creatorDrafts(sample: false))['drafts'], isEmpty);
        // Re-use the saved purchase, including its quantities, without copying its quotes.
        final request = GroceryRepeatRequest.parse(
          '지난번 장보기 그대로 이번 쿠폰이랑 배송비까지 넣으면 어디가 얼마 싸?',
        )!;
        final previous = restored.cast<Json>().singleWhere(request.canRepeat);
        final repeatId = next.groceryId();
        var repeat = await next.grocerySave('create', {
          'id': repeatId,
          'title': previous['title'],
          'usual': previous['usual'],
          'deadline': deadline,
          'items': request.itemsFor(previous),
        });
        expect(repeat['items'], plan['items']);
        expect(repeat['quotes'], isEmpty);
        Future<void> currentQuote(
          String store,
          int coupon,
          int? shipping, {
          int? checkoutTotal,
        }) async {
          repeat = await next.grocerySave('quote', {
            'id': repeatId,
            'version': repeat['version'],
            'store': store,
            'items_total': 30000,
            'coupon': coupon,
            'shipping': shipping,
            if (checkoutTotal != null) 'checkout_total': checkoutTotal,
            'extra': 0,
            'matched': true,
            'minimum_met': true,
            'dawn': true,
            'eta': deadline,
            'checked_at': DateTime.now().toUtc().toIso8601String(),
          });
        }

        await currentQuote('coupang', 2000, 0);
        await currentQuote('kurly', 5000, 4000);
        await currentQuote('naver', 8000, null);
        expect(repeat['quotes']['coupang']['total'], 28000);
        expect(repeat['quotes']['kurly']['total'], 29000);
        expect(repeat['quotes']['naver']['eligible'], false);
        expect(repeat['winners'], ['coupang']);
        await currentQuote('kurly', 5000, 0);
        expect(repeat['winners'], ['kurly']);
        expect(repeat['expected_saving'], 3000);
        expect(repeat['actual_saving'], isNull);
        await currentQuote('kurly', 5000, 0, checkoutTotal: 25500);
        final reopened = Desk(PobiApi(), vault);
        await reopened.start();
        final saved = ((await reopened.groceryList())['baskets'] as List)
            .cast<Json>()
            .singleWhere((b) => b['id'] == repeatId);
        expect(saved['items'], previous['items']);
        expect(saved['winners'], ['coupang']);
        expect(saved['expected_saving'], isNull);
        final excluded = saved['quotes']['kurly'];
        expect(
          [
            excluded['total'],
            excluded['checkout_total'],
            excluded['checkout_delta'],
          ],
          [25000, 25500, 500],
        );
        expect(excluded['eligible'], false);
        record = await next.grocerySave('actual', {
          ...actual,
          'version': record['version'],
          'status': 'returned',
          'arrived_at': record['actual']['arrived_at'],
        });
        expect(record['actual_saving'], isNull);
        for (var i = 0; i < 12; i++) {
          await next.grocerySave('create', {...plan, 'id': next.groceryId()});
        }
        final all = (await next.groceryList())['baskets'] as List;
        expect(all.length, 14);
        expect(all.last['id'], id);
      }, FixtureTrust(meta['ca']));
    },
    skip: File(python).existsSync() ? false : '로컬 HTTPS Python 환경 필요',
  );
}
