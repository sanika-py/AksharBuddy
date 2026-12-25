/// Uniform-grid spatial index and deterministic spatial neighbourhood graph.
///
/// Avoids unrestricted all-pairs O(N^2) comparisons on dense documents while
/// computing observable geometric relationships between nearby elements.
library;

import 'dart:math' as math;

import '../../models/layout/layout_models.dart';
import 'typography_estimator.dart';

class SpatialGraph {
  final List<LayoutEdge> edges;
  const SpatialGraph(this.edges);

  static SpatialGraph buildFromLines(
    List<LayoutLine> lines,
    TypographyStats stats, {
    int gridCols = 10,
    int gridRows = 16,
  }) {
    if (lines.length < 2) return const SpatialGraph([]);

    // Populate uniform spatial hash buckets.
    final buckets = <(int, int), List<int>>{};
    for (var i = 0; i < lines.length; i++) {
      final b = lines[i].normalizedBox;
      final c0 = (b.left * gridCols).floor().clamp(0, gridCols - 1);
      final c1 = (b.right * gridCols).floor().clamp(0, gridCols - 1);
      final r0 = (b.top * gridRows).floor().clamp(0, gridRows - 1);
      final r1 = (b.bottom * gridRows).floor().clamp(0, gridRows - 1);
      for (var r = r0; r <= r1; r++) {
        for (var c = c0; c <= c1; c++) {
          buckets.putIfAbsent((c, r), () => <int>[]).add(i);
        }
      }
    }

    final seenPairs = <(int, int)>{};
    final edges = <LayoutEdge>[];
    final medH = math.max(0.005, stats.medianWordHeight);

    for (var i = 0; i < lines.length; i++) {
      final a = lines[i];
      final ab = a.normalizedBox;
      final c0 = ((ab.left * gridCols).floor() - 1).clamp(0, gridCols - 1);
      final c1 = ((ab.right * gridCols).floor() + 1).clamp(0, gridCols - 1);
      final r0 = ((ab.top * gridRows).floor() - 1).clamp(0, gridRows - 1);
      final r1 = ((ab.bottom * gridRows).floor() + 1).clamp(0, gridRows - 1);

      final neighbors = <int>{};
      for (var r = r0; r <= r1; r++) {
        for (var c = c0; c <= c1; c++) {
          final bucket = buckets[(c, r)];
          if (bucket != null) neighbors.addAll(bucket);
        }
      }

      final sortedNeighbors = neighbors.toList()..sort();
      for (final j in sortedNeighbors) {
        if (j <= i) continue;
        if (!seenPairs.add((i, j))) continue;
        final b = lines[j];
        final bb = b.normalizedBox;
        final vOv = ab.verticalOverlap(bb);
        final hOv = ab.horizontalOverlap(bb);
        final minH = math.max(0.001, math.min(ab.height, bb.height));
        final minW = math.max(0.001, math.min(ab.width, bb.width));

        if (vOv / minH >= 0.45) {
          final leftNode = ab.left <= bb.left ? a : b;
          final rightNode = ab.left <= bb.left ? b : a;
          final hGap = rightNode.normalizedBox.left - leftNode.normalizedBox.right;
          if (hGap >= 0 && hGap <= medH * 3.0) {
            edges.add(
              LayoutEdge(
                fromId: leftNode.id,
                toId: rightNode.id,
                type: SpatialRelationType.sameLine,
                strength: (1.0 - (hGap / (medH * 3.0))).clamp(0.1, 1.0),
              ),
            );
          } else if (hGap > medH * 3.0) {
            edges.add(
              LayoutEdge(
                fromId: leftNode.id,
                toId: rightNode.id,
                type: SpatialRelationType.separatedByWhitespace,
                strength: 0.85,
              ),
            );
          }
        } else if (hOv / minW >= 0.25) {
          final topNode = ab.top <= bb.top ? a : b;
          final botNode = ab.top <= bb.top ? b : a;
          final vGap = botNode.normalizedBox.top - topNode.normalizedBox.bottom;
          if (vGap >= -medH * 0.2 && vGap <= medH * 2.5) {
            edges.add(
              LayoutEdge(
                fromId: topNode.id,
                toId: botNode.id,
                type: SpatialRelationType.above,
                strength: (1.0 - (math.max(0.0, vGap) / (medH * 2.5))).clamp(
                  0.1,
                  1.0,
                ),
              ),
            );
            final leftAligned =
                (topNode.normalizedBox.left - botNode.normalizedBox.left).abs() <=
                medH * 1.2;
            if (leftAligned) {
              edges.add(
                LayoutEdge(
                  fromId: topNode.id,
                  toId: botNode.id,
                  type: SpatialRelationType.sameColumn,
                  strength: 0.8,
                ),
              );
            }
          }
        }
      }
    }
    return SpatialGraph(edges);
  }
}
