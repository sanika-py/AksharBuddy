/// Visual-Region-to-OCR-Word matching (Phase 3 Stage O).
///
/// Uses word-centre containment and intersection-over-word-area (NOT raw IoU,
/// which penalizes small words inside large paragraph regions). Guarantees
/// 1-to-1 primary word ownership and preserves residual unassigned words.
library;

import 'dart:math' as math;

import '../../models/layout/layout_models.dart';
import '../detection/layout_detector.dart';

class RegionWordMatchResult {
  final Map<String, List<LayoutWord>> assignedByRegion;
  final List<LayoutWord> residualWords;
  const RegionWordMatchResult({
    required this.assignedByRegion,
    required this.residualWords,
  });
}

class RegionWordMatcher {
  /// Reverses letterbox resize + padding back into canonical `[0, 1]` page
  /// coordinates.
  static LayoutBox reverseLetterbox(
    LayoutBox detBox, {
    required double inputSize,
    required double padX,
    required double padY,
    required double scale,
    required double origWidth,
    required double origHeight,
  }) {
    if (scale <= 0 || origWidth <= 0 || origHeight <= 0) {
      return const LayoutBox(0, 0, 0, 0);
    }
    final x0 = ((detBox.left * inputSize - padX) / scale) / origWidth;
    final y0 = ((detBox.top * inputSize - padY) / scale) / origHeight;
    final x1 = ((detBox.right * inputSize - padX) / scale) / origWidth;
    final y1 = ((detBox.bottom * inputSize - padY) / scale) / origHeight;
    return LayoutBox(
      x0.clamp(0.0, 1.0),
      y0.clamp(0.0, 1.0),
      x1.clamp(0.0, 1.0),
      y1.clamp(0.0, 1.0),
    );
  }

  /// Assigns each [LayoutWord] to at most ONE primary [VisualRegion] based on
  /// intersection-over-word-area + centre containment, leaving unmatched words
  /// in [residualWords] so zero words are ever dropped.
  static RegionWordMatchResult match({
    required List<LayoutWord> words,
    required List<VisualRegion> regions,
    double minWordCoverage = 0.5,
  }) {
    final validRegions = regions.where((r) => r.isValid).toList();
    final assigned = <String, List<LayoutWord>>{
      for (final r in validRegions) r.id: <LayoutWord>[],
    };
    final residual = <LayoutWord>[];

    for (final w in words) {
      final wb = w.normalizedBox;
      final wArea = math.max(1e-9, wb.area);
      VisualRegion? bestRegion;
      var bestScore = 0.0;

      for (final r in validRegions) {
        final rb = r.normalizedBox;
        final inter = wb.horizontalOverlap(rb) * wb.verticalOverlap(rb);
        final coverage = inter / wArea;
        final centerInside =
            wb.cx >= rb.left &&
            wb.cx <= rb.right &&
            wb.cy >= rb.top &&
            wb.cy <= rb.bottom;
        if (coverage < minWordCoverage && !centerInside) continue;
        // Prefer tighter enclosing region when overlapping regions both contain
        // the word, breaking ties by coverage and detector confidence.
        final tightness = 1.0 / (1.0 + rb.area);
        final score = coverage * 0.6 + (centerInside ? 0.25 : 0.0) + tightness * 0.15;
        if (score > bestScore) {
          bestScore = score;
          bestRegion = r;
        }
      }

      if (bestRegion != null) {
        assigned[bestRegion.id]!.add(w);
      } else {
        residual.add(w);
      }
    }

    return RegionWordMatchResult(
      assignedByRegion: assigned,
      residualWords: residual,
    );
  }
}
