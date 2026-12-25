/// Reconstructs spatially coherent text segments (`LayoutLine`) from normalized
/// words without ever merging across wide column gutters or table cell gaps.
library;

import 'dart:math' as math;

import '../../models/layout/layout_models.dart';
import 'layout_config.dart';
import 'typography_estimator.dart';

class LineGrouper {
  /// Groups [words] into horizontal segments that belong to the same physical
  /// line AND the same local column/cell. Deterministic regardless of input order.
  static List<LayoutLine> group(
    List<LayoutWord> words,
    TypographyStats stats, {
    LayoutConfig config = const LayoutConfig(),
  }) {
    if (words.isEmpty) return const [];

    // 1. Canonical sort by vertical centre then left edge (input-order invariant).
    final ordered = [...words]
      ..sort((a, b) {
        final yCmp = a.normalizedBox.cy.compareTo(b.normalizedBox.cy);
        if (yCmp != 0) return yCmp;
        final xCmp = a.normalizedBox.left.compareTo(b.normalizedBox.left);
        if (xCmp != 0) return xCmp;
        return a.id.compareTo(b.id);
      });

    // 2. Cluster words into horizontal bands using local word height.
    final bands = <List<LayoutWord>>[];
    final bandCy = <double>[];
    final bandH = <double>[];

    for (final w in ordered) {
      final wh = math.max(w.normalizedBox.height, stats.medianWordHeight * 0.5);
      var bestBand = -1;
      var bestDist = double.infinity;
      for (var i = 0; i < bands.length; i++) {
        final tol =
            math.max(bandH[i], wh) * config.sameLineVerticalTolerance;
        final dist = (w.normalizedBox.cy - bandCy[i]).abs();
        if (dist <= tol && dist < bestDist) {
          // Also check vertical overlap so stacked small lines don't merge.
          final refBox = bands[i].last.normalizedBox;
          final vOv = w.normalizedBox.verticalOverlap(refBox);
          final minH = math.min(w.normalizedBox.height, refBox.height);
          if (minH <= 0 || vOv / minH >= 0.30 || dist <= tol * 0.65) {
            bestDist = dist;
            bestBand = i;
          }
        }
      }
      if (bestBand >= 0) {
        bands[bestBand].add(w);
        bandCy[bestBand] =
            bands[bestBand]
                .map((x) => x.normalizedBox.cy)
                .reduce((a, b) => a + b) /
            bands[bestBand].length;
        bandH[bestBand] =
            bands[bestBand]
                .map((x) => x.normalizedBox.height)
                .reduce((a, b) => a + b) /
            bands[bestBand].length;
      } else {
        bands.add([w]);
        bandCy.add(w.normalizedBox.cy);
        bandH.add(wh);
      }
    }

    // 3. Within each band, sort left-to-right and split on wide horizontal gaps
    //    so multi-column lines and table cells stay cleanly separated.
    final lines = <LayoutLine>[];
    var seq = 0;
    for (final band in bands) {
      band.sort((a, b) {
        final xCmp = a.normalizedBox.left.compareTo(b.normalizedBox.left);
        if (xCmp != 0) return xCmp;
        return a.id.compareTo(b.id);
      });

      final segments = <List<LayoutWord>>[
        [band.first],
      ];
      for (var i = 1; i < band.length; i++) {
        final prev = segments.last.last;
        final curr = band[i];
        final localH = math.max(
          stats.medianWordHeight * 0.7,
          (prev.normalizedBox.height + curr.normalizedBox.height) / 2.0,
        );
        final gap = curr.normalizedBox.left - prev.normalizedBox.right;
        final sameSourceLine =
            prev.sourceLineId.isNotEmpty &&
            prev.sourceLineId == curr.sourceLineId;
        final maxGap = math.max(
          localH * config.maxInlineWordGapFactor,
          stats.medianWordGap * 3.2,
        );

        // Split on large whitespace gaps (or if words come from distinct
        // recognizer lines AND have a clear column/cell gap).
        final shouldSplit =
            gap > maxGap || (!sameSourceLine && gap > localH * 1.45);
        if (shouldSplit) {
          segments.add([curr]);
        } else {
          segments.last.add(curr);
        }
      }

      for (final seg in segments) {
        final normBox = LayoutBox.unionAll(seg.map((w) => w.normalizedBox));
        final pixBox = LayoutBox.unionAll(seg.map((w) => w.pixelBox));
        final confs = [
          for (final w in seg)
            if (w.confidence != null) w.confidence!,
        ];
        final avgConf = confs.isEmpty
            ? null
            : confs.reduce((a, b) => a + b) / confs.length;
        final text = _joinWords(seg);
        lines.add(
          LayoutLine(
            id: 'line_${seq++}',
            text: text,
            pixelBox: pixBox,
            normalizedBox: normBox,
            wordIds: [for (final w in seg) w.id],
            baselineY: normBox.bottom,
            confidence: avgConf,
            engine: seg.first.engine,
            sourceBlockId: seg.first.sourceBlockId,
          ),
        );
      }
    }

    lines.sort((a, b) {
      final yCmp = a.normalizedBox.top.compareTo(b.normalizedBox.top);
      if (yCmp != 0) return yCmp;
      return a.normalizedBox.left.compareTo(b.normalizedBox.left);
    });
    return lines;
  }

  static String _joinWords(List<LayoutWord> words) {
    if (words.isEmpty) return '';
    final buf = StringBuffer(words.first.text);
    for (var i = 1; i < words.length; i++) {
      final t = words[i].text;
      if (t.isEmpty) continue;
      buf.write(' ');
      buf.write(t);
    }
    return buf.toString();
  }
}
