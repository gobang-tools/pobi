import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/main.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

const _forgetLabel = '이 휴대폰 연결 정보 지우기';

Future<Desk> _pairedThenUnreachable(Memory store, FakeApi api) async {
  final desk = Desk(api, store);
  expect(await desk.pair('https://old-mac.example.ts.net:18875', 'code', '내 폰'), true);
  api.offline = true;
  // The stored Mac is gone: loading devices fails with a transport error.
  expect(await desk.loadDevices(), false);
  return desk;
}

Future<void> _showDevices(WidgetTester t, Desk desk) async {
  final font = await screenFont(t);
  await t.pumpWidget(
    MaterialApp(
      theme: ThemeData(fontFamily: font),
      home: Scaffold(
        body: SingleChildScrollView(child: DevicesPage(desk: desk)),
      ),
    ),
  );
  await t.pumpAndSettle();
}

void main() {
  test('forgetThisPhone clears the stored session without calling the Mac', () async {
    final store = Memory();
    final api = FakeApi(store);
    final desk = await _pairedThenUnreachable(store, api);
    final callsBefore = api.requests.length;

    expect(await desk.forgetThisPhone(), true);

    expect(desk.paired, false);
    expect(store.content, isNull);
    expect(api.requests.length, callsBefore);
  });

  testWidgets(
    'DevicesPage lets the user forget this phone when the Mac cannot be reached',
    (t) async {
      final store = Memory();
      final api = FakeApi(store);
      final desk = await _pairedThenUnreachable(store, api);
      final callsBefore = api.requests.length;
      await _showDevices(t, desk);

      await t.tap(find.text(_forgetLabel));
      await t.pumpAndSettle();
      expect(find.text('이 휴대폰의 연결 정보를 지울까요?'), findsOneWidget);
      await t.tap(find.text('연결 정보 지우기'));
      await t.pumpAndSettle();

      expect(desk.paired, false);
      expect(store.content, isNull);
      expect(api.requests.length, callsBefore);
    },
  );

  testWidgets(
    'DevicesPage hides the local forget action while the Mac is reachable',
    (t) async {
      final store = Memory();
      final api = FakeApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.example.ts.net:18875', 'code', '내 폰'), true);
      expect(await desk.loadDevices(), true);
      await _showDevices(t, desk);

      expect(find.text(_forgetLabel), findsNothing);
      expect(find.byTooltip('이 기기 등록 해제'), findsOneWidget);
    },
  );
}
