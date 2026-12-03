import 'package:flutter/material.dart';

const ink = Color(0xff171b2c);
const dim = Color(0xff5e6576);
const brandBlue = Color(0xff2557d6);
const blueHighlight = Color(0xffacb7ff);
const blueTint = Color(0xffebedfb);
const paper = Color(0xfff4f5fa);
const line = Color(0xffe1e3eb);

ThemeData pobiTheme({String? font}) {
  final scheme = ColorScheme.fromSeed(seedColor: brandBlue).copyWith(
    primary: brandBlue,
    onPrimary: Colors.white,
    primaryContainer: blueTint,
    onPrimaryContainer: const Color(0xff232e73),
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

class Mark extends StatelessWidget {
  const Mark({super.key, this.size = 34, this.light = false});
  final double size;
  final bool light;
  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: SizedBox.square(
      dimension: size,
      child: CustomPaint(painter: _MarkPainter(light)),
    ),
  );
}

class _MarkPainter extends CustomPainter {
  _MarkPainter(this.light);
  final bool light;
  @override
  void paint(Canvas c, Size s) {
    c.scale(s.width / 40, s.height / 40);
    final p = Paint()..isAntiAlias = true;
    p.color = light ? blueHighlight : brandBlue;
    c.drawRRect(
      RRect.fromRectAndRadius(
        const Rect.fromLTWH(0, 0, 40, 40),
        const Radius.circular(12),
      ),
      p,
    );
    p.color = light ? ink : Colors.white;
    c.drawRRect(
      RRect.fromRectAndRadius(
        const Rect.fromLTWH(10, 12, 6, 18),
        const Radius.circular(3),
      ),
      p,
    );
    final bowl = Path()
      ..moveTo(14, 12)
      ..lineTo(22, 12)
      ..cubicTo(30, 12, 30, 23, 21, 23)
      ..lineTo(14, 23)
      ..lineTo(14, 19)
      ..lineTo(20.5, 19)
      ..cubicTo(24.5, 19, 24.5, 16, 20.5, 16)
      ..lineTo(14, 16)
      ..close();
    c.drawPath(bowl, p);
    c.drawRRect(
      RRect.fromRectAndRadius(
        const Rect.fromLTWH(24.5, 25.0, 6.0, 5.0),
        const Radius.circular(2.5),
      ),
      p,
    );
  }

  @override
  bool shouldRepaint(_MarkPainter old) => old.light != light;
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
