import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/main.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _HandshakeFailApi extends FakeApi {
  _HandshakeFailApi(super.memory);

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/pair') {
      throw const HandshakeException('CERTIFICATE_VERIFY_FAILED');
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  test('describeNetworkError classifies Tailscale failures without leaking raw exception PII', () {
    expect(
      describeNetworkError(
        const HandshakeException('secret-010-1234-5678'),
        host: '100.64.0.10',
      ),
      allOf(
        contains('IP 주소 대신 Tailscale 도메인'),
        isNot(contains('010-1234-5678')),
      ),
    );
    expect(
      describeNetworkError(
        const HandshakeException('cert'),
        host: '100.64.0.10:18875',
      ),
      contains('IP 주소 대신 Tailscale 도메인'),
    );
    expect(
      describeNetworkError(
        const HandshakeException('expired'),
        host: 'pobi-host.tail00000.ts.net',
      ),
      contains('Tailscale 인증서를 갱신'),
    );
    expect(
      describeNetworkError(TimeoutException('timed out')),
      contains('휴대폰 Tailscale VPN'),
    );
    expect(
      describeNetworkError(
        const SocketException('Failed host lookup: 010-1234-5678'),
      ),
      allOf(
        contains('Tailscale 앱 VPN'),
        isNot(contains('010-1234-5678')),
      ),
    );
    expect(
      describeNetworkError(const SocketException('Connection refused')),
      contains('서버가 꺼져 있어요'),
    );
    expect(
      describeNetworkError(const SocketException('연락처 010-1234-5678')),
      allOf(
        equals('맥에 연결할 수 없어요. 사설망 연결과 서버 주소를 확인해 주세요.'),
        isNot(contains('010-1234-5678')),
      ),
    );
    expect(
      describeNetworkError(const HttpException('closed')),
      equals('맥에 연결할 수 없어요. 사설망 연결과 서버 주소를 확인해 주세요.'),
    );
  });

  testWidgets('PairPage explains Tailscale ts.net domain when HandshakeException occurs on raw IPv4', (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(430, 932);
    addTearDown(t.view.reset);

    final store = Memory();
    final desk = Desk(_HandshakeFailApi(store), store);
    await desk.start();
    final font = await screenFont(t);

    await t.pumpWidget(
      MaterialApp(
        theme: ThemeData(fontFamily: font),
        home: PairPage(desk: desk, chat: () {}),
      ),
    );
    await t.pumpAndSettle();

    await t.enterText(
      find.widgetWithText(TextField, '맥의 HTTPS 주소'),
      'https://100.64.0.10:18875',
    );
    await t.enterText(
      find.widgetWithText(TextField, '일회용 등록 코드'),
      'pair-code-1234',
    );
    final connectButton = find.byIcon(Icons.link);
    await t.ensureVisible(connectButton);
    await t.pumpAndSettle();
    await t.tap(connectButton);
    await t.pumpAndSettle();

    expect(desk.error, contains('IP 주소 대신 Tailscale 도메인'));
    await t.drag(find.byType(ListView), const Offset(0, 400));
    await t.pumpAndSettle();

    expect(
      find.textContaining('IP 주소 대신 Tailscale 도메인'),
      findsOneWidget,
    );
    expect(t.takeException(), isNull);
  });
}
