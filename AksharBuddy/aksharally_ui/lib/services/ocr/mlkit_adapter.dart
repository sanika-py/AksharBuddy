/// Adapter converting an on-device ML Kit [OcrPage] into AksharBuddy's
/// [FormatResult] while preserving full template-independent spatial geometry.
library;

import '../../models/format_result.dart';
import '../../models/layout/layout_models.dart';
import '../../models/ocr_document.dart';
import '../formatting/local_formatter.dart';
import '../layout/layout_config.dart';
import '../layout/layout_engine.dart';
import '../mlkit_ocr_service.dart';
import '../reconstruction/structured_content_adapter.dart';

class MlkitAdapter {
  /// Ensures raw platform/Java exception details never leak into user-facing UI.
  static String sanitizeErrorMessage(String? raw) {
    final cleaned = (raw ?? '').replaceFirst(RegExp(r'^Exception:\s*'), '').trim();
    if (cleaned.isEmpty) {
      return 'On-device OCR could not read this image. Try a clearer photo.';
    }
    final lower = cleaned.toLowerCase();
    if (lower.contains('platformexception') ||
        lower.contains('java.lang.') ||
        lower.contains('nullpointerexception') ||
        lower.contains('stacktrace') ||
        lower.contains('com.google.')) {
      return 'On-device OCR could not read this image. Please try a clearer photo.';
    }
    return cleaned;
  }

  /// Converts [page] into a valid [FormatResult] without any backend calls.
  ///
  /// Throws an [Exception] if recognition failed, was cancelled, or produced
  /// empty text so callers never treat empty OCR as a successful read.
  static FormatResult toFormatResult(
    OcrPage page, {
    String profile = LocalFormatter.defaultProfile,
  }) {
    if (page.status == 'cancelled') {
      throw Exception('Reading cancelled.');
    }
    if (page.status == 'failed') {
      final safeMsg = sanitizeErrorMessage(page.error);
      throw Exception(
        safeMsg.toLowerCase().startsWith('on-device ocr')
            ? safeMsg
            : 'On-device OCR could not read this image: $safeMsg',
      );
    }
    final displayText = page.displayText.trim();
    if (page.status == 'empty' || displayText.isEmpty) {
      throw Exception(
        'No readable text was found in this image. Try a clearer, well-lit photo.',
      );
    }

    final warnings = <String>[];
    final toCheck = OcrReviewPolicy.linesToCheck(page);
    if (OcrReviewPolicy.difficult(page)) {
      warnings.add(
        'Some parts of this photo were hard to read on device. Please check names and numbers carefully.',
      );
    } else if (toCheck > 0) {
      warnings.add(
        '$toCheck ${toCheck == 1 ? 'line has' : 'lines have'} uncertain words or numbers. Please review before continuing.',
      );
    }

    final metadata = OcrMetadata(
      provider: 'local',
      engine: 'google_mlkit',
      fallbackUsed: false,
      warnings: warnings,
      cloudPages: 0,
      localPages: 1,
      nativePages: 0,
      blankPages: const [],
      failedPageNumbers: const [],
    );

    final geometry = _buildGeometry(page);
    LayoutDocument? layoutDoc;
    Map<String, dynamic>? structuredContent;
    var effectiveRawText = page.displayText;

    if (LayoutConfig.useGeneralizedV2 && page.blocks.isNotEmpty) {
      layoutDoc = LayoutEngine.reconstructFromOcrPage(page);
      if (layoutDoc.regions.isNotEmpty) {
        final reconstructedText = AccessibleTextBuilder.build(layoutDoc).trim();
        if (reconstructedText.isNotEmpty) {
          effectiveRawText = reconstructedText;
        }
        structuredContent = StructuredContentAdapter.toStructuredContent(
          layoutDoc,
        );
        geometry['layoutDocument'] = layoutDoc.toJson();
      }
    }
    structuredContent ??= _buildStructuredContent(page);

    return LocalFormatter.formatToResult(
      rawText: effectiveRawText,
      profile: profile,
      sourceType: page.sourceType,
      structuredContent: structuredContent,
      ocrMetadata: metadata,
      ocrGeometry: geometry,
    );
  }

  /// Conservative template-independent structuredContent compatible with
  /// `StructuredContentView` (and safe to send to `/api/simplify-text` because
  /// it contains no local file paths or raw geometry).
  static Map<String, dynamic>? _buildStructuredContent(OcrPage page) {
    final blocks = page.blocks;
    if (blocks.isEmpty) return null;
    final outBlocks = <Map<String, dynamic>>[];
    for (final raw in blocks) {
      if (raw is! Map) continue;
      final text = (raw['text'] as String? ?? '').trim();
      if (text.isEmpty) continue;
      outBlocks.add({'type': 'paragraph', 'text': text});
    }
    if (outBlocks.isEmpty) return null;
    return {'version': 1, 'engine': 'google_mlkit', 'blocks': outBlocks};
  }

