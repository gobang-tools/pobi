import 'package:flutter/material.dart';

const ink = Color(0xff161e2e);
const dim = Color(0xff5b6475);
const brandBlue = Color(0xff2557d6);
const blueHighlight = Color(0xff93b4ff);
const blueTint = Color(0xffeef4ff);
const paper = Color(0xfffcfbf7);
const line = Color(0xffeae5da);

ThemeData pobiTheme({String? font}) {
  final scheme = ColorScheme.fromSeed(seedColor: brandBlue).copyWith(
    primary: brandBlue,
    onPrimary: Colors.white,
    primaryContainer: blueTint,
    onPrimaryContainer: const Color(0xff17349e),
    surface: paper,
    onSurface: ink,
    outline: line,
  );
  return ThemeData(
    fontFamily: font,
    colorScheme: scheme,
    useMaterial3: true,
    scaffoldBackgroundColor: paper,
    dividerTheme: const DividerThemeData(color: line, thickness: 1, space: 1),
    chipTheme: ChipThemeData(
      backgroundColor: Colors.white,
      selectedColor: blueTint,
      side: const BorderSide(color: line),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
      showCheckmark: true,
      checkmarkColor: brandBlue,
      labelStyle: TextStyle(
        color: ink,
        fontFamily: font,
        fontWeight: FontWeight.w600,
      ),
    ),
    bottomSheetTheme: const BottomSheetThemeData(backgroundColor: Colors.white),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Colors.white,
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(8),
        borderSide: const BorderSide(color: line),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(8),
        borderSide: const BorderSide(color: line),
      ),
      contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 15),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: const Size(60, 48),
        textStyle: TextStyle(
          fontFamily: font,
          fontSize: 15,
          fontWeight: FontWeight.w700,
        ),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
      ),
    ),
    navigationBarTheme: NavigationBarThemeData(
      height: 70,
      backgroundColor: Colors.white,
      indicatorColor: blueTint,
      labelTextStyle: WidgetStateProperty.all(
        const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
      ),
    ),
  );
}

enum MarkVariant { primary, briefing }

class Mark extends StatelessWidget {
  const Mark({
    super.key,
    this.size = 34,
    this.light = false,
    this.variant = MarkVariant.primary,
    this.fullBleed = false,
  });
  const Mark.briefing({
    super.key,
    this.size = 44,
    this.light = false,
    this.fullBleed = false,
  }) : variant = MarkVariant.briefing;

  final double size;
  final bool light;
  final MarkVariant variant;
  final bool fullBleed;
  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: SizedBox.square(
      dimension: size,
      child: CustomPaint(painter: _MarkPainter(light, variant, fullBleed)),
    ),
  );
}

class _MarkPainter extends CustomPainter {
  _MarkPainter(this.light, this.variant, this.fullBleed);
  final bool light;
  final MarkVariant variant;
  final bool fullBleed;

  @override
  void paint(Canvas c, Size s) {
    final isBriefing = variant == MarkVariant.briefing;
    c.save();
    c.scale(s.width / 256.0, s.height / 256.0);
    const fullRect = Rect.fromLTWH(0, 0, 256, 256);
    if (!fullBleed) {
      c.clipRRect(
        RRect.fromRectAndRadius(fullRect, const Radius.circular(58)),
      );
    }

    // Background gradient (#07-01 Buttercream 3D Clay vs #07-08 Morning Briefing)
    final bgColors = isBriefing
        ? const [Color(0xFFFFF7ED), Color(0xFFFED7AA)]
        : const [Color(0xFFFFFBEB), Color(0xFFFDE68A)];
    final bgPaint = Paint()
      ..isAntiAlias = true
      ..shader = LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: bgColors,
      ).createShader(fullRect);
    c.drawRect(fullRect, bgPaint);

    if (!isBriefing) {
      c.drawCircle(
        const Offset(128, 132),
        94,
        Paint()
          ..isAntiAlias = true
          ..color = const Color(0x1A2557D6),
      );
    }

    // Polar bear 3D clay head
    final cx = isBriefing ? 120.0 : 128.0;
    final cy = isBriefing ? 120.0 : 132.0;
    final headScale = isBriefing ? 0.90 : 1.0;

    final furShader = const RadialGradient(
      center: Alignment(-0.20, -0.44),
      radius: 0.90,
      colors: [
        Color(0xFFFFFFFF),
        Color(0xFFF8FAFC),
        Color(0xFFE2E8F0),
        Color(0xFFCBD5E1),
      ],
      stops: [0.0, 0.58, 0.86, 1.0],
    ).createShader(const Rect.fromLTWH(-76, -76, 152, 152));
    final furPaint = Paint()
      ..isAntiAlias = true
      ..shader = furShader;

