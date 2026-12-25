/// Spatially consistent 1-to-1 fusion of Devanagari and Latin ML Kit reads.
///
/// Pure Dart (no Flutter or platform imports) so fusion behaviour is directly
/// unit-testable. Addresses key multi-engine fusion risks:
/// - Prevents reusing the same Latin detection across multiple Devanagari lines.
/// - Preserves genuine repeated words/numbers located at distinct coordinates.
/// - Deduplicates only on strong spatial overlap evidence.
/// - Keeps unknown confidence as null rather than fabricating scores.
/// - Preserves source provenance (`engine`, `reads`, `reasons`).
library;

import 'ocr_rules.dart';
import 'reading_order.dart';

class RecognizedLineCandidate {
  String text;
  final String mlkitText;
  final OcrBox box;
  final double? confidence;
  final double? angle;
  final List<List<num>> corners;
  final String engine;
  final int sourceBlockIndex;
  List<Map<String, dynamic>> elements;
  final Set<String> reasons = {};
  final List<String> reads = [];
  List<String> alternatives = const [];
  String? suggestion;
  String status = 'ok';
  bool retried = false;

  RecognizedLineCandidate({
    required this.text,
    required this.mlkitText,
    required this.box,
    required this.confidence,
    required this.angle,
    required this.corners,
    required this.engine,
    required this.elements,
    this.sourceBlockIndex = 0,
  });

  Map<String, double> get boxJson => {
    'left': box.left,
    'top': box.top,
    'right': box.right,
    'bottom': box.bottom,
  };

  void setText(String value) {
    final words = value.split(' ');
    if (words.length == elements.length) {
      for (var i = 0; i < words.length; i++) {
        elements[i]['mlkitText'] = elements[i]['text'];
        elements[i]['text'] = words[i];
        elements[i]['suspect'] = false;
      }
    } else {
      elements = [
        <String, dynamic>{
          'text': value,
          'mlkitText': text,
          'box': boxJson,
          'confidence': null,
          'angle': angle,
          'corners': corners,
          'suspect': false,
        },
      ];
    }
    text = value;
  }

  Map<String, dynamic> toJson({String? stableId}) => {
    if (stableId != null) 'id': stableId,
    'text': text,
    'mlkitText': mlkitText,
    'engine': engine,
    'sourceBlockIndex': sourceBlockIndex,
    'status': status,
    'reasons': reasons.toList(),
    'retried': retried,
    if (suggestion != null) 'suggestion': suggestion,
    if (alternatives.isNotEmpty) 'alternatives': alternatives,
    'box': boxJson,
    'confidence': confidence,
    'angle': angle,
    'corners': corners,
    'elements': elements,
  };
}

class RecognitionFusion {
  static const double matchOverlapThreshold = 0.5;
  static const double suppressOverlapThreshold = 0.3;
  static const double latinOnlyConfidence = 0.75;

  /// Intersection over the smaller box area.
  static double overlapOverSmaller(OcrBox a, OcrBox b) {
    final w =
        (a.right < b.right ? a.right : b.right) -
        (a.left > b.left ? a.left : b.left);
    final h =
        (a.bottom < b.bottom ? a.bottom : b.bottom) -
        (a.top > b.top ? a.top : b.top);
    if (w <= 0 || h <= 0) return 0.0;
    final areaA = a.width * a.height;
    final areaB = b.width * b.height;
    final smaller = areaA < areaB ? areaA : areaB;
    return smaller <= 0 ? 0.0 : (w * h) / smaller;
  }

  /// 1-to-1 greedy spatial matching sorted by highest overlap so a single Latin
  /// detection is never consumed twice across adjacent lines.
  static List<RecognizedLineCandidate> fuse({
    required List<RecognizedLineCandidate> deva,
    required List<RecognizedLineCandidate> latin,
    required String language,
  }) {
    final pairs = <(int, int, double)>[];
    for (var i = 0; i < deva.length; i++) {
      for (var j = 0; j < latin.length; j++) {
        final ov = overlapOverSmaller(deva[i].box, latin[j].box);
        if (ov >= matchOverlapThreshold) {
          pairs.add((i, j, ov));
        }
      }
    }
    pairs.sort((a, b) => b.$3.compareTo(a.$3));

    final matchedDevaToLatin = <int, int>{};
    final usedLatin = <int>{};
    for (final (di, li, _) in pairs) {
      if (matchedDevaToLatin.containsKey(di) || usedLatin.contains(li)) {
        continue;
      }
      matchedDevaToLatin[di] = li;
      usedLatin.add(li);
    }

    final out = <RecognizedLineCandidate>[];
    for (var i = 0; i < deva.length; i++) {
      final d = deva[i];
      final li = matchedDevaToLatin[i];
      if (li == null) {
        out.add(d);
        continue;
      }
      final l = latin[li];
      if (hasDevanagari(d.text)) {
        // Devanagari model owns Devanagari lines; preserve Latin as alternate
        // only when it does not corrupt Devanagari.
        out.add(d);
        continue;
      }

      // Pure Latin / numeric lines: prefer Latin recognizer unless Devanagari
      // has a clearly higher reported confidence.
      final dc = d.confidence;
      final lc = l.confidence;
      final pickDeva = dc != null && lc != null && dc > lc + 0.1;
      final pick = pickDeva ? d : l;
      final other = pickDeva ? l : d;
      pick.reads.add(other.text);
      if (collapse(other.text) != collapse(pick.text)) {
        pick.reasons.add(Reason.enginesDisagree);
      }
      out.add(pick);
    }

    // Rescue lines found only by the Latin recognizer (e.g. English headers,
    // numbers, or URLs missed by the Devanagari model).
    for (var j = 0; j < latin.length; j++) {
      if (usedLatin.contains(j)) continue;
      final l = latin[j];
      final overlapsExisting = out.any(
        (existing) =>
            overlapOverSmaller(existing.box, l.box) >= suppressOverlapThreshold,
      );
      if (overlapsExisting) continue;

      if (language != 'en') {
        final conf = l.confidence;
        final isPureNumeric = hasDigit(l.text) && !hasLatin(l.text);
        if (!isPureNumeric && (conf == null || conf < latinOnlyConfidence)) {
          continue;
        }
      }
      out.add(l);
    }
    return out;
  }
}
