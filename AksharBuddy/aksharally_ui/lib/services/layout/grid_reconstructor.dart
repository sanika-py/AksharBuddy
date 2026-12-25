/// Generalized, template-independent grid and table reconstruction.
///
/// Supports 2-row, 3-row, and N-row tables, borderless tables, unequal column
/// widths, multi-line cell text, and **empty cell preservation** without ever
/// shifting values left into empty columns.
library;

import 'dart:math' as math;

import '../../models/layout/layout_models.dart';
import 'layout_config.dart';
import 'typography_estimator.dart';

class GridReconstructor {
  /// Attempts to reconstruct a [LayoutTable] from [lines] in a candidate region.
  /// Returns `null` if the region lacks sufficient multi-row/multi-column grid
  /// evidence (e.g. plain prose, two-column articles, or independent signature
  /// blocks).
  static LayoutTable? tryReconstruct(
    List<LayoutLine> lines,
    TypographyStats stats, {
    LayoutConfig config = const LayoutConfig(),
  }) {
    if (lines.length < config.minGridRows * config.minGridCols) return null;

    final medH = math.max(0.005, stats.medianWordHeight);

    // 1. Group lines into visual rows by vertical centre proximity.
    final sorted = [...lines]
      ..sort((a, b) {
        final yCmp = a.normalizedBox.cy.compareTo(b.normalizedBox.cy);
        if (yCmp != 0) return yCmp;
        return a.normalizedBox.left.compareTo(b.normalizedBox.left);
      });

    final rows = <List<LayoutLine>>[];
    final rowCy = <double>[];
    for (final line in sorted) {
      if (rows.isNotEmpty &&
          (line.normalizedBox.cy - rowCy.last).abs() <= medH * 0.75) {
        rows.last.add(line);
        rowCy[rowCy.length - 1] =
            rows.last
                .map((l) => l.normalizedBox.cy)
                .reduce((a, b) => a + b) /
            rows.last.length;
      } else {
        rows.add([line]);
        rowCy.add(line.normalizedBox.cy);
      }
    }

    if (rows.length < config.minGridRows) return null;
    for (final r in rows) {
      r.sort((a, b) => a.normalizedBox.left.compareTo(b.normalizedBox.left));
    }

    // 2. Reject prose-like two-column articles: if every cell is a long
    //    sentence (> 6 words median) and there are only 2 columns, prefer
    //    column reading order rather than forcing a table.
    final multiCellRows = rows.where((r) => r.length >= 2).length;
    if (multiCellRows < config.minGridRows) return null;
    if (multiCellRows / rows.length < 0.6) return null;

    final allWordCounts = [
      for (final r in rows)
        for (final l in r) l.wordIds.length.toDouble(),
    ];
    final medCellWords = TypographyEstimator.median(allWordCounts, fallback: 2);
    final multiWordCells = allWordCounts.where((c) => c >= 4).length;
    final hasProsePunctuation = lines.any(
      (l) => RegExp(r'[.।,]$').hasMatch(l.text.trim()),
    );
    // Multi-column prose (2, 3, or N columns) has multi-word clause segments
    // with prose punctuation, whereas table cells are compact labels/values.
    if (medCellWords > 5.5 ||
        (medCellWords >= 3.5 &&
            (hasProsePunctuation ||
                multiWordCells / allWordCounts.length >= 0.70))) {
      return null;
    }

    // 3. Infer column anchors by clustering left edges across all lines.
    //    For 2-row tables, preserve header-supported column anchors even when
    //    the single data row has an empty cell.
    final anchors = _clusterColumnAnchors(
      lines,
      config.gridAnchorToleranceNorm,
      minSupport: rows.length == 2 ? 1 : 2,
    );
    if (anchors.length < config.minGridCols) return null;

    // Check column alignment consistency: accept either left-edge alignment
    // OR right-edge alignment (for right-aligned price/numeric columns).
    final rightAnchors = _clusterRightAnchors(
      lines,
      config.gridAnchorToleranceNorm,
    );
    var alignedCount = 0;
    for (final l in lines) {
      final nearestLeft = anchors
          .map((a) => (l.normalizedBox.left - a).abs())
          .reduce(math.min);
      final nearestRight = rightAnchors.isEmpty
          ? double.infinity
          : rightAnchors
                .map((a) => (l.normalizedBox.right - a).abs())
                .reduce(math.min);
      if (nearestLeft <= config.gridAnchorToleranceNorm * 2.2 ||
          nearestRight <= config.gridAnchorToleranceNorm * 1.5) {
        alignedCount++;
      }
    }
    if (alignedCount / lines.length < 0.75) return null;

    // Guard against independent bottom footer/signature groups (2-4 side-by-side
    // vertical stacks at the bottom of a page with <= 3 stacked lines each).
    final topY = LayoutBox.unionAll(lines.map((l) => l.normalizedBox)).top;
    if (topY >= 0.68 && rows.length <= 3 && anchors.length <= 4) {
      final hasPureNumericCell = lines.any(
        (l) => RegExp(r'^[\$₹€£]?\d+(?:[.,]\d+)?%?$').hasMatch(l.text.trim()),
      );
      if (!hasPureNumericCell) {
        return null; // Preserve as independent footerGroup regions
      }
    }

    // 4. Assign each line in each row to its nearest column anchor — preserving
    //    empty cells explicitly when a row has fewer segments than columns!
    final colCount = anchors.length;
    final gridText = List.generate(
      rows.length,
      (_) => List<String>.filled(colCount, ''),
    );
    final gridWordIds = List.generate(
      rows.length,
      (_) => List.generate(colCount, (_) => <String>[]),
    );

    for (var ri = 0; ri < rows.length; ri++) {
      for (final seg in rows[ri]) {
        var bestCol = 0;
        var bestDist = double.infinity;
        for (var ci = 0; ci < colCount; ci++) {
          final d = (seg.normalizedBox.left - anchors[ci]).abs();
          if (d < bestDist) {
            bestDist = d;
            bestCol = ci;
          }
        }
        // If that column already has text in the same row, place in the next
        // free column to the right if available, otherwise append.
        if (gridText[ri][bestCol].isNotEmpty &&
            bestCol + 1 < colCount &&
            gridText[ri][bestCol + 1].isEmpty) {
          bestCol = bestCol + 1;
        }
        if (gridText[ri][bestCol].isEmpty) {
          gridText[ri][bestCol] = seg.text;
        } else {
          gridText[ri][bestCol] = '${gridText[ri][bestCol]} ${seg.text}';
        }
        gridWordIds[ri][bestCol].addAll(seg.wordIds);
      }
    }

    // Drop completely empty columns (if an anchor was spurious).
    final activeCols = <int>[];
    for (var ci = 0; ci < colCount; ci++) {
      if (gridText.any((r) => r[ci].isNotEmpty)) activeCols.add(ci);
    }
    if (activeCols.length < config.minGridCols) return null;

    final finalAnchors = [for (final ci in activeCols) anchors[ci]];
    final headers = [for (final ci in activeCols) gridText[0][ci]];
    final bodyRows = [
      for (var ri = 1; ri < rows.length; ri++)
        [for (final ci in activeCols) gridText[ri][ci]],
    ];

    final cells = <LayoutTableCell>[];
    for (var ri = 0; ri < rows.length; ri++) {
      for (var cIdx = 0; cIdx < activeCols.length; cIdx++) {
        final ci = activeCols[cIdx];
        final text = gridText[ri][ci];
        cells.add(
          LayoutTableCell(
            row: ri,
            col: cIdx,
            text: text,
            wordIds: gridWordIds[ri][ci],
            isEmpty: text.isEmpty,
          ),
        );
      }
    }

    return LayoutTable(
      rowCount: rows.length,
      colCount: activeCols.length,
      headers: headers,
      rows: bodyRows,
      cells: cells,
      columnAnchors: finalAnchors,
    );
  }

