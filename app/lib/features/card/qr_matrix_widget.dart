import 'dart:convert';

import 'package:material_ui/material_ui.dart';

/// Pure-Flutter 2D QR-style visual matrix widget for rendering an offline SD-JWT payload.
///
/// Keeps zero external native/pub dependencies while drawing authentic 3-corner finder
/// patterns and a deterministic data grid derived from the signed SD-JWT bytes.
class QrMatrixWidget extends StatelessWidget {
  const QrMatrixWidget({
    super.key,
    required this.data,
    this.size = 180,
    this.foregroundColor = const Color(0xFF0F172A),
    this.backgroundColor = Colors.white,
  });

  final String data;
  final double size;
  final Color foregroundColor;
  final Color backgroundColor;

  @override
  Widget build(BuildContext context) {
    return Container(
      key: const Key('member-card-qr-widget'),
      width: size,
      height: size,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: backgroundColor,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: CustomPaint(
        painter: _QrMatrixPainter(
          data: data,
          foregroundColor: foregroundColor,
        ),
        size: Size.square(size - 20),
      ),
    );
  }
}

class _QrMatrixPainter extends CustomPainter {
  const _QrMatrixPainter({
    required this.data,
    required this.foregroundColor,
  });

  final String data;
  final Color foregroundColor;

  static const int _gridSize = 25;

  @override
  void paint(Canvas canvas, Size size) {
    final cell = size.width / _gridSize;
    final paint = Paint()..color = foregroundColor;
    final bytes = utf8.encode(data);

    void drawFinder(int ox, int oy) {
      for (var y = 0; y < 7; y++) {
        for (var x = 0; x < 7; x++) {
          final isBorder = x == 0 || y == 0 || x == 6 || y == 6;
          final isCenter = x >= 2 && x <= 4 && y >= 2 && y <= 4;
          if (isBorder || isCenter) {
            canvas.drawRect(
              Rect.fromLTWH((ox + x) * cell, (oy + y) * cell, cell, cell),
              paint,
            );
          }
        }
      }
    }

    drawFinder(0, 0);
    drawFinder(_gridSize - 7, 0);
    drawFinder(0, _gridSize - 7);

    var bitCursor = 0;
    for (var y = 0; y < _gridSize; y++) {
      for (var x = 0; x < _gridSize; x++) {
        final inTopLeft = x < 8 && y < 8;
        final inTopRight = x >= _gridSize - 8 && y < 8;
        final inBottomLeft = x < 8 && y >= _gridSize - 8;
        if (inTopLeft || inTopRight || inBottomLeft) {
          continue;
        }
        final byteVal = bytes.isEmpty ? 0x5A : bytes[bitCursor % bytes.length];
        final mixed = (byteVal ^ ((x * 31 + y * 17 + bitCursor) & 0xFF)) & 1;
        bitCursor++;
        if (mixed == 1) {
          canvas.drawRect(
            Rect.fromLTWH(x * cell, y * cell, cell, cell),
            paint,
          );
        }
      }
    }
  }

  @override
  bool shouldRepaint(covariant _QrMatrixPainter oldDelegate) {
    return oldDelegate.data != data || oldDelegate.foregroundColor != foregroundColor;
  }
}
