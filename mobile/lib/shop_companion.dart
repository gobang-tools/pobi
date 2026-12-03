import 'package:flutter/material.dart';

import 'design.dart';

/// A shop's visual summary. Only the verified prefix from the device fills
/// the four marks; the illustration is decorative for assistive technology.
class ShopCompanion extends StatelessWidget {
  const ShopCompanion({
    super.key,
    required this.shop,
    required this.isRabbit,
    required this.status,
    required this.stages,
    required this.paused,
    this.lastObservation,
    required this.onTap,
  });

  final String shop, status;
  final String? lastObservation;
  final int stages;
  final bool isRabbit, paused;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final color = isRabbit ? const Color(0xffe9edff) : const Color(0xffffeee2);
    final accent = isRabbit ? brandBlue : const Color(0xff8e4d38);
    final border = isRabbit ? const Color(0xffccd3f1) : const Color(0xffebcebd);
    return Semantics(
      button: true,
      label:
          '$shop, $status, ${lastObservation ?? ''} 4단계 중 $stages단계 확인. 실행 근거 보기',
      onTap: onTap,
      excludeSemantics: true,
      child: Material(
        color: color,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(20),
          side: BorderSide(color: border),
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 11),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        shop,
                        style: TextStyle(
                          color: accent,
                          fontSize: 15,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                    ),
                    Icon(Icons.chevron_right_rounded, color: accent, size: 18),
                  ],
                ),
                Center(
                  child: SizedBox(
                    width: 110,
                    height: 76,
                    child: CustomPaint(
                      painter: _CompanionPainter(
                        rabbit: isRabbit,
                        attentive: stages > 0,
                        finished: stages == 4 && !paused,
                      ),
                    ),
                  ),
                ),
                Text(
                  status,
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    fontSize: 14,
                    color: ink,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                if (lastObservation != null)
                  Text(
                    lastObservation!,
                    textAlign: TextAlign.center,
                    style: const TextStyle(fontSize: 12, color: dim),
                  ),
                const SizedBox(height: 6),
                Row(
                  children: [
                    for (int i = 0; i < 4; i++) ...[
                      if (i > 0) const SizedBox(width: 3),
                      Expanded(
                        child: Container(
                          height: 5,
                          decoration: BoxDecoration(
                            color: i < stages ? accent : Colors.white,
                            borderRadius: BorderRadius.circular(4),
                            border: Border.all(
                              color: i < stages ? accent : border,
                            ),
                          ),
                        ),
                      ),
                    ],
                    const SizedBox(width: 6),
                    Text(
                      '$stages/4',
                      style: TextStyle(
                        fontSize: 12,
                        color: accent,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _CompanionPainter extends CustomPainter {
  const _CompanionPainter({
    required this.rabbit,
    required this.attentive,
    required this.finished,
  });
  final bool rabbit, attentive, finished;

  @override
  void paint(Canvas c, Size size) {
    c.save();
    c.scale(size.width / 110, size.height / 76);
    final outline = rabbit ? const Color(0xff414566) : const Color(0xff654839);
    final fur = rabbit ? const Color(0xfffafaff) : const Color(0xffffca91);
    final trim = rabbit ? const Color(0xffa9b7f5) : const Color(0xffeaa575);
    const blush = Color(0xffffaba6);
    final pen = Paint()..isAntiAlias = true;
    void shape(Path path, Color fill, [double width = 1.8]) {
      pen
        ..style = PaintingStyle.fill
        ..color = fill;
      c.drawPath(path, pen);
      pen
        ..style = PaintingStyle.stroke
        ..strokeWidth = width
        ..strokeJoin = StrokeJoin.round
        ..color = outline;
      c.drawPath(path, pen);
    }

    void oval(
      double x,
      double y,
      double w,
      double h,
      Color fill, {
      bool edge = false,
    }) {
      final rect = Rect.fromCenter(center: Offset(x, y), width: w, height: h);
      if (edge) {
        shape(Path()..addOval(rect), fill);
      } else {
        c.drawOval(rect, Paint()..color = fill);
      }
    }

    void stroke(Path path, Color color, double width) {
      c.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..color = color
          ..strokeWidth = width
          ..strokeCap = StrokeCap.round
          ..strokeJoin = StrokeJoin.round,
      );
    }

    oval(
      54,
      68,
      79,
      8,
      rabbit ? const Color(0xffcdd4ee) : const Color(0xffe9cfb6),
    );
    // The round bear carries a parcel; the lop-eared rabbit carries a lens.
    if (rabbit) {
      shape(
        Path()
          ..moveTo(40, 32)
          ..cubicTo(25, 10, 34, 0, 40, 6)
          ..cubicTo(46, 11, 47, 25, 47, 29)
          ..close(),
        fur,
      );
      shape(
        Path()
          ..moveTo(54, 27)
          ..cubicTo(55, 9, 68, 2, 71, 8)
          ..cubicTo(75, 15, 64, 25, 61, 32)
          ..close(),
        fur,
      );
      stroke(
        Path()
          ..moveTo(39, 13)
          ..quadraticBezierTo(41, 18, 42, 23),
        blush,
        3,
      );
      stroke(
        Path()
          ..moveTo(66, 13)
          ..lineTo(61, 21),
        blush,
        3,
      );
    } else {
      oval(32, 28, 22, 21, fur, edge: true);
      oval(69, 25, 21, 21, fur, edge: true);
      oval(32, 28, 12, 11, trim);
      oval(69, 25, 11, 11, trim);
    }
    oval(40, 65, 19, 8, fur, edge: true);
    oval(64, 65, 19, 8, fur, edge: true);
    shape(
      Path()
        ..moveTo(23, 48)
        ..cubicTo(25, 30, 37, 21, 51, 21)
        ..cubicTo(70, 19, 79, 32, 79, 44)
        ..cubicTo(88, 64, 72, 66, 52, 66)
        ..cubicTo(30, 67, 17, 62, 23, 48)
        ..close(),
      fur,
    );
    oval(34, 49, 9, 4, blush);
    oval(61, 48, 8, 4, blush);
    for (final x in [39.0, 56.0]) {
      if (!attentive || finished) {
        final bend = finished ? -4.0 : 2.5;
        stroke(
          Path()
            ..moveTo(x - 2.5, 43)
            ..quadraticBezierTo(x, 43 + bend, x + 2.5, 43),
          outline,
          2,
        );
      } else {
        oval(x, 43, 3.6, 5.1, outline);
      }
    }
    stroke(
      Path()
        ..moveTo(45, 48)
        ..quadraticBezierTo(47.5, 51, 50, 47.5),
      outline,
      1.5,
    );
    if (rabbit) {
      stroke(
        Path()
          ..moveTo(76, 52)
          ..lineTo(83, 63),
        outline,
        5.5,
      );
      stroke(
        Path()
          ..moveTo(76, 52)
          ..lineTo(83, 63),
        trim,
        2.6,
      );
      oval(73, 46, 21, 21, trim, edge: true);
      oval(73, 46, 15, 15, const Color(0xffe0f3ff), edge: true);
      stroke(
        Path()
          ..moveTo(69, 44)
          ..quadraticBezierTo(70, 41, 73, 41),
        Colors.white,
        2,
      );
      oval(70, 58, 10, 7, fur, edge: true);
    } else {
      shape(
        Path()
          ..moveTo(60, 50)
          ..lineTo(76, 45)
          ..lineTo(89, 50)
          ..lineTo(88, 64)
          ..lineTo(73, 70)
          ..lineTo(60, 65)
          ..close(),
        const Color(0xffedac72),
      );
      stroke(
        Path()
          ..moveTo(60, 50)
          ..lineTo(73, 55)
          ..lineTo(89, 50),
        outline,
        1.4,
      );
      stroke(
        Path()
          ..moveTo(73, 55)
          ..lineTo(73, 69),
        outline,
        1.3,
      );
      stroke(
        Path()
          ..moveTo(69, 48)
          ..lineTo(81, 53)
          ..lineTo(81, 57),
        const Color(0xffffe7b8),
        3,
      );
      oval(60, 56, 12, 8, fur, edge: true);
    }
    if (finished) {
      shape(
        Path()
          ..moveTo(86, 18)
          ..quadraticBezierTo(87, 24, 92, 25)
          ..quadraticBezierTo(87, 26, 86, 32)
          ..quadraticBezierTo(85, 26, 80, 25)
          ..quadraticBezierTo(85, 23, 86, 18)
          ..close(),
        const Color(0xffffe398),
        1.2,
      );
    }
    c.restore();
  }

  @override
  bool shouldRepaint(_CompanionPainter old) =>
      rabbit != old.rabbit ||
      attentive != old.attentive ||
      finished != old.finished;
}
