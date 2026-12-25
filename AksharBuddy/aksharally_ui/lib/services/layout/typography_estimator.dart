/// Robust adaptive typography and spacing statistics derived purely from
/// observed normalized OCR geometry (median, MAD, IQR, percentiles).
library;

import 'dart:math' as math;

import '../../models/layout/layout_models.dart';

class TypographyStats {
  final double medianWordHeight;
  final double madWordHeight;
  final double p75WordHeight;
  final double medianCharWidth;
  final double medianWordGap;
  final double medianLineGap;
  final double leftMargin;
  final double rightMargin;

  const TypographyStats({
    required this.medianWordHeight,
    required this.madWordHeight,
    required this.p75WordHeight,
    required this.medianCharWidth,
    required this.medianWordGap,
    required this.medianLineGap,
    required this.leftMargin,
    required this.rightMargin,
  });

  double get contentWidth => math.max(0.01, rightMargin - leftMargin);
  double get contentCenterX => (leftMargin + rightMargin) / 2.0;
}

class TypographyEstimator {
  static double percentile(List<double> sorted, double p) {
    if (sorted.isEmpty) return 0.0;
    if (sorted.length == 1) return sorted.first;
    final idx = (p.clamp(0.0, 1.0) * (sorted.length - 1));
    final lo = idx.floor();
    final hi = idx.ceil();
    if (lo == hi) return sorted[lo];
    final frac = idx - lo;
    return sorted[lo] * (1.0 - frac) + sorted[hi] * frac;
  }

  static double median(List<double> values, {double fallback = 0.02}) {
    if (values.isEmpty) return fallback;
    final s = [...values]..sort();
    return percentile(s, 0.5);
  }

  static TypographyStats estimate(List<LayoutWord> words) {
    if (words.isEmpty) {
      return const TypographyStats(
        medianWordHeight: 0.025,
        madWordHeight: 0.005,
        p75WordHeight: 0.03,
        medianCharWidth: 0.012,
        medianWordGap: 0.012,
        medianLineGap: 0.018,
        leftMargin: 0.05,
        rightMargin: 0.95,
      );
    }

    final heights = [
      for (final w in words)
        if (w.normalizedBox.height > 0) w.normalizedBox.height,
    ]..sort();
    final medH = heights.isEmpty ? 0.025 : percentile(heights, 0.5);
    final p75H = heights.isEmpty ? medH : percentile(heights, 0.75);
    final absDevs = [for (final h in heights) (h - medH).abs()]..sort();
    final madH = absDevs.isEmpty ? medH * 0.15 : percentile(absDevs, 0.5);

    final charWidths = <double>[];
    for (final w in words) {
      final len = w.text.runes.length;
      if (len > 0 && w.normalizedBox.width > 0) {
        charWidths.add(w.normalizedBox.width / len);
      }
    }
    final medCharW = median(charWidths, fallback: medH * 0.5);

    // Estimate inline horizontal word gaps and vertical line gaps locally.
    final wordGaps = <double>[];
    final lineGaps = <double>[];
    final byY = [...words]
      ..sort((a, b) => a.normalizedBox.cy.compareTo(b.normalizedBox.cy));

    for (var i = 0; i < byY.length - 1; i++) {
      final a = byY[i].normalizedBox;
      final b = byY[i + 1].normalizedBox;
      final dy = (b.cy - a.cy).abs();
      if (dy <= medH * 0.55) {
        final gap = math.max(b.left - a.right, a.left - b.right);
        if (gap > 0 && gap < medH * 3.0) wordGaps.add(gap);
      } else if (b.top > a.bottom) {
        final vgap = b.top - a.bottom;
        if (vgap > 0 && vgap < medH * 5.0) lineGaps.add(vgap);
      }
    }

    final lefts = [for (final w in words) w.normalizedBox.left]..sort();
    final rights = [for (final w in words) w.normalizedBox.right]..sort();

    return TypographyStats(
      medianWordHeight: medH,
      madWordHeight: madH,
      p75WordHeight: p75H,
      medianCharWidth: medCharW,
      medianWordGap: median(wordGaps, fallback: medCharW * 0.9),
      medianLineGap: median(lineGaps, fallback: medH * 0.6),
      leftMargin: percentile(lefts, 0.05),
      rightMargin: percentile(rights, 0.95),
    );
  }
}
