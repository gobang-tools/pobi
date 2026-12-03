import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'https_service_test.dart' show FixtureTrust, TestVault;

void main() {
  final python =
      Platform.environment['POBI_TEST_PYTHON'] ?? '../.venv/bin/python';
  test(
    'Mac sample prices and owner history stay separate across app sessions',
    () async {
      final process = await Process.start(python, [
        'test/https_fixture.py',
        '--comparison',
      ]);
      final output = StreamIterator(
        process.stdout.transform(utf8.decoder).transform(const LineSplitter()),
      );
      final errors = process.stderr.transform(utf8.decoder).join();
      addTearDown(() async {
        await process.stdin.close();
        expect(await process.exitCode, 0, reason: await errors);
        await output.cancel();
      });
      expect(await output.moveNext(), true);
      final meta = jsonDecode(output.current) as Json;
      await HttpOverrides.runWithHttpOverrides(() async {
        final vault = TestVault();
        final desk = Desk(PobiApi(), vault);
        await desk.start();
        expect(
          await desk.pair(
            "https://127.0.0.1:${meta['port']}",
            meta['code'],
            '재구매 시험',
          ),
          true,
        );
        expect((await desk.repurchaseOverview())['items'], isEmpty);
        final sample = await desk.repurchaseOverview(sample: true);
        final item = (sample['items'] as List).singleWhere(
          (row) => row['count'] == 2,
        );
        final key = item['key'] as String;
        final report = await desk.repurchaseCompare(key, sample: true);
        expect(report['summary'], contains('500원'));
        final amounts = {
          for (final row in report['offers']) row['store']: row['total'],
        };
        expect(amounts, {'naver': 17500, 'coupang': 18000});
        final draft = report['creator_preview'] as Json;
        await desk.saveCreatorDraft(draft['id'], sample: true);
        expect((await desk.creatorDrafts(sample: false))['drafts'], isEmpty);
        await desk.repurchaseConfigure(
          key,
          'edit',
          name: '우리집 세제',
          quantity: 1,
          preferredStore: 'naver',
          budget: 17800,
          sample: true,
        );
        final next = Desk(PobiApi(), vault);
        expect(await next.start(), true);
        expect((await next.creatorDrafts(sample: true))['drafts'], [draft]);
        final rows =
            (await next.repurchaseOverview(sample: true))['items'] as List;
        final pinned = rows.singleWhere((row) => row['key'] == key);
        expect(
          [pinned['name'], pinned['budget'], pinned['state']],
          ['우리집 세제', 17800, 'pinned'],
        );
        expect((await next.repurchaseOverview())['items'], isEmpty);
      }, FixtureTrust(meta['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Python fixture environment required',
  );
}
