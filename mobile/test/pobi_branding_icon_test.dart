import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/mini_apps_page.dart';
import 'package:pobi_mobile/pobi_chat.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _BrandingApi extends FakeApi {
  _BrandingApi(super.memory);

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/briefing/today') {
      return {
        'date': '2026-12-04',
        'enabled': true,
        'dismissed': false,
        'watches': {'watching': 1, 'ready_for_approval': 0, 'attention_needed': 0},
        'urgent_ready': const <Json>[],
        'conflicts': const <Json>[],
        'lines': const ['단골 버스: 2026-12-04(금요일) 18:00 강릉→서울'],
      };
    }
    if (path == '/v1/mini-apps') {
      return {
        'apps': const <Json>[],
        'templates': const <Json>[],
        'count': 0,
        'max_apps': 32,
        'pinned_limit': 2,
      };
    }
    if (path == '/v1/memory/prefs') {
      return {
        'prefs': {'assistant_tone': 'polite', 'assistant_name': '포비'},
      };
    }
    if (path == '/v1/chat/status' ||
        path == '/v1/chat/gemini/status' ||
        path == '/v1/chat/openclaw/status') {
      return {'connected': false};
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

Future<int> _countNonTransparentPixels(
  WidgetTester tester,
  Widget child,
) async {
  final boundaryKey = GlobalKey();
  await tester.pumpWidget(
    MaterialApp(
      home: Center(
        child: RepaintBoundary(key: boundaryKey, child: child),
      ),
    ),
  );
  await tester.pump();
  int nonZero = 0;
  await tester.runAsync(() async {
    final boundary =
        boundaryKey.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final img = await boundary.toImage(pixelRatio: 2.0);
    final data = (await img.toByteData(format: ui.ImageByteFormat.rawRgba))!;
    final bytes = data.buffer.asUint8List();
    for (var i = 3; i < bytes.length; i += 4) {
      if (bytes[i] > 0) nonZero++;
    }
    img.dispose();
  });
  return nonZero;
}

(int width, int height, int colorType) _readPngHeader(File file) {
  final bytes = file.readAsBytesSync();
  expect(bytes.length, greaterThan(26), reason: file.path);
  expect(bytes.sublist(0, 8), [137, 80, 78, 71, 13, 10, 26, 10]);
  final w = (bytes[16] << 24) | (bytes[17] << 16) | (bytes[18] << 8) | bytes[19];
  final h = (bytes[20] << 24) | (bytes[21] << 16) | (bytes[22] << 8) | bytes[23];
  final colorType = bytes[25];
  return (w, h, colorType);
}

void main() {
  testWidgets('Pobi #07-01 primary Mark and #07-08 briefing Mark render pixels', (
    tester,
  ) async {
    final primaryPx = await _countNonTransparentPixels(
      tester,
      const Mark(size: 28),
    );
    expect(primaryPx, greaterThan(500));

    final briefingPx = await _countNonTransparentPixels(
      tester,
      const Mark.briefing(size: 44),
    );
    expect(briefingPx, greaterThan(1000));
  });

  testWidgets('PobiChatPage displays #07-08 briefing and empty mascots', (
    tester,
  ) async {
    final memory = Memory();
    final api = _BrandingApi(memory);
    final desk = Desk(api, memory);
    expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), isTrue);
    final font = await screenFont(tester);

    await tester.pumpWidget(
      MaterialApp(
        theme: pobiTheme(font: font),
        home: PobiChatPage(
          desk: desk,
          onReview: (_, _) async {},
          onPortfolio: () async {},
        ),
      ),
    );
    await tester.pumpAndSettle();

    final emptyMascot = tester.widget<Mark>(
      find.byKey(const ValueKey('chat-empty-mascot')),
    );
    expect(emptyMascot.variant, MarkVariant.briefing);

    final briefingMascot = tester.widget<Mark>(
      find.byKey(const ValueKey('briefing-mascot-mark')),
    );
    expect(briefingMascot.variant, MarkVariant.briefing);
  });

  testWidgets('MiniAppsVaultPage displays #07-08 mascot in header and empty vault', (
    tester,
  ) async {
    final memory = Memory();
    final api = _BrandingApi(memory);
    final desk = Desk(api, memory);
    expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), isTrue);
    final font = await screenFont(tester);

    await tester.pumpWidget(
      MaterialApp(
        theme: pobiTheme(font: font),
        home: MiniAppsVaultPage(desk: desk),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('miniapps-briefing-mascot')), findsOneWidget);
    expect(find.byKey(const ValueKey('miniapps-empty-mascot')), findsOneWidget);
  });

  test('All iOS AppIcon (opaque RGB) and Android mipmap launcher PNGs match expected dimensions', () {
    const iosDir = 'ios/Runner/Assets.xcassets/AppIcon.appiconset';
    final manifest =
        jsonDecode(File('$iosDir/Contents.json').readAsStringSync()) as Map<String, dynamic>;
    final images = (manifest['images'] as List).cast<Map<String, dynamic>>();
    expect(images.map((e) => e['filename']).toSet().length, 15);
    for (final entry in images) {
      final pts = double.parse('${entry['size']}'.split('x').first);
      final scale = int.parse('${entry['scale']}'.split('x').first);
      final expectedPx = (pts * scale).round();
      final hdr = _readPngHeader(File('$iosDir/${entry['filename']}'));
      expect(hdr.$1, expectedPx, reason: '${entry['filename']} width');
      expect(hdr.$2, expectedPx, reason: '${entry['filename']} height');
      expect(hdr.$3, 2, reason: '${entry['filename']} must be 24-bit opaque RGB');
    }

    const densities = {
      'mdpi': 48,
      'hdpi': 72,
      'xhdpi': 96,
      'xxhdpi': 144,
      'xxxhdpi': 192,
    };
    for (final entry in densities.entries) {
      final hdr = _readPngHeader(
        File('android/app/src/main/res/mipmap-${entry.key}/ic_launcher.png'),
      );
      expect(hdr.$1, entry.value, reason: 'mipmap-${entry.key} width');
      expect(hdr.$2, entry.value, reason: 'mipmap-${entry.key} height');
    }
  });
}
