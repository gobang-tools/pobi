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
    'Stage 4 TLS contract: custom sites, gate_status clear, focus, clear_cookies, briefing, and weekly routine',
    () async {
      final service = await Process.start(python, [
        'test/https_fixture.py',
        '--stage4',
      ]);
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
            'Stage4 TLS QA',
          ),
          true,
        );

        final briefing = await desk.briefingToday();
        expect(briefing['dismissed'], false);
        expect((briefing['lines'] as List), isNotEmpty);

        final dismissed = await desk.dismissBriefing();
        expect(dismissed['dismissed'], true);

        final cfg = await desk.updateBriefingConfig({'hour_kst': 9});
        expect(cfg['hour_kst'], 9);

        final savedPrefs = await desk.saveMemoryPrefs({
          'assistant_tone': 'friendly',
          'assistant_name': '알파',
          'session_ttl_days': 30,
        });
        expect((savedPrefs['prefs'] as Json)['assistant_name'], '알파');

        final added = await desk.webSession('sites_add', {
          'url': 'ohou.se',
          'label': '오늘의집',
        });
        final addedId = (added['site'] as Json)['id'] as String;
        expect(addedId, startsWith('custom_'));

        final opened = await desk.webSession('open', {'site': addedId});
        expect(opened['gate'], 'captcha');
        expect(opened['host'], 'ohou.se');

        final gs1 = await desk.webSession('gate_status');
        expect(gs1['gate'], 'captcha');

        final focused = await desk.webSession('focus', {});
        expect(focused['focused'], true);

        service.stdin.writeln('clear_gate');
        expect(await output.moveNext(), true);
        expect(output.current, 'cleared_gate');

        final gs2 = await desk.webSession('gate_status');
        expect(gs2['gate'], isNull);

        final obs = await desk.webSession('observe', {});
        expect(obs['gate'], isNull);

        final routine = await desk.watchAction('create', {
          'site': addedId,
          'schedule_kind': 'weekly',
          'weekday': '금요일',
          'run_hour_kst': 8,
          'run_minute_kst': 0,
        });
        expect(routine['schedule_kind'], 'weekly');

        final cleared = await desk.webSession('clear_cookies', {});
        expect(cleared['cleared'], true);

        final deleted = await desk.webSession('sites_delete', {'id': addedId});
        expect(deleted['deleted'], true);
      }, FixtureTrust(meta['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Python fixture environment required',
  );
}
