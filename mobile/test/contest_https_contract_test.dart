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
    'paired app reviews a local file through the Mac service without uploading it',
    () async {
      final service = await Process.start(python, ['test/https_fixture.py']);
      final output = StreamIterator(
        service.stdout.transform(utf8.decoder).transform(const LineSplitter()),
      );
      final errors = service.stderr.transform(utf8.decoder).join();
      addTearDown(() async {
        await service.stdin.close();
        expect(await service.exitCode, 0, reason: await errors);
        await output.cancel();
      });
      expect(await output.moveNext(), true);
      final meta = jsonDecode(output.current) as Json;
      await HttpOverrides.runWithHttpOverrides(() async {
        final desk = Desk(PobiApi(), TestVault());
        await desk.start();
        expect(
          await desk.pair(
            'https://127.0.0.1:${meta['port']}',
            meta['code'],
            '공모전 시험',
          ),
          true,
        );
        final files = await desk.daconEntry('files');
        expect(files['files'], isEmpty);
        final inbox = Directory(files['inbox_path'] as String);
        final temp = await Directory.systemTemp.resolveSymbolicLinks();
        expect(await inbox.resolveSymbolicLinks(), startsWith('$temp/'));
        await File('${inbox.path}/final.csv').writeAsString('id,answer\n1,1\n');
        final fileList = await desk.daconEntry('files');
        expect(fileList['files'].single['name'], 'final.csv');
        final review = await desk.daconEntry('prepare', {
          'contest_id': '236111',
          'team': '시험',
          'kind': 'file',
          'filename': 'final.csv',
        });
        expect(review['state'], 'prepared');
        await expectLater(
          desk.daconEntry('submit', {
            'id': review['id'],
            'sha256': review['sha256'],
            'approved': false,
          }),
          throwsA(isA<Problem>()),
        );
        final rows = await desk.daconEntry('history');
        expect(rows['submissions'].single['state'], 'prepared');
        expect((await desk.creativeEntry('list'))['entries'], isEmpty);
      }, FixtureTrust(meta['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Python fixture environment required',
  );
}
