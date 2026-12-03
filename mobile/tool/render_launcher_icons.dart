import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/design.dart';

// From mobile/: flutter test tool/render_launcher_icons.dart
void main() {
  testWidgets('render platform launcher icons from the in-app mark', (
    tester,
  ) async {
    await tester.pumpWidget(const Center(child: Mark()));
    final painter = tester
        .widget<CustomPaint>(
          find.descendant(
            of: find.byType(Mark),
            matching: find.byType(CustomPaint),
          ),
        )
        .painter!;
    await tester.runAsync(() async {
      final recorder = ui.PictureRecorder();
      const size = Size.square(1024);
      final canvas = Canvas(recorder)..drawColor(brandBlue, BlendMode.src);
      painter.paint(canvas, size);
      final picture = recorder.endRecording();
      final image = await picture.toImage(1024, 1024);
      final bytes = (await image.toByteData(format: ui.ImageByteFormat.png))!;
      picture.dispose();
      image.dispose();

      const icons = 'ios/Runner/Assets.xcassets/AppIcon.appiconset';
      final manifest = jsonDecode(
        await File('$icons/Contents.json').readAsString(),
      );
      final targets = <String, int>{};
      for (final entry in manifest['images']) {
        final points = double.parse(entry['size'].split('x').first);
        final scale = int.parse(entry['scale'].split('x').first);
        targets['$icons/${entry['filename']}'] = (points * scale).round();
      }
      const densities = {
        'mdpi': 48,
        'hdpi': 72,
        'xhdpi': 96,
        'xxhdpi': 144,
        'xxxhdpi': 192,
      };
      for (final entry in densities.entries) {
        targets['android/app/src/main/res/mipmap-${entry.key}/ic_launcher.png'] =
            entry.value;
      }

      final temp = await Directory.systemTemp.createTemp('pobi-mark-');
      try {
        final master = File('${temp.path}/mark.png');
        await master.writeAsBytes(
          bytes.buffer.asUint8List(bytes.offsetInBytes, bytes.lengthInBytes),
        );
        for (final entry in targets.entries) {
          final result = await Process.run('magick', [
            master.path,
            '-resize',
            '${entry.value}x${entry.value}',
            '-strip',
            '-define',
            'png:exclude-chunks=date,time',
            'PNG24:${entry.key}',
          ]);
          expect(result.exitCode, 0, reason: result.stderr.toString());
        }
      } finally {
        await temp.delete(recursive: true);
      }
    });
  });
}
