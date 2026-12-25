/// Coordinate normalization, skew estimation, and round-trip geometry mapping.
///
/// Guarantees scale-invariant and translation-invariant canonical coordinates
/// in `[0, 1]` while preserving exact original pixel coordinates.
library;

import 'dart:math' as math;

import '../../models/layout/layout_models.dart';
import 'layout_config.dart';

class RawWordInput {
  final String id;
  final String text;
  final LayoutBox pixelBox;
  final List<List<double>> corners;
  final double? angle;
  final double? confidence;
  final String engine;
  final String sourceBlockId;
  final String sourceLineId;
  final int sourceSequence;
  final bool suspect;

  const RawWordInput({
    required this.id,
    required this.text,
    required this.pixelBox,
    this.corners = const [],
    this.angle,
    this.confidence,
    this.engine = 'google_mlkit',
    this.sourceBlockId = '',
    this.sourceLineId = '',
    this.sourceSequence = 0,
    this.suspect = false,
  });
}

class NormalizedPageGeometry {
  final int pageWidth;
  final int pageHeight;
  final double estimatedSkewDegrees;
  final List<LayoutWord> words;

  const NormalizedPageGeometry({
    required this.pageWidth,
    required this.pageHeight,
    required this.estimatedSkewDegrees,
    required this.words,
  });
}

class CoordinateNormalizer {
  /// Estimates page skew (clockwise degrees) from word angles or corner vectors
  /// using circular mean so angles near ±180° never average incorrectly.
  static double estimateSkewDegrees(List<RawWordInput> rawWords) {
    var sx = 0.0, sy = 0.0;
    for (final w in rawWords) {
      final a = w.angle;
      if (a != null && a.isFinite) {
        final rad = a * math.pi / 180.0;
        sx += math.cos(rad);
        sy += math.sin(rad);
      }
    }
    if (sx.abs() < 1e-9 && sy.abs() < 1e-9) {
      for (final w in rawWords) {
        if (w.corners.length < 4) continue;
        final dx = w.corners[1][0] - w.corners[0][0];
        final dy = w.corners[1][1] - w.corners[0][1];
        final len = math.sqrt(dx * dx + dy * dy);
        if (len < 1.0) continue;
        sx += dx / len;
        sy += dy / len;
      }
    }
    if (sx.abs() < 1e-9 && sy.abs() < 1e-9) return 0.0;
    return math.atan2(sy, sx) * 180.0 / math.pi;
  }

  /// Rotates a point `(x, y)` around `(originX, originY)` by `angleDegrees`.
  static (double, double) rotatePoint(
    double x,
    double y,
    double originX,
    double originY,
    double angleDegrees,
  ) {
    final rad = angleDegrees * math.pi / 180.0;
    final c = math.cos(rad);
    final s = math.sin(rad);
    final dx = x - originX;
    final dy = y - originY;
    return (originX + dx * c - dy * s, originY + dx * s + dy * c);
  }

  /// Maps a crop-local rectangle back into full-page coordinates.
  static LayoutBox mapCropToPage(
    LayoutBox cropBox, {
    required double cropOffsetX,
    required double cropOffsetY,
    double scaleFactor = 1.0,
  }) {
    final inv = scaleFactor <= 0 ? 1.0 : 1.0 / scaleFactor;
    return LayoutBox(
      cropOffsetX + cropBox.left * inv,
      cropOffsetY + cropBox.top * inv,
      cropOffsetX + cropBox.right * inv,
      cropOffsetY + cropBox.bottom * inv,
    );
  }