  static List<double> _clusterColumnAnchors(
    List<LayoutLine> lines,
    double tol, {
    int minSupport = 2,
  }) {
    final lefts = [for (final l in lines) l.normalizedBox.left]..sort();
    final clusters = <List<double>>[];
    for (final x in lefts) {
      if (clusters.isNotEmpty &&
          (x - clusters.last.reduce((a, b) => a + b) / clusters.last.length)
                  .abs() <=
              tol * 1.6) {
        clusters.last.add(x);
      } else {
        clusters.add([x]);
      }
    }
    final anchors = <double>[];
    for (final c in clusters) {
      if (c.length >= minSupport) {
        anchors.add(c.reduce((a, b) => a + b) / c.length);
      }
    }
    return anchors..sort();
  }

  static List<double> _clusterRightAnchors(
    List<LayoutLine> lines,
    double tol,
  ) {
    final rights = [for (final l in lines) l.normalizedBox.right]..sort();
    final clusters = <List<double>>[];
    for (final x in rights) {
      if (clusters.isNotEmpty &&
          (x - clusters.last.reduce((a, b) => a + b) / clusters.last.length)
                  .abs() <=
              tol * 1.4) {
        clusters.last.add(x);
      } else {
        clusters.add([x]);
      }
    }
    return [
      for (final c in clusters)
        if (c.length >= 2) c.reduce((a, b) => a + b) / c.length,
    ]..sort();
  }
}
