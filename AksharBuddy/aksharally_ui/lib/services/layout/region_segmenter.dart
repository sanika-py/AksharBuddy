/// Adaptive, template-independent region segmentation and local structural
/// inference.
///
/// A single page can simultaneously contain full-width headings, multi-column
/// prose, embedded tables, key-value pairs, lists, centered groups, and
/// independent side-by-side footer/signature groups.
library;

import 'dart:math' as math;

import '../../models/layout/layout_models.dart';
import 'grid_reconstructor.dart';
import 'layout_config.dart';
import 'typography_estimator.dart';

class RegionSegmenter {
  static final RegExp _listBullet = RegExp(
    r'^(?:[-•*▪●‣]|\d+[.)]|[a-zA-Z][.)])\s+',
  );
  static final RegExp _kvSep = RegExp(r'^([^:]{1,36}):\s+(.+)$');

  static List<LayoutRegion> segment(
    List<LayoutLine> lines,
    TypographyStats stats, {
    LayoutConfig config = const LayoutConfig(),
  }) {
    if (lines.isEmpty) return const [];

    final medH = math.max(0.005, stats.medianWordHeight);
    final rawBands = _splitHorizontalBands(lines, medH, config);
    // Peel off full-width spanning headline lines tightly attached above
    // multi-column or tabular content so they never block vertical gutter cuts.
    final bands = <List<LayoutLine>>[];
    for (final b in rawBands) {
      bands.addAll(_peelSpanningHeadlines(b, stats, config));
    }
    final regions = <LayoutRegion>[];
    var regSeq = 0;

    for (final band in bands) {
      final bandBox = LayoutBox.unionAll(band.map((l) => l.normalizedBox));

      // Hypothesis 1: Check if this band is a coherent grid/table.
      final table = GridReconstructor.tryReconstruct(
        band,
        stats,
        config: config,
      );
      if (table != null) {
        final wordIds = [for (final c in table.cells) ...c.wordIds];
        final rowsText = [
          table.headers.join(' | '),
          for (final r in table.rows) r.join(' | '),
        ].join('\n');
        regions.add(
          LayoutRegion(
            id: 'region_${regSeq++}',
            type: RegionType.table,
            text: rowsText,
            bbox: bandBox,
            alignment: TextAlignmentHint.left,
            readingOrder: regSeq,
            wordIds: wordIds,
            lineIds: [for (final l in band) l.id],
            table: table,
          ),
        );
        continue;
      }

      // Hypothesis 2: Check for vertical gutters (2, 3, or N columns OR
      // independent side-by-side footer/signature groups).
      final colGroups = _splitVerticalColumns(band, medH, config);
      if (colGroups.length >= 2) {
        final isFooterBand = bandBox.top >= 0.65 &&
            colGroups.every((g) => g.length <= 4);
        if (isFooterBand) {
          // Preserve each independent footer/signature group internally so
          // names stay attached to their designations below them!
          for (final grp in colGroups) {
            grp.sort((a, b) => a.normalizedBox.top.compareTo(b.normalizedBox.top));
            final gBox = LayoutBox.unionAll(grp.map((l) => l.normalizedBox));
            regions.add(
              LayoutRegion(
                id: 'region_${regSeq++}',
                type: RegionType.footerGroup,
                text: grp.map((l) => l.text).join('\n'),
                bbox: gBox,
                alignment: _inferAlignment(gBox, stats, config),
                readingOrder: regSeq,
                wordIds: [for (final l in grp) ...l.wordIds],
                lineIds: [for (final l in grp) l.id],
              ),
            );
          }
        } else {
          // Multi-column prose (read top-to-bottom within each column, then
          // left-to-right across columns).
          final children = <LayoutRegion>[];
          final allWordIds = <String>[];
          final allLineIds = <String>[];
          for (var ci = 0; ci < colGroups.length; ci++) {
            final grp = colGroups[ci]
              ..sort((a, b) => a.normalizedBox.top.compareTo(b.normalizedBox.top));
            final cBox = LayoutBox.unionAll(grp.map((l) => l.normalizedBox));
            final cWords = [for (final l in grp) ...l.wordIds];
            allWordIds.addAll(cWords);
            allLineIds.addAll(grp.map((l) => l.id));
            children.add(
              LayoutRegion(
                id: 'region_${regSeq}_col$ci',
                type: RegionType.column,
                text: grp.map((l) => l.text).join('\n'),
                bbox: cBox,
                alignment: TextAlignmentHint.left,
                readingOrder: ci,
                wordIds: cWords,
                lineIds: [for (final l in grp) l.id],
              ),
            );
          }
          regions.add(
            LayoutRegion(
              id: 'region_${regSeq++}',
              type: RegionType.column,
              text: children.map((c) => c.text).join('\n\n'),
              bbox: bandBox,
              alignment: TextAlignmentHint.left,
              readingOrder: regSeq,
              wordIds: allWordIds,
              lineIds: allLineIds,
              children: children,
            ),
          );
        }
        continue;
      }

      // Hypothesis 3: Single-column structural classification (heading,
      // subheading, centered group, list, key-value group, or paragraph).
      band.sort((a, b) {
        final yCmp = a.normalizedBox.top.compareTo(b.normalizedBox.top);
        if (yCmp != 0) return yCmp;
        return a.normalizedBox.left.compareTo(b.normalizedBox.left);
      });

      final subGroups = _splitByTypographyShift(band, stats, config);
      for (final grp in subGroups) {
        regions.add(_classifySingleColumnGroup(grp, stats, config, regSeq++));
      }
    }

    return regions;
  }