  /// Normalizes all raw words into deterministic canonical `[0, 1]` coordinates,
  /// applying conservative inverse deskew when `|skew| >= minDeskewAngleDegrees`.
  static NormalizedPageGeometry normalize({
    required List<RawWordInput> rawWords,
    int? imageWidth,
    int? imageHeight,
    LayoutConfig config = const LayoutConfig(),
  }) {
    final filtered = rawWords
        .where((w) => w.text.trim().isNotEmpty && w.pixelBox.isValid)
        .toList();
    if (filtered.isEmpty) {
      return NormalizedPageGeometry(
        pageWidth: imageWidth ?? 1,
        pageHeight: imageHeight ?? 1,
        estimatedSkewDegrees: 0.0,
        words: const [],
      );
    }

    // Derive page bounds if image dimensions were omitted.
    final contentBounds = LayoutBox.unionAll(filtered.map((w) => w.pixelBox));
    final pageW = (imageWidth != null && imageWidth > 0)
        ? imageWidth
        : math.max(1, contentBounds.right.ceil());
    final pageH = (imageHeight != null && imageHeight > 0)
        ? imageHeight
        : math.max(1, contentBounds.bottom.ceil());

    final skew = estimateSkewDegrees(filtered);
    final applyDeskew = skew.abs() >= config.minDeskewAngleDegrees;
    final originX = pageW / 2.0;
    final originY = pageH / 2.0;

    final deskewedBoxes = <LayoutBox>[];
    for (final w in filtered) {
      if (!applyDeskew) {
        deskewedBoxes.add(w.pixelBox);
      } else {
        final pts = w.corners.length >= 4
            ? w.corners
            : [
                [w.pixelBox.left, w.pixelBox.top],
                [w.pixelBox.right, w.pixelBox.top],
                [w.pixelBox.right, w.pixelBox.bottom],
                [w.pixelBox.left, w.pixelBox.bottom],
              ];
        var l = double.infinity, t = double.infinity;
        var r = -double.infinity, b = -double.infinity;
        for (final p in pts) {
          final (rx, ry) = rotatePoint(p[0], p[1], originX, originY, -skew);
          l = math.min(l, rx);
          r = math.max(r, rx);
          t = math.min(t, ry);
          b = math.max(b, ry);
        }
        deskewedBoxes.add(LayoutBox(l, t, r, b));
      }
    }

    // Normalize relative to actual page dimensions (or shifted bounds if
    // rotation moved coordinates slightly outside [0, pageW]).
    final rotatedUnion = LayoutBox.unionAll(deskewedBoxes);
    final minX = math.min(0.0, rotatedUnion.left);
    final minY = math.min(0.0, rotatedUnion.top);
    final spanX = math.max(pageW.toDouble(), rotatedUnion.right - minX);
    final spanY = math.max(pageH.toDouble(), rotatedUnion.bottom - minY);

    final words = <LayoutWord>[];
    for (var i = 0; i < filtered.length; i++) {
      final w = filtered[i];
      final db = deskewedBoxes[i];
      final norm = LayoutBox(
        ((db.left - minX) / spanX).clamp(0.0, 1.0),
        ((db.top - minY) / spanY).clamp(0.0, 1.0),
        ((db.right - minX) / spanX).clamp(0.0, 1.0),
        ((db.bottom - minY) / spanY).clamp(0.0, 1.0),
      );
      words.add(
        LayoutWord(
          id: w.id,
          text: w.text.trim(),
          originalText: w.text.trim(),
          pixelBox: w.pixelBox,
          normalizedBox: norm,
          corners: w.corners,
          angle: w.angle,
          confidence: w.confidence,
          engine: w.engine,
          sourceBlockId: w.sourceBlockId,
          sourceLineId: w.sourceLineId,
          sourceSequence: w.sourceSequence,
          suspect: w.suspect,
        ),
      );
    }

    // Deterministic geometry-based canonical sort (input-order invariant).
    words.sort((a, b) {
      final yCmp = a.normalizedBox.top.compareTo(b.normalizedBox.top);
      if (yCmp != 0) return yCmp;
      final xCmp = a.normalizedBox.left.compareTo(b.normalizedBox.left);
      if (xCmp != 0) return xCmp;
      final wCmp = a.normalizedBox.width.compareTo(b.normalizedBox.width);
      if (wCmp != 0) return wCmp;
      return a.text.compareTo(b.text);
    });

    return NormalizedPageGeometry(
      pageWidth: pageW,
      pageHeight: pageH,
      estimatedSkewDegrees: applyDeskew ? skew : 0.0,
      words: words,
    );
  }
}
