import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/shop_comparison.dart';

import 'https_service_test.dart' show FixtureTrust, TestVault;

void main() {
  final python =
      Platform.environment['POBI_TEST_PYTHON'] ?? '../.venv/bin/python';
  test(
    'HTTPS pair reaches both workers and preserves one result on lock or cancellation',
    () async {
      final server = await Process.start(python, [
        'test/https_fixture.py',
        '--comparison',
      ]);
      final lines = StreamIterator(
        server.stdout.transform(utf8.decoder).transform(const LineSplitter()),
      );
      final errors = server.stderr.transform(utf8.decoder).join();
      addTearDown(() async {
        await server.stdin.close();
        expect(await server.exitCode, 0, reason: await errors);
        await lines.cancel();
      });
      expect(await lines.moveNext(), true);
      final header = jsonDecode(lines.current) as Json;
      await HttpOverrides.runWithHttpOverrides(() async {
        final desk = Desk(PobiApi(), TestVault());
        await desk.start();
        expect(
          await desk.pair(
            "https://127.0.0.1:${header['port']}",
            header['code'],
            '가격 시험',
          ),
          true,
        );
        for (final mode in ['full', 'locked', 'cancelled']) {
          final key = Desk.key();
          final pair = await desk.createShopComparison(key);
          expect(await desk.createShopComparison(key), pair);
          if (mode == 'cancelled') {
            expect(await desk.loadTask(pair.toss), true);
            expect(await desk.action(desk.byId(pair.toss)!, 'cancel'), true);
          }
          server.stdin.writeln(mode);
          await server.stdin.flush();
          expect(await lines.moveNext(), true);
          expect(lines.current, 'ready');
          for (final id in [pair.coupang, pair.toss]) {
            expect(await desk.loadTask(id), true);
          }
          final coupang = desk.byId(pair.coupang), toss = desk.byId(pair.toss);
          expect(coupang!.state, 'succeeded');
          expect(toss!.state, switch (mode) {
            'locked' => 'needs_user',
            'cancelled' => 'cancelled',
            _ => 'succeeded',
          });
          final answer = compareShopTasks('세제', coupang, toss);
          expect(answer, contains('8,900원'));
          expect(answer, isNot(contains('다른 상품')));
          if (mode == 'full') {
            expect(answer, contains('쿠팡이 1,000원 낮아요'));
            expect(answer, contains('9,900원'));
          } else {
            expect(answer, contains('비교 보류'));
            expect(answer, isNot(contains('9,900원')));
          }
        }
      }, FixtureTrust(header['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Python fixture environment required',
  );
}
