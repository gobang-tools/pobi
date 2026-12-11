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
    Future<List<int>> rasterize({required bool fullBleed}) async {
      await tester.pumpWidget(Center(child: Mark(fullBleed: fullBleed)));
      final painter = tester
          .widget<CustomPaint>(
            find.descendant(
              of: find.byType(Mark),
              matching: find.byType(CustomPaint),
            ),
          )
          .painter!;
      final recorder = ui.PictureRecorder();
      const size = Size.square(1024);
      final canvas = Canvas(recorder);
      painter.paint(canvas, size);
      final picture = recorder.endRecording();
      final image = await picture.toImage(1024, 1024);
      final bytes = (await image.toByteData(format: ui.ImageByteFormat.png))!;
      picture.dispose();
      image.dispose();
      return bytes.buffer.asUint8List(bytes.offsetInBytes, bytes.lengthInBytes);
    }

    await tester.runAsync(() async {
      final iosMasterBytes = await rasterize(fullBleed: true);
      final androidMasterBytes = await rasterize(fullBleed: false);

      const icons = 'ios/Runner/Assets.xcassets/AppIcon.appiconset';
      final manifest = jsonDecode(
        await File('$icons/Contents.json').readAsString(),
      );
      final iosTargets = <String, int>{};
      for (final entry in manifest['images']) {
        final points = double.parse(entry['size'].split('x').first);
        final scale = int.parse(entry['scale'].split('x').first);
        iosTargets['$icons/${entry['filename']}'] = (points * scale).round();
      }
      const densities = {
        'mdpi': 48,
        'hdpi': 72,
        'xhdpi': 96,
        'xxhdpi': 144,
        'xxxhdpi': 192,
      };

      final temp = await Directory.systemTemp.createTemp('pobi-mark-');
      try {
        final iosMaster = File('${temp.path}/ios_mark.png');
        final androidMaster = File('${temp.path}/android_mark.png');
        await iosMaster.writeAsBytes(iosMasterBytes);
        await androidMaster.writeAsBytes(androidMasterBytes);

        for (final entry in iosTargets.entries) {
          final result = await Process.run('magick', [
            iosMaster.path,
            '-filter',
            'Lanczos',
            '-resize',
            '${entry.value}x${entry.value}',
            '-alpha',
            'off',
            '-strip',
            '-define',
            'png:exclude-chunks=date,time',
            'PNG24:${entry.key}',
          ]);
          expect(result.exitCode, 0, reason: result.stderr.toString());
        }
        for (final entry in densities.entries) {
          final outPath =
              'android/app/src/main/res/mipmap-${entry.key}/ic_launcher.png';
          final result = await Process.run('magick', [
            androidMaster.path,
            '-filter',
            'Lanczos',
            '-resize',
            '${entry.value}x${entry.value}',
            '-strip',
            '-define',
            'png:exclude-chunks=date,time',
            'PNG32:$outPath',
          ]);
          expect(result.exitCode, 0, reason: result.stderr.toString());
        }
      } finally {
        await temp.delete(recursive: true);
      }
    });
  });
}