  /// Splits lines into horizontal bands whenever a clean horizontal whitespace
  /// strip exceeds `minParagraphGapFactor * medH` (or separates a full-width
  /// spanning line from multi-column lines below it).
  static List<List<LayoutLine>> _splitHorizontalBands(
    List<LayoutLine> lines,
    double medH,
    LayoutConfig config,
  ) {
    final sorted = [...lines]
      ..sort((a, b) {
        final yCmp = a.normalizedBox.top.compareTo(b.normalizedBox.top);
        if (yCmp != 0) return yCmp;
        return a.normalizedBox.left.compareTo(b.normalizedBox.left);
      });

    final bands = <List<LayoutLine>>[
      [sorted.first],
    ];
    var currentBottom = sorted.first.normalizedBox.bottom;

    for (var i = 1; i < sorted.length; i++) {
      final line = sorted[i];
      final vGap = line.normalizedBox.top - currentBottom;
      final threshold = math.max(
        medH * config.minParagraphGapFactor,
        medH * 1.15,
      );
      if (vGap > threshold) {
        bands.add([line]);
        currentBottom = line.normalizedBox.bottom;
      } else {
        bands.last.add(line);
        currentBottom = math.max(currentBottom, line.normalizedBox.bottom);
      }
    }
    return bands;
  }

  /// Separates a top line that spans across the width of a multi-segment band
  /// (or is clearly heading-scaled) from the multi-column/table lines below it.
  static List<List<LayoutLine>> _peelSpanningHeadlines(
    List<LayoutLine> band,
    TypographyStats stats,
    LayoutConfig config,
  ) {
    if (band.length < 3) return [band];
    final sorted = [...band]
      ..sort((a, b) {
        final yCmp = a.normalizedBox.top.compareTo(b.normalizedBox.top);
        if (yCmp != 0) return yCmp;
        return a.normalizedBox.left.compareTo(b.normalizedBox.left);
      });
    final bandBox = LayoutBox.unionAll(sorted.map((l) => l.normalizedBox));
    final first = sorted.first;
    final rest = sorted.sublist(1);
    final firstOverlapsRestVertically = rest.any(
      (l) => first.normalizedBox.verticalOverlap(l.normalizedBox) > 0,
    );
    final isSpanning =
        !firstOverlapsRestVertically &&
        (first.normalizedBox.width >= bandBox.width * 0.65 ||
            first.normalizedBox.height >=
                stats.medianWordHeight * config.headingHeightRatio);
    if (!isSpanning) return [band];
    // Confirm the rest actually has side-by-side structure (columns or table).
    final restHasSideBySide = rest.any(
      (a) => rest.any(
        (b) =>
            !identical(a, b) &&
            a.normalizedBox.verticalOverlap(b.normalizedBox) > 0,
      ),
    );
    if (!restHasSideBySide) return [band];
    return [
      [first],
      ..._peelSpanningHeadlines(rest, stats, config),
    ];
  }

