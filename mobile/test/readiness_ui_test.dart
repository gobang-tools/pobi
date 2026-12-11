import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/main.dart';
import 'package:pobi_mobile/rail_booking.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _ReadinessApi extends FakeApi {
  _ReadinessApi(super.memory, {this.failReadiness = false});

  final bool failReadiness;

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/readiness') {
      if (failReadiness) throw const Problem('요청을 찾을 수 없습니다.', 404);
      return {
        'items': [
          {
            'id': 'gemini',
            'label': 'Gemini 구독 대화',
            'ready': true,
            'category': 'ready',
            'note': '연결됨 (Google AI Ultra)',
          },
          {
            'id': 'tago_rail',
            'label': '기차 시간표 (TAGO)',
            'ready': false,
            'category': 'needs_setup',
            'note': 'POBI_TAGO_SERVICE_KEY 설정 필요 (예매는 코레일 이동)',
          },
        ],
      };
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  testWidgets(
    'DevicesPage displays Mac service readiness items and clear rail subtitle',
    (t) async {
      final store = Memory();
      final api = _ReadinessApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code', '내 폰'), true);
      expect(await desk.loadDevices(), true);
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

      expect(find.text('맥 서비스 준비 상태'), findsOneWidget);
      expect(find.text('Gemini 구독 대화'), findsOneWidget);
      expect(find.text('연결됨 (Google AI Ultra)'), findsOneWidget);
      expect(find.text('기차 시간표 (TAGO)'), findsOneWidget);
      expect(find.byIcon(Icons.check_circle_outline), findsOneWidget);
      expect(find.byIcon(Icons.info_outline), findsOneWidget);

      await t.pumpWidget(
        MaterialApp(
          theme: ThemeData(fontFamily: font),
          home: Scaffold(body: RailBookingEntry(desk: desk)),
        ),
      );
      expect(find.text('역·날짜·시간 선택 → 코레일+ 바로 열기'), findsOneWidget);
    },
  );

  testWidgets('Desk.loadDevices stays resilient when server returns 404 for readiness', (
    t,
  ) async {
    final store = Memory();
    final api = _ReadinessApi(store, failReadiness: true);
    final desk = Desk(api, store);
    expect(await desk.pair('https://mac.local:18875', 'code', '내 폰'), true);
    expect(await desk.loadDevices(), true);
    expect(desk.devices, hasLength(1));
    expect(desk.readiness, isEmpty);
  });
}