  /// Preserves Document -> Page -> Block -> Line -> Word hierarchy with stable
  /// IDs, original bounding boxes, normalized [0, 1] bounding boxes, corners,
  /// angles, confidences, source engines, and original ML Kit raw blocks.
  static Map<String, dynamic> _buildGeometry(OcrPage page) {
    final imgW = page.imageWidth;
    final imgH = page.imageHeight;
    final hasDims = imgW != null && imgW > 0 && imgH != null && imgH > 0;

    Map<String, double>? normalizeBox(dynamic rawBox) {
      if (!hasDims || rawBox is! Map) return null;
      final l = (rawBox['left'] as num?)?.toDouble();
      final t = (rawBox['top'] as num?)?.toDouble();
      final r = (rawBox['right'] as num?)?.toDouble();
      final b = (rawBox['bottom'] as num?)?.toDouble();
      if (l == null || t == null || r == null || b == null) return null;
      return {
        'left': (l / imgW).clamp(0.0, 1.0),
        'top': (t / imgH).clamp(0.0, 1.0),
        'right': (r / imgW).clamp(0.0, 1.0),
        'bottom': (b / imgH).clamp(0.0, 1.0),
      };
    }

    final blocksOut = <Map<String, dynamic>>[];
    var wordSeq = 0;
    final rawBlocksList = page.blocks;
    for (var bi = 0; bi < rawBlocksList.length; bi++) {
      final b = rawBlocksList[bi];
      if (b is! Map) continue;
      final blockId = b['id'] as String? ?? 'p${page.pageNumber}_b$bi';
      final linesOut = <Map<String, dynamic>>[];
      final rawLines = b['lines'] as List? ?? const [];
      for (var li = 0; li < rawLines.length; li++) {
        final l = rawLines[li];
        if (l is! Map) continue;
        final lineId = l['id'] as String? ?? '${blockId}_l$li';
        final wordsOut = <Map<String, dynamic>>[];
        final rawElements = l['elements'] as List? ?? const [];
        for (var wi = 0; wi < rawElements.length; wi++) {
          final e = rawElements[wi];
          if (e is! Map) continue;
          final norm = normalizeBox(e['box']);
          wordsOut.add({
            'id': 'p${page.pageNumber}_w${wordSeq++}',
            'parentLineId': lineId,
            'text': e['text'],
            if (e['mlkitText'] != null) 'mlkitText': e['mlkitText'],
            'box': e['box'],
            if (norm != null) 'normalizedBox': norm,
            'corners': e['corners'] ?? const [],
            'angle': e['angle'],
            'confidence': e['confidence'],
            'suspect': e['suspect'] == true,
            if (e['reasons'] != null) 'reasons': e['reasons'],
          });
        }
        final normLine = normalizeBox(l['box']);
        linesOut.add({
          'id': lineId,
          'parentBlockId': blockId,
          'readingOrder': li,
          'text': l['text'],
          'mlkitText': l['mlkitText'],
          'engine': l['engine'],
          'status': l['status'],
          'retried': l['retried'] == true,
          'reasons': l['reasons'] ?? const [],
          if (l['suggestion'] != null) 'suggestion': l['suggestion'],
          if (l['alternatives'] != null) 'alternatives': l['alternatives'],
          'box': l['box'],
          if (normLine != null) 'normalizedBox': normLine,
          'corners': l['corners'] ?? const [],
          'angle': l['angle'],
          'confidence': l['confidence'],
          'words': wordsOut,
        });
      }
      final normBlock = normalizeBox(b['box']);
      blocksOut.add({
        'id': blockId,
        'readingOrder': bi,
        'text': b['text'],
        'box': b['box'],
        if (normBlock != null) 'normalizedBox': normBlock,
        'corners': b['corners'] ?? const [],
        'lines': linesOut,
      });
    }

    return {
      'schemaVersion': 1,
      'engine': 'google_mlkit',
      'pageNumber': page.pageNumber,
      'language': page.language,
      'sourceType': page.sourceType,
      'imageWidth': imgW,
      'imageHeight': imgH,
      'originalPath': page.originalPath,
      'recognitionImagePath': page.recognitionImagePath,
      'rawOcrText': page.rawOcrText,
      if (page.userEditedText != null) 'userEditedText': page.userEditedText,
      'rawBlocks': page.rawBlocks,
      'blocks': blocksOut,
    };
  }
}