    final earShader = const RadialGradient(
      center: Alignment(0.0, -0.20),
      radius: 0.70,
      colors: [Color(0xFFFFE4E6), Color(0xFFFDA4AF)],
    ).createShader(const Rect.fromLTWH(-14, -14, 28, 28));
    final earPaint = Paint()
      ..isAntiAlias = true
      ..shader = earShader;

    c.save();
    c.translate(cx, cy);
    c.scale(headScale);

    // Soft ambient shadow
    c.drawOval(
      Rect.fromCenter(center: const Offset(0, 8), width: 142, height: 126),
      Paint()
        ..isAntiAlias = true
        ..color = const Color(0x240F172A)
        ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 7),
    );

    // Ears
    for (final ex in const [-55.0, 55.0]) {
      c.drawCircle(Offset(ex, -55), 24, furPaint);
      c.save();
      c.translate(ex, -55);
      c.drawCircle(Offset.zero, 12.5, earPaint);
      c.restore();
    }

    // Head base + rim highlight
    c.drawOval(
      Rect.fromCenter(center: Offset.zero, width: 140, height: 124),
      furPaint,
    );
    c.drawOval(
      Rect.fromCenter(center: const Offset(-8, -38), width: 68, height: 22),
      Paint()
        ..isAntiAlias = true
        ..color = const Color(0x8CFFFFFF),
    );

    // Cheek blush
    final blushPaint = Paint()
      ..isAntiAlias = true
      ..color = const Color(0xA6FDA4AF);
    c.drawOval(
      Rect.fromCenter(center: const Offset(-43, 14), width: 24, height: 14),
      blushPaint,
    );
    c.drawOval(
      Rect.fromCenter(center: const Offset(43, 14), width: 24, height: 14),
      blushPaint,
    );

    // Eyes
    final eyePaint = Paint()
      ..isAntiAlias = true
      ..color = const Color(0xFF0F172A);
    final glintPaint = Paint()
      ..isAntiAlias = true
      ..color = Colors.white;
    c.drawCircle(const Offset(-30, -8), 8.2, eyePaint);
    c.drawCircle(const Offset(-32.5, -11), 2.8, glintPaint);
    c.drawCircle(const Offset(30, -8), 8.2, eyePaint);
    c.drawCircle(const Offset(27.5, -11), 2.8, glintPaint);

    // Snout, nose & smile
    c.drawOval(
      Rect.fromCenter(center: const Offset(0, 14), width: 46, height: 32),
      Paint()
        ..isAntiAlias = true
        ..shader = const RadialGradient(
          center: Alignment(-0.1, -0.4),
          radius: 0.85,
          colors: [Color(0xFFFFFFFF), Color(0xFFE2E8F0)],
        ).createShader(
          Rect.fromCenter(center: const Offset(0, 14), width: 46, height: 32),
        ),
    );
    c.drawOval(
      Rect.fromCenter(center: const Offset(0, 8), width: 19, height: 13),
      Paint()
        ..isAntiAlias = true
        ..color = const Color(0xFF1E293B),
    );
    c.drawOval(
      Rect.fromCenter(center: const Offset(-2.5, 6.2), width: 6.4, height: 3.2),
      Paint()
        ..isAntiAlias = true
        ..color = const Color(0xA6FFFFFF),
    );
    c.drawPath(
      Path()
        ..moveTo(-7, 19)
        ..quadraticBezierTo(0, 25, 7, 19),
      Paint()
        ..isAntiAlias = true
        ..style = PaintingStyle.stroke
        ..strokeWidth = 3.2
        ..strokeCap = StrokeCap.round
        ..color = const Color(0xFF334155),
    );

    // Smart round glasses
    final lensColors = isBriefing
        ? const [Color(0x42F97316), Color(0x14F97316)]
        : const [Color(0x4238BDF8), Color(0x1438BDF8)];
    for (final lx in const [-31.0, 31.0]) {
      c.drawCircle(
        Offset(lx, -8),
        24,
        Paint()
          ..isAntiAlias = true
          ..shader = LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: lensColors,
          ).createShader(Rect.fromCircle(center: Offset(lx, -8), radius: 24)),
      );
    }
    final framePaint = Paint()
      ..isAntiAlias = true
      ..style = PaintingStyle.stroke
      ..strokeWidth = isBriefing ? 7.0 : 7.2
      ..strokeCap = StrokeCap.round
      ..color = const Color(0xFF1E3A8A);
    c.drawCircle(const Offset(-31, -8), 24, framePaint);
    c.drawCircle(const Offset(31, -8), 24, framePaint);
    c.drawPath(
      Path()
        ..moveTo(-7, -10)
        ..quadraticBezierTo(0, -16, 7, -10),
      framePaint,
    );
    final hingePaint = Paint()
      ..isAntiAlias = true
      ..color = isBriefing ? const Color(0xFFF97316) : const Color(0xFFFBBF24);
    c.drawRRect(
      RRect.fromRectAndRadius(
        const Rect.fromLTWH(-61, -11, 8, 6),
        const Radius.circular(3),
      ),
      hingePaint,
    );
    c.drawRRect(
      RRect.fromRectAndRadius(
        const Rect.fromLTWH(53, -11, 8, 6),
        const Radius.circular(3),
      ),
      hingePaint,
    );
    final lensGlint = Paint()
      ..isAntiAlias = true
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3.2
      ..strokeCap = StrokeCap.round
      ..color = const Color(0xD1FFFFFF);
    c.drawLine(const Offset(-44, -18), const Offset(-35, -24), lensGlint);
    c.drawLine(const Offset(18, -18), const Offset(27, -24), lensGlint);
    c.restore();

    if (isBriefing) {
      // #07-08 Morning Briefing cobalt P. mug + steam wisps + furry paw
      final mugPaint = Paint()
        ..isAntiAlias = true
        ..color = brandBlue;
      final cupPath = Path()
        ..moveTo(160, 162)
        ..lineTo(204, 162)
        ..lineTo(200, 202)
        ..cubicTo(199, 212, 192, 216, 182, 216)
        ..cubicTo(172, 216, 165, 212, 164, 202)
        ..close();
      c.drawPath(cupPath, mugPaint);
      c.drawPath(
        Path()
          ..moveTo(203, 172)
          ..cubicTo(216, 172, 216, 196, 202, 196),
        Paint()
          ..isAntiAlias = true
          ..style = PaintingStyle.stroke
          ..strokeWidth = 6.0
          ..strokeCap = StrokeCap.round
          ..color = brandBlue,
      );
      // Rising steam
      final steamPaint = Paint()
        ..isAntiAlias = true
        ..style = PaintingStyle.stroke
        ..strokeWidth = 3.5
        ..strokeCap = StrokeCap.round
        ..color = Colors.white;
      c.drawPath(
        Path()
          ..moveTo(174, 150)
          ..quadraticBezierTo(170, 140, 176, 132),
        steamPaint,
      );
      c.drawPath(
        Path()
          ..moveTo(188, 150)
          ..quadraticBezierTo(184, 138, 190, 130),
        steamPaint,
      );
      // Vector white "P." emblem centered on cup (font-independent)
      final pPaint = Paint()
        ..isAntiAlias = true
        ..color = Colors.white;
      c.drawRRect(
        RRect.fromRectAndRadius(
          const Rect.fromLTWH(174.5, 180, 3.8, 16),
          const Radius.circular(1.9),
        ),
        pPaint,
      );
      final pBowl = Path()
        ..moveTo(177, 180)
        ..lineTo(183, 180)
        ..cubicTo(188.5, 180, 188.5, 190, 183, 190)
        ..lineTo(177, 190)
        ..lineTo(177, 187)
        ..lineTo(182.2, 187)
        ..cubicTo(185, 187, 185, 183, 182.2, 183)
        ..lineTo(177, 183)
        ..close();
      c.drawPath(pBowl, pPaint);
      c.drawCircle(const Offset(189, 194.2), 2.1, pPaint);
      // Holding paw
      c.save();
      c.translate(156, 186);
      c.drawCircle(Offset.zero, 12, furPaint);
      c.restore();
    } else {
      // #07-01 4-point cobalt star sparkle
      final star = Path()
        ..moveTo(194.0, 49.0)
        ..lineTo(198.5, 57.5)
        ..lineTo(207.0, 62.0)
        ..lineTo(198.5, 66.5)
        ..lineTo(194.0, 75.0)
        ..lineTo(189.5, 66.5)
        ..lineTo(181.0, 62.0)
        ..lineTo(189.5, 57.5)
        ..close();
      c.drawPath(
        star,
        Paint()
          ..isAntiAlias = true
          ..color = brandBlue,
      );
    }

    // Soft glass gloss + crisp squircle rim
    c.drawRect(
      fullRect,
      Paint()
        ..isAntiAlias = true
        ..shader = const LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [Color(0x4DFFFFFF), Color(0x05FFFFFF), Color(0x14000000)],
          stops: [0.0, 0.32, 1.0],
        ).createShader(fullRect),
    );
    if (!fullBleed) {
      c.drawRRect(
        RRect.fromRectAndRadius(
          const Rect.fromLTWH(1.5, 1.5, 253, 253),
          const Radius.circular(56.5),
        ),
        Paint()
          ..isAntiAlias = true
          ..style = PaintingStyle.stroke
          ..strokeWidth = 3.0
          ..color = light ? const Color(0x66ACB7FF) : const Color(0x38FFFFFF),
      );
    }
    c.restore();
  }

  @override
  bool shouldRepaint(_MarkPainter old) =>
      old.light != light || old.variant != variant || old.fullBleed != fullBleed;
}

