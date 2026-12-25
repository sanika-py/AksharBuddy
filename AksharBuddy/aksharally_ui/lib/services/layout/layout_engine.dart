/// Master Phase 2 Generalized, Template-Independent Layout Reconstruction Engine.
///
/// Pipeline:
///   Immutable RawWordInput snapshot -> CoordinateNormalizer ->
///   TypographyEstimator -> LineGrouper -> SpatialGraph -> RegionSegmenter ->
///   ReadingOrderResolver -> LayoutValidator -> LayoutDocument (schemaVersion 2).
library;

import '../../models/layout/layout_models.dart';
import '../../models/ocr_document.dart';
import '../validation/layout_validator.dart';
import 'coordinate_normalizer.dart';
import 'layout_config.dart';
import 'line_grouper.dart';
import 'reading_order_resolver.dart';
import 'region_segmenter.dart';
import 'spatial_graph.dart';
import 'typography_estimator.dart';

class LayoutEngine {
  /// Reconstructs a [LayoutDocument] directly from immutable [RawWordInput]
  /// detections (independently testable without invoking ML Kit).
  static LayoutDocument reconstruct({
    required List<RawWordInput> rawWords,
    required String language,
    int? imageWidth,
    int? imageHeight,
    LayoutConfig config = const LayoutConfig(),
  }) {
    final sw = Stopwatch()..start();

    final normalized = CoordinateNormalizer.normalize(
      rawWords: rawWords,
      imageWidth: imageWidth,
      imageHeight: imageHeight,
      config: config,
    );

    if (normalized.words.isEmpty) {
      sw.stop();
      return LayoutDocument(
        pageWidth: normalized.pageWidth,
        pageHeight: normalized.pageHeight,
        language: language,
        sourceWords: const [],
        lines: const [],
        regions: const [],
        relationships: const [],
        readingOrder: const [],
        diagnostics: LayoutDiagnostics(
          selectedHypothesis: 'empty',
          totalSourceWords: 0,
          assignedWords: 0,
          missingWords: 0,
          duplicateWordAssignments: 0,
          reconstructionMs: sw.elapsedMicroseconds / 1000.0,
        ),
      );
    }

    final stats = TypographyEstimator.estimate(normalized.words);
    final lines = LineGrouper.group(normalized.words, stats, config: config);
    final graph = SpatialGraph.buildFromLines(lines, stats);
    final rawRegions = RegionSegmenter.segment(lines, stats, config: config);
    final resolved = ReadingOrderResolver.resolve(rawRegions);
    final validated = LayoutValidator.validateAndRecover(
      sourceWords: normalized.words,
      regions: resolved.orderedRegions,
      readingOrder: resolved.readingOrderIds,
    );

    sw.stop();

    final hasTable = validated.regions.any((r) => r.type == RegionType.table);
    final hasColumns = validated.regions.any((r) => r.type == RegionType.column);
    final hypothesis = hasTable && hasColumns
        ? 'hybrid_table_and_columns'
        : hasTable
        ? 'adaptive_grid'
        : hasColumns
        ? 'adaptive_columns'
        : 'adaptive_regions';

    return LayoutDocument(
      pageWidth: normalized.pageWidth,
      pageHeight: normalized.pageHeight,
      language: language,
      sourceWords: normalized.words,
      lines: lines,
      regions: validated.regions,
      relationships: graph.edges,
      readingOrder: validated.readingOrder,
      diagnostics: LayoutDiagnostics(
        engineVersion: 'generalized_v2',
        selectedHypothesis: hypothesis,
        totalSourceWords: normalized.words.length,
        assignedWords: validated.assignedWords,
        missingWords: validated.missingWords,
        duplicateWordAssignments: validated.duplicateWordAssignments,
        brokenGraphCycles: resolved.brokenCycles,
        estimatedSkewDegrees: normalized.estimatedSkewDegrees,
        reconstructionMs: sw.elapsedMicroseconds / 1000.0,
        fallbackUsed: validated.fallbackUsed,
        fallbackReason: validated.fallbackReason,
        validationWarnings: validated.warnings,
      ),
    );
  }

  /// Extracts immutable word-level geometry from an [OcrPage] and runs
  /// [reconstruct]. Falls back to line-level boxes if word elements are absent.
  static LayoutDocument reconstructFromOcrPage(
    OcrPage page, {
    LayoutConfig config = const LayoutConfig(),
  }) {
    final rawWords = <RawWordInput>[];
    var seq = 0;

    final blocks = page.blocks;
    for (var bi = 0; bi < blocks.length; bi++) {
      final b = blocks[bi];
      if (b is! Map) continue;
      final blockId = b['id'] as String? ?? 'p${page.pageNumber}_b$bi';
      final lines = b['lines'] as List? ?? const [];
      for (var li = 0; li < lines.length; li++) {
        final l = lines[li];
        if (l is! Map) continue;
        final lineId = l['id'] as String? ?? '${blockId}_l$li';
        final lineEngine = l['engine'] as String? ?? 'google_mlkit';
        final lineAngle = (l['angle'] as num?)?.toDouble();
        final elements = l['elements'] as List? ?? const [];

        if (elements.isNotEmpty) {
          for (final e in elements) {
            if (e is! Map) continue;
            final text = (e['text'] as String? ?? '').trim();
            if (text.isEmpty) continue;
            rawWords.add(
              RawWordInput(
                id: 'p${page.pageNumber}_w${seq++}',
                text: text,
                pixelBox: LayoutBox.fromDynamic(e['box'] ?? l['box']),
                corners: _parseCorners(e['corners']),
                angle: (e['angle'] as num?)?.toDouble() ?? lineAngle,
                confidence: (e['confidence'] as num?)?.toDouble(),
                engine: lineEngine,
                sourceBlockId: blockId,
                sourceLineId: lineId,
                sourceSequence: seq,
                suspect: e['suspect'] == true,
              ),
            );
          }
        } else {
          final text = (l['text'] as String? ?? '').trim();
          if (text.isEmpty) continue;
          rawWords.add(
            RawWordInput(
              id: 'p${page.pageNumber}_w${seq++}',
              text: text,
              pixelBox: LayoutBox.fromDynamic(l['box']),
              corners: _parseCorners(l['corners']),
              angle: lineAngle,
              confidence: (l['confidence'] as num?)?.toDouble(),
              engine: lineEngine,
              sourceBlockId: blockId,
              sourceLineId: lineId,
              sourceSequence: seq,
            ),
          );
        }
      }
    }

    return reconstruct(
      rawWords: rawWords,
      language: page.language,
      imageWidth: page.imageWidth,
      imageHeight: page.imageHeight,
      config: config,
    );
  }

  static List<List<double>> _parseCorners(dynamic raw) {
    if (raw is! List) return const [];
    final out = <List<double>>[];
    for (final pt in raw) {
      if (pt is List && pt.length >= 2) {
        out.add([(pt[0] as num).toDouble(), (pt[1] as num).toDouble()]);
      }
    }
    return out;
  }
}