  /// Finds repeated vertical whitespace gutters inside a band (supports 2, 3,
  /// or N unequal columns without ever splitting at an arbitrary midpoint).
  static List<List<LayoutLine>> _splitVerticalColumns(
    List<LayoutLine> band,
    double medH,
    LayoutConfig config,
  ) {
    if (band.length < 2) return [band];
    final minGutter = medH * config.minColumnGutterFactor;

    List<List<LayoutLine>> splitRecursive(List<LayoutLine> items) {
      if (items.length < 2) return [items];
      final intervals = [
        for (final l in items) (l.normalizedBox.left, l.normalizedBox.right),
      ]..sort((a, b) => a.$1.compareTo(b.$1));

      var maxRight = intervals.first.$2;
      double? bestCut;
      var bestGap = 0.0;
      for (var i = 1; i < intervals.length; i++) {
        final gap = intervals[i].$1 - maxRight;
        if (gap >= minGutter && gap > bestGap) {
          bestGap = gap;
          bestCut = maxRight + gap / 2.0;
        }
        if (intervals[i].$2 > maxRight) maxRight = intervals[i].$2;
      }
      if (bestCut == null) return [items];

      final left = items.where((l) => l.normalizedBox.right <= bestCut!).toList();
      final right = items.where((l) => l.normalizedBox.left >= bestCut!).toList();
      if (left.isEmpty || right.isEmpty) return [items];
      if (left.length + right.length != items.length) return [items];

      // Require vertical overlap between the two sides so stacked non-overlapping
      // single lines aren't falsely split into columns.
      final leftBox = LayoutBox.unionAll(left.map((l) => l.normalizedBox));
      final rightBox = LayoutBox.unionAll(right.map((l) => l.normalizedBox));
      if (leftBox.verticalOverlap(rightBox) <= 0) return [items];

      return [...splitRecursive(left), ...splitRecursive(right)];
    }

    final cols = splitRecursive(band);
    cols.sort((a, b) {
      final ax = LayoutBox.unionAll(a.map((l) => l.normalizedBox)).left;
      final bx = LayoutBox.unionAll(b.map((l) => l.normalizedBox)).left;
      return ax.compareTo(bx);
    });
    return cols;
  }

  /// Separates a prominent heading line at the top of a band from body lines
  /// underneath when relative line height clearly steps down.
  static List<List<LayoutLine>> _splitByTypographyShift(
    List<LayoutLine> band,
    TypographyStats stats,
    LayoutConfig config,
  ) {
    if (band.length <= 1) return [band];
    final out = <List<LayoutLine>>[];
    var current = <LayoutLine>[band.first];
    for (var i = 1; i < band.length; i++) {
      final prev = current.last;
      final curr = band[i];
      final prevIsLarge =
          prev.normalizedBox.height >=
          stats.medianWordHeight * config.headingHeightRatio;
      final currIsLarge =
          curr.normalizedBox.height >=
          stats.medianWordHeight * config.headingHeightRatio;
      if (prevIsLarge != currIsLarge) {
        out.add(current);
        current = [curr];
      } else {
        current.add(curr);
      }
    }
    out.add(current);
    return out;
  }

