import 'dart:math' as math;

import 'package:flutter/material.dart';

class GoogleGIcon extends StatelessWidget {
  const GoogleGIcon({super.key, this.size = 22});

  final double size;

  @override
  Widget build(BuildContext context) => SizedBox.square(
    dimension: size,
    child: CustomPaint(painter: _GoogleGIconPainter()),
  );
}

class _GoogleGIconPainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final radius = size.shortestSide * 0.36;
    final stroke = size.shortestSide * 0.18;
    final bounds = Rect.fromCircle(center: center, radius: radius);

    void arc(Color color, double start, double sweep) {
      canvas.drawArc(
        bounds,
        start,
        sweep,
        false,
        Paint()
          ..color = color
          ..style = PaintingStyle.stroke
          ..strokeWidth = stroke
          ..strokeCap = StrokeCap.round
          ..isAntiAlias = true,
      );
    }

    arc(const Color(0xFFEA4335), -3 * math.pi / 4, math.pi / 2);
    arc(const Color(0xFFFBBC05), 3 * math.pi / 4, math.pi / 2);
    arc(const Color(0xFF34A853), math.pi / 4, math.pi / 2);
    arc(const Color(0xFF4285F4), -math.pi / 4, math.pi / 2);

    canvas.drawLine(
      center,
      Offset(center.dx + radius + stroke * 0.48, center.dy),
      Paint()
        ..color = const Color(0xFF4285F4)
        ..strokeWidth = stroke
        ..strokeCap = StrokeCap.butt
        ..isAntiAlias = true,
    );
  }

  @override
  bool shouldRepaint(covariant _GoogleGIconPainter oldDelegate) => false;
}
