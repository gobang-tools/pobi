import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/main.dart';
import 'widget_test.dart' show Memory, FakeApi, chooseTool;

void main() {
  testWidgets('future creator connector replaces the reserved account route', (
    tester,
  ) async {
    final memory = Memory();
    var opened = 0;
    await tester.pumpWidget(
      PobiApp(
        desk: Desk(FakeApi(memory), memory),
        creatorAccountBuilder: (_) {
          opened++;
          return const Scaffold(body: Text('연결 제공자 시험'));
        },
      ),
    );
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 4));
    expect(opened, 0);
    await chooseTool(tester, '콘텐츠 보관함');
    expect(find.text('연결 제공자 시험'), findsOneWidget);
  });
}