/// An instruction or result spoken by Pobi alongside a tool's controls.
class AssistantPrompt extends StatelessWidget {
  const AssistantPrompt(this.message, {super.key});
  final String message;

  @override
  Widget build(BuildContext context) => Semantics(
    container: true,
    label: '포비',
    child: Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Mark(size: 28),
          const SizedBox(width: 8),
          Flexible(
            child: DecoratedBox(
              decoration: const BoxDecoration(
                color: blueTint,
                borderRadius: BorderRadius.only(
                  topRight: Radius.circular(16),
                  bottomLeft: Radius.circular(16),
                  bottomRight: Radius.circular(16),
                ),
              ),
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 14,
                  vertical: 10,
                ),
                child: Text(
                  message,
                  style: const TextStyle(color: ink, height: 1.5),
                ),
              ),
            ),
          ),
        ],
      ),
    ),
  );
}

class Heading extends StatelessWidget {
  const Heading(this.text, {super.key, this.trailing});
  final String text;
  final Widget? trailing;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 24, bottom: 12),
    child: Row(
      children: [
        Expanded(
          child: Text(
            text,
            style: const TextStyle(
              fontSize: 19,
              fontWeight: FontWeight.w700,
              letterSpacing: -.6,
            ),
          ),
        ),
        ?trailing,
      ],
    ),
  );
}

