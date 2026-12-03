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
    'paired app asks about a table then approves one request through the Mac',
    () async {
      final service = await Process.start(python, [
        'test/https_fixture.py',
        '--dining',
      ]);
      final lines = StreamIterator(
        service.stdout.transform(utf8.decoder).transform(const LineSplitter()),
      );
      final errors = service.stderr.transform(utf8.decoder).join();
      addTearDown(() async {
        await service.stdin.close();
        expect(await service.exitCode, 0, reason: await errors);
        await lines.cancel();
      });
      expect(await lines.moveNext(), isTrue);
      final info = jsonDecode(lines.current) as Json;
      await HttpOverrides.runWithHttpOverrides(() async {
        final desk = Desk(PobiApi(), TestVault());
        await desk.start();
        expect(
          await desk.pair(
            'https://127.0.0.1:${info['port']}',
            info['code'],
            '식당 예약 시험',
          ),
          isTrue,
        );
        final found = await desk.diningEntry('search', {'query': '시험식당'});
        final inquiry = {
          'place_id': found['places'].single['place_id'],
          'party': 2,
          'approved': true,
          'request_id': Desk.key(),
        };
        final row = await desk.diningEntry('inquire', inquiry);
        expect(row['state'], 'available');
        final kst = DateTime.now()
            .toUtc()
            .add(const Duration(hours: 9, minutes: 3))
            .toIso8601String();
        final offer = await desk.diningEntry('prepare', {
          'id': row['id'],
          'date': kst.substring(0, 10),
          'time': kst.substring(11, 16),
        });
        final approval = {
          'id': row['id'],
          'offer_token': offer['offer_token'],
          'guest_phone': '01000000000',
          'approved': false,
        };
        await expectLater(
          desk.diningEntry('submit', approval),
          throwsA(isA<Problem>()),
        );
        approval['approved'] = true;
        final sent = await desk.diningEntry('submit', approval);
        expect(sent['receipt_id'], 'fixtureReceipt');
        final refreshed = await desk.diningEntry('status', {'id': row['id']});
        expect(refreshed['state'], 'confirmed');
        final history = await desk.diningEntry('history', {});
        expect(history['reservations'].single['state'], 'confirmed');
        expect(jsonEncode(history), isNot(contains('01000000000')));
      }, FixtureTrust(info['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Python fixture environment required',
  );
}