  static LayoutRegion _classifySingleColumnGroup(
    List<LayoutLine> grp,
    TypographyStats stats,
    LayoutConfig config,
    int idx,
  ) {
    final box = LayoutBox.unionAll(grp.map((l) => l.normalizedBox));
    final align = _inferAlignment(box, stats, config);
    final wordIds = [for (final l in grp) ...l.wordIds];
    final lineIds = [for (final l in grp) l.id];
    final text = grp.map((l) => l.text).join('\n');

    final avgH =
        grp.map((l) => l.normalizedBox.height).reduce((a, b) => a + b) /
        grp.length;

    // Key-value lines (e.g. "Date: 15 Jan 2027").
    final kvPairs = <Map<String, String>>[];
    for (final l in grp) {
      final m = _kvSep.firstMatch(l.text.trim());
      if (m != null) {
        kvPairs.add({'key': m.group(1)!.trim(), 'value': m.group(2)!.trim()});
      }
    }
    if (kvPairs.length >= 2 && kvPairs.length >= (grp.length * 0.6).ceil()) {
      return LayoutRegion(
        id: 'region_$idx',
        type: RegionType.keyValueGroup,
        text: text,
        bbox: box,
        alignment: align,
        readingOrder: idx,
        wordIds: wordIds,
        lineIds: lineIds,
        keyValues: kvPairs,
      );
    }

    // Bullet / numbered list.
    final listMatches = grp.where((l) => _listBullet.hasMatch(l.text.trim())).length;
    if (listMatches >= 2 && listMatches >= (grp.length * 0.6).ceil()) {
      return LayoutRegion(
        id: 'region_$idx',
        type: RegionType.list,
        text: text,
        bbox: box,
        alignment: align,
        readingOrder: idx,
        wordIds: wordIds,
        lineIds: lineIds,
      );
    }

    // Heading / Subheading (larger relative scale + compact line count).
    if (grp.length <= 2 &&
        avgH >= stats.medianWordHeight * config.headingHeightRatio) {
      final isTop = box.top < 0.35;
      return LayoutRegion(
        id: 'region_$idx',
        type: isTop ? RegionType.heading : RegionType.subheading,
        text: text,
        bbox: box,
        alignment: align,
        readingOrder: idx,
        wordIds: wordIds,
        lineIds: lineIds,
      );
    }

    // Centered prominent group (e.g. centered title/recipient/callout).
    if (align == TextAlignmentHint.center &&
        grp.length <= 3 &&
        box.width < stats.contentWidth * 0.80) {
      return LayoutRegion(
        id: 'region_$idx',
        type: RegionType.centeredGroup,
        text: text,
        bbox: box,
        alignment: align,
        readingOrder: idx,
        wordIds: wordIds,
        lineIds: lineIds,
      );
    }

    return LayoutRegion(
      id: 'region_$idx',
      type: RegionType.paragraph,
      text: text,
      bbox: box,
      alignment: align,
      readingOrder: idx,
      wordIds: wordIds,
      lineIds: lineIds,
    );
  }

  static TextAlignmentHint _inferAlignment(
    LayoutBox box,
    TypographyStats stats,
    LayoutConfig config,
  ) {
    final centerDelta = (box.cx - stats.contentCenterX).abs();
    final leftDelta = (box.left - stats.leftMargin).abs();
    final rightDelta = (stats.rightMargin - box.right).abs();

    if (box.width >= stats.contentWidth * 0.85) {
      return TextAlignmentHint.left;
    }
    if (centerDelta <= config.centerAlignmentToleranceNorm &&
        leftDelta > config.centerAlignmentToleranceNorm * 0.7 &&
        rightDelta > config.centerAlignmentToleranceNorm * 0.7) {
      return TextAlignmentHint.center;
    }
    if (rightDelta < leftDelta && rightDelta <= 0.06) {
      return TextAlignmentHint.right;
    }
    return TextAlignmentHint.left;
  }
}
