// From mobile/ on the Mac, opt in to one public product search and a PNG:
// POBI_CAPTURE_LIVE_WEB=1 flutter test --dart-define=SCREEN_FONT=/System/Library/Fonts/AppleSDGothicNeo.ttc test/live_web_search_screen_test.dart
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/product_search_chat.dart';
import 'package:pobi_mobile/shop_comparison.dart';

import 'widget_test.dart' show FakeApi, Memory, paired, screenFont, screenshot;

const _term = '삼다수 2L';
const _phoneNote = '검증 환경에서 실물 휴대폰을 연결하거나 쇼핑 앱을 실행하지 않았어요.';

class _ReplayApi extends FakeApi {
  _ReplayApi(super.memory, this.web);
  final Json web;

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/product-searches/web') {
      expect(method, 'POST');
      expect(body, {'query': _term});
      return web;
    }
    if (path == '/v1/product-searches') throw const Problem(_phoneNote);
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  testWidgets(
    'display a fresh public search in the production product card',
    (t) async {
      final result = await t.runAsync(
        () => Process.run(
          Platform.environment['POBI_TEST_PYTHON'] ?? '../.venv/bin/python',
          [
            '-c',
            'import json,sys; from product_web import search_web; print(json.dumps(search_web(sys.argv[1])))',
            _term,
          ],
          workingDirectory: '../server',
        ),
      );
      expect(result!.exitCode, 0, reason: result.stderr.toString());
      final web = jsonDecode(result.stdout as String) as Json;
      expect(web['source'], '텐바이텐');
      expect(web['status'], 'ok');
      final rows = (web['items'] as List).cast<Json>();
      expect(rows, isNotEmpty);
      final searchedAt = DateTime.parse(web['searched_at']);
      expect(
        DateTime.now().toUtc().difference(searchedAt).inSeconds,
        inInclusiveRange(0, 60),
      );

      final memory = Memory();
      final desk = await paired(memory, _ReplayApi(memory, web));
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(410, 860);
      addTearDown(t.view.resetPhysicalSize);
      addTearDown(t.view.resetDevicePixelRatio);
      final font = await screenFont(t);
      await t.pumpWidget(
        MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: pobiTheme(font: font),
          home: Scaffold(
            body: SingleChildScrollView(
              child: RepaintBoundary(
                key: const ValueKey('screen'),
                child: Material(
                  color: Colors.white,
                  child: Padding(
                    padding: const EdgeInsets.all(20),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Text(
                          '포비 · Flutter 검증 화면',
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.bold,
                            color: ink,
                          ),
                        ),
                        const SizedBox(height: 6),
                        const Text(
                          '맥에서 방금 조회한 공개 웹 응답을 재생했습니다. 실물 휴대폰 미연결 · 쇼핑 앱 미실행.',
                        ),
                        const Divider(height: 28),
                        ProductSearchCard(desk: desk, suggestion: _term),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      );
      await t.tap(find.text('검색어 보내기'));
      await t.pumpAndSettle();

      expect(find.text('“$_term” 검색 결과'), findsOneWidget);
      for (final row in rows) {
        expect(
          find.text("${row['name']} · ${formatWon(row['price'])}원"),
          findsWidgets,
        );
      }
      expect(find.text('앱 검색 접수를 확인하지 못했어요.'), findsOneWidget);
      expect(find.text('상품 원문 열기'), findsNWidgets(rows.length));
      await screenshot(t, 'live-web');
    },
    skip: Platform.environment['POBI_CAPTURE_LIVE_WEB'] != '1',
  );
}
