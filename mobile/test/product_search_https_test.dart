import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';

import 'https_service_test.dart' show FixtureTrust, TestVault;

void main() {
  final python =
      Platform.environment['POBI_TEST_PYTHON'] ?? '../.venv/bin/python';
  final live = Platform.environment['POBI_TEST_LIVE_PRODUCT_WEB'] == '1';
  test(
    'Mac web results and both Android search tasks use real HTTPS routes',
    () async {
      final server = await Process.start(python, [
        'test/https_fixture.py',
        '--product-search',
        if (live) '--live-web',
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
            '웹앱 시험',
          ),
          true,
        );
        final query = live ? '마우스' : '무향 세제';
        for (final mode in ['full', 'locked']) {
          final key = Desk.key();
          final pair = await desk.createProductSearch(key, query);
          expect(await desk.createProductSearch(key, query), pair);
          // Leave the phone workers stopped while the separate web result arrives.
          if (!live || mode == 'full') {
            final web = await desk.searchProductWeb(query);
            expect(web['status'], 'ok', reason: '${web['source']}');
            final rows = (web['items'] as List).cast<Json>();
            expect(rows, isNotEmpty);
            expect(
              rows.first['url'],
              startsWith('https://www.10x10.co.kr/shopping/'),
            );
            expect(rows.first['price'], greaterThan(0));
            if (!live) expect(rows.first['price'], 9500);
          }
          expect(await desk.loadTask(pair.toss), true);
          expect(desk.byId(pair.toss)!.state, 'queued');
          server.stdin.writeln(mode);
          await server.stdin.flush();
          expect(await lines.moveNext(), true);
          expect(lines.current, 'ready');
          for (final entry in [
            ('coupang', pair.coupang),
            ('toss', pair.toss),
          ]) {
            expect(await desk.loadTask(entry.$2), true);
            final t = desk.byId(entry.$2)!;
            expect(t.data['product_query'], query);
            final steps = (t.data['search_progress'] as List).cast<Json>();
            if (mode == 'locked' && entry.$1 == 'toss') {
              expect(steps, isEmpty);
              expect(t.state, 'needs_user');
              expect(t.data['result'], isNull);
            } else {
              expect(t.state, 'succeeded', reason: '${t.data['detail']}');
              expect(steps.map((s) => s['stage']), [
                'foreground',
                'query_verified',
                'submitted',
                'results_read',
              ]);
              expect(steps.last['count'], 2);
              expect(t.data['result'], contains('상품 검색 · 집 안드로이드'));
            }
          }
        }
      }, FixtureTrust(header['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Python fixture environment required',
  );
}