class SheetBox extends StatelessWidget {
  const SheetBox({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(16),
  });
  final Widget child;
  final EdgeInsetsGeometry padding;
  @override
  Widget build(BuildContext context) => Container(
    width: double.infinity,
    padding: padding,
    decoration: BoxDecoration(
      color: Colors.white,
      border: Border.all(color: line),
      borderRadius: BorderRadius.circular(10),
    ),
    child: child,
  );
}

class Note extends StatelessWidget {
  const Note(this.message, {super.key, this.attention = false});
  final String message;
  final bool attention;
  @override
  Widget build(BuildContext context) => Container(
    margin: const EdgeInsets.only(bottom: 14),
    padding: const EdgeInsets.all(13),
    decoration: BoxDecoration(
      color: attention ? const Color(0xffffeed4) : blueTint,
      borderRadius: BorderRadius.circular(12),
    ),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(Icons.info_outline_rounded, size: 19, color: ink),
        const SizedBox(width: 10),
        Expanded(
          child: Text(message, style: const TextStyle(color: ink, height: 1.4)),
        ),
      ],
    ),
  );
}

String moment(String? iso) {
  final d = iso == null ? null : DateTime.tryParse(iso)?.toLocal();
  if (d == null) return '아직 확인 전';
  return '${d.year}.${d.month.toString().padLeft(2, '0')}.${d.day.toString().padLeft(2, '0')}  ${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';
}

IconData targetIcon(String kind) => switch (kind) {
  'web_rail' => Icons.train_outlined,
  'web_place' => Icons.language_rounded,
  'android_place' => Icons.phone_android_rounded,
  'ios_place' => Icons.phone_iphone_rounded,
  'android_shop' || 'ios_shop' => Icons.shopping_bag_outlined,
  'mock_order' => Icons.receipt_long_outlined,
  _ => Icons.devices_outlined,
};

Future<bool> launchOrNotify(
  BuildContext context,
  Future<bool> Function() launch,
  String unavailableMessage,
) async {
  final ok = await launch();
  if (!ok && context.mounted) {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(unavailableMessage)),
    );
  }
  return ok;
}

class TextPromptDialog extends StatefulWidget {
  const TextPromptDialog({
    super.key,
    required this.title,
    required this.confirmLabel,
    this.initialValue = '',
    this.hintText = '',
    this.maxLength,
    this.keyboardType,
    this.validator,
  });

  final String title;
  final String confirmLabel;
  final String initialValue;
  final String hintText;
  final int? maxLength;
  final TextInputType? keyboardType;
  final String? Function(String raw)? validator;

  @override
  State<TextPromptDialog> createState() => _TextPromptDialogState();
}

class _TextPromptDialogState extends State<TextPromptDialog> {
  late final TextEditingController _ctrl = TextEditingController(
    text: widget.initialValue,
  );

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(widget.title),
    content: TextField(
      controller: _ctrl,
      autofocus: true,
      maxLength: widget.maxLength,
      keyboardType: widget.keyboardType,
      decoration: InputDecoration(
        hintText: widget.hintText,
        counterText: widget.maxLength != null ? '' : null,
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('취소'),
      ),
      FilledButton(
        onPressed: () {
          final v = widget.validator != null
              ? widget.validator!(_ctrl.text)
              : (_ctrl.text.trim().isEmpty ? null : _ctrl.text.trim());
          Navigator.pop(context, v);
        },
        child: Text(widget.confirmLabel),
      ),
    ],
  );
}
